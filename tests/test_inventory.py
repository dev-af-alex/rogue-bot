"""Inventory navigation and recognition with generated pixels only."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.catalog import build_catalog
from rogue_bot.adapters.storage.build import BuildHistory
from rogue_bot.adapters.vision import inventory as vision
from rogue_bot.application.build import ScanCancelled
from rogue_bot.application.inventory import Reader, scan_inventory
from rogue_bot.domain.inventory import POSITIONS, Inventory, Item, Rune, identify_item, rune


def example():
    stack = Rune("weapon", "Epic", "Fire DMG +8%", 2, "runes.weapon.fire_dmg")
    items = [
        Item(
            "test",
            "Example",
            p.split("_")[0],
            p,
            "Epic",
            0,
            1,
            10,
            ["HP +1"],
            0,
            [],
            ["locked"] * 5,
        )
        for p in POSITIONS
    ]
    items[0] = replace(items[0], sockets=[replace(stack, quantity=1), *["locked"] * 4])
    spare = replace(items[1], position=None, sockets=["empty", *["locked"] * 4])
    return Inventory([*items, spare, spare], [stack])


class CatalogTest(unittest.TestCase):
    def test_strict_name_and_rune_slot(self):
        catalog = build_catalog()
        self.assertEqual(
            identify_item("Deadeye’'s Blade", "weapon", catalog)[1]["name"], "Deadeye's Blade"
        )
        with self.assertRaises(ValueError):
            identify_item("Ninja Ring", "weapon", catalog)
        for slot in ("armor", "accessory"):
            effect = rune(slot, "Rare", "Basic Attack DMG Reduction +8°", catalog)
            self.assertEqual(effect.key, f"runes.{slot}.basic_atk_dmg_reduction")
            self.assertTrue(effect.text.endswith("8%"))
        stack = rune("ring", "Rare", "[Unique] When a Shuriken hits, ATK +1%", catalog)
        self.assertEqual(stack.key, "runes.ring.shuriken_atk_stack")
        self.assertIsNone(rune("ring", "Rare", "Unknown +2%", catalog).key)
        with self.assertRaises(ValueError):
            rune("ring", "Rare", "", catalog)

    def test_independent_history_keeps_copies_positions_and_sockets(self):
        store = BuildHistory(Path(self.enterContext(TemporaryDirectory())) / "builds.db")
        inventory = example()
        self.assertIsNone(store.latest_inventory())
        store.save_inventory("one", "Shuriken", inventory)
        self.assertIsNone(store.latest())
        store.save_inventory("two", "Shuriken", Inventory(inventory.items, []))
        for bad in (
            inventory.items[1:],
            inventory.items + inventory.items[:1],
            [replace(inventory.items[0], sockets=["Rare"]), *inventory.items[1:]],
        ):
            with self.assertRaises(ValueError):
                store.save_inventory("one", "Shuriken", Inventory(bad, []))
        one = store.latest_inventory("one", "Shuriken")
        self.assertEqual(one["id"], 1)
        self.assertEqual(len(one["items"]), 8)
        self.assertEqual(one["items"][0]["sockets"][0]["quantity"], 1)
        self.assertEqual(one["items"][6]["sockets"][0], "empty")
        self.assertEqual(one["runes"][0]["quantity"], 2)
        self.assertEqual(store.latest_inventory(build="Shuriken")["serial"], "two")


class RecognitionTest(unittest.TestCase):
    def test_small_changed_badge_disables_copy_reuse(self):
        image = np.zeros((232, 232, 3), np.uint8)
        image[32:200, 32:200] = 150
        self.assertTrue(vision.same_thumbnail(image, np.roll(image, 2, axis=0)))
        self.assertFalse(vision.same_thumbnail(None, image))
        other = image.copy()
        other[180:190, 180:190] = 250
        self.assertFalse(vision.same_thumbnail(image, other))

    def test_quantity_in_card_can_span_multiple_grid_stacks(self):
        image = np.zeros((2772, 1272, 3), np.uint8)
        image[700, 240] = vision.RUNE_BANNERS["Epic"]
        with patch.object(
            vision, "read", side_effect=["Weapon", "Quantity: 2", "Fire DMG +8%", "x1"]
        ):
            self.assertEqual(vision.spare_rune(image, (38, 456)).quantity, 1)

    def test_stack_uses_visible_count(self):
        image = np.zeros((2772, 1272, 3), np.uint8)
        image[700, 240] = vision.RUNE_BANNERS["Epic"]
        with patch.object(
            vision, "read", side_effect=["Weapon", "Quantity: 4", "Fire DMG +8%", "x4"]
        ):
            self.assertEqual(vision.spare_rune(image, (38, 456)).quantity, 4)
        with (
            patch.object(vision, "read", side_effect=["Weapon", "Quantity: ?"]),
            self.assertRaises(ValueError),
        ):
            vision.spare_rune(image, (38, 456))

    def test_displacement_and_empty_cell(self):
        rng = np.random.default_rng(42)
        image = rng.integers(0, 256, (2772, 1272, 3), dtype=np.uint8)
        shifted = np.roll(image, -427, axis=0)
        self.assertEqual(vision.displacement(image, shifted), 427)
        self.assertFalse(vision.same_grid(image, shifted))
        with self.assertRaises(ValueError):
            vision.displacement(image, np.zeros_like(image))
        self.assertTrue(vision.occupied(image, 38, 456))
        image[1680:2500] = [46, 33, 35]
        self.assertFalse(vision.occupied(image, 38, 456))

    def test_card_during_open_animation_is_not_actionable(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[900:968, 123:1159] = (35, 51, 89)
        y = 697 - 102
        for offset in range(-18, 19):
            for direction in (-1, 1):
                frame[y * 4 + offset, 636 + direction * offset] = 230
        with patch.object(vision, "read", return_value="Basic Stat"):
            self.assertIsNone(vision.card(frame))
            frame[:, 1149:] = 0
            self.assertEqual(vision.card(frame).close, (159, y))
            frame[y * 4, 636] = 0
            self.assertIsNone(vision.card(frame))


class VisitTest(unittest.TestCase):
    def setUp(self):
        self.phone = Mock()
        self.cancel = Mock()
        self.cancel.is_set.return_value = self.cancel.wait.return_value = False
        self.reader = Reader(self.phone, self.cancel)

    def test_item_visits_runes_and_only_closes_with_verified_cross(self):
        card = vision.Card(110, (233, 300), "item")
        sockets = vision.Card(94, (217, 280), "runes")
        item = example().items[0]
        with (
            patch.object(vision, "card", side_effect=[card] * 3 + [sockets] * 3),
            patch.object(vision, "item", return_value=replace(item, sockets=["Epic"])),
            patch.object(vision, "runes_tab", return_value=True),
            patch.object(vision, "installed", return_value=item.sockets),
        ):
            self.assertEqual(self.reader.read_item((42, 106), "weapon"), item)
        self.assertEqual(
            [x.args[0] for x in self.phone.tap.call_args_list],
            [(42, 106), (159, 534), (159, 603)],
        )

    def test_loose_rune_close_requires_same_quantity(self):
        stack = example().runes[0]
        with (
            patch.object(vision, "rune_card", return_value=True),
            patch.object(vision, "spare_rune", side_effect=[stack, replace(stack, quantity=3)]),
            self.assertRaises(RuntimeError),
        ):
            self.reader.read_rune((38, 456))
        self.assertEqual(self.phone.tap.call_count, 1)

    def test_walk_returns_home_without_taps_on_action_buttons(self):
        with (
            patch("rogue_bot.application.inventory.home", return_value=True),
            patch.object(vision, "gear_grid", return_value=True),
            patch.object(vision, "rune_grid", side_effect=[False, False, True]),
            patch.object(self.reader, "read_item", side_effect=example().items[:6]),
            patch.object(
                self.reader, "inventory", side_effect=[example().items[6:], example().runes]
            ),
        ):
            self.assertEqual(self.reader.collect(), example())
        self.assertEqual(
            [x.args[0] for x in self.phone.tap.call_args_list],
            [(85, 650), (265, 365), (48, 365), (159, 650)],
        )

    def test_changed_card_does_not_send_second_tap(self):
        card = vision.Card(110, (233, 300), "item")
        with (
            patch.object(vision, "card", side_effect=[card, card, None]),
            patch.object(vision, "item", return_value=example().items[0]),
            self.assertRaises(RuntimeError),
        ):
            self.reader.read_item((42, 106), "weapon")
        self.assertEqual(self.phone.tap.call_count, 1)

    def test_cancel_before_input_and_during_scroll(self):
        cancel = Event()
        cancel.set()
        with self.assertRaises(ScanCancelled):
            scan_inventory(self.phone, cancel, Mock())
        self.phone.tap.assert_not_called()
        self.cancel.wait.return_value = True
        with (
            patch.object(vision, "same_grid", return_value=True),
            self.assertRaises(ScanCancelled),
        ):
            self.reader.scroll(None, lambda f: True)
        self.phone.send_input.assert_called_once()
        self.phone.tap.assert_not_called()

    def test_partial_last_row_and_duplicates(self):
        self.reader.scroll = Mock(side_effect=["first", "second"])
        self.reader.expect = Mock(side_effect=["first"] * 16 + ["second"] * 2)
        self.reader.verify = Mock()
        read_cell = Mock(return_value="same")
        with (
            patch.object(vision, "same_grid", side_effect=lambda a, b: a == b),
            patch.object(vision, "displacement", return_value=421),
            patch.object(
                vision, "occupied", side_effect=lambda page, x, y: page == "first" or x < 159
            ),
        ):
            items = self.reader.inventory(lambda a: True, read_cell)
        self.assertEqual(items, ["same"] * 17)
        self.assertEqual(read_cell.call_args.args[0], (98, 572))
