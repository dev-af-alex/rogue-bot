import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import numpy as np

from rogue_bot.adapters.catalog import build_catalog, policy
from rogue_bot.adapters.storage.build import BuildHistory
from rogue_bot.adapters.vision.stats import GLYPHS, glyph, parse_page, stat_label
from rogue_bot.application.build import ScanCancelled, scan
from rogue_bot.domain.build import BASE, FINAL, curve, merge_page, reading, shuriken_hit
from rogue_bot.domain.layout import STANDARD
from tools.import_build import rune_curves

BASIC = [reading(name, "1m") for name in BASE]
END = [reading(name, "2m") for name in FINAL]


class CatalogTest(unittest.TestCase):
    def test_equipment_and_runes(self):
        catalog = build_catalog()
        self.assertEqual(len(catalog["gear"]), 61)
        self.assertEqual(sum("stats" in item for item in catalog["gear"].values()), 44)
        self.assertEqual(
            catalog["gear"]["equipment.weapon.ember_staff"]["stats"]["Epic"]["Magical damage"],
            12.5,
        )
        self.assertEqual(len(catalog["runes"]), 92)
        for rune in catalog["runes"].values():
            self.assertTrue(rune["effects"])
            self.assertTrue(rune["curves"] or rune["minimum"] == "Mythic")
            for curve_data in rune["curves"]:
                self.assertIn(rune["minimum"], curve_data["values"])
        items = catalog["gear"]
        katana = items["equipment.weapon.katana"]
        self.assertEqual(items[katana["awakens_to"]]["name"], "Blossom Whisper")
        extra = catalog["runes"]["runes.weapon.extra_shuriken"]
        self.assertEqual(extra["slot"], katana["slot"])
        self.assertTrue(extra["unique"])
        trigger = extra["effects"][0]["triggers"][0]
        self.assertEqual(trigger["e"], 3)
        move = catalog["attacks"][trigger["o"][0]]
        self.assertEqual(move["hit"], "50% of ATK")
        self.assertEqual(move["tags"], ["Skill", "PhysicalDamage", "Shuriken"])
        stack = catalog["runes"]["runes.ring.shuriken_atk_stack"]
        self.assertEqual(stack["slot"], "ring")
        self.assertEqual(stack["curves"][1]["values"]["Mythic"], 30)

    def test_skill_references(self):
        catalog = build_catalog()
        self.assertLessEqual(policy().skills.keys(), catalog["skills"].keys())
        self.assertEqual(
            set(catalog["shuriken"]),
            {k for k, v in policy().skills.items() if v["category"] == "Shuriken"},
        )
        self.assertEqual(len(catalog["cards"]), 212)
        self.assertEqual(
            sum(c["category"] == "party-expedition" for c in catalog["cards"].values()), 24
        )
        self.assertTrue(
            all(c["effect"] in catalog["skills"] for c in catalog["cards"].values())
        )
        rules = catalog["skill_rules"]
        self.assertEqual(rules["element_counts"]["Elemental Stars"], ["Shuriken", 1])
        self.assertIn(["Charged Battery", "High Voltage"], rules["exclusions"])
        self.assertIn(["Deadly Stars", "Poison Shuriken"], rules["missing_card_links"])
        self.assertEqual(len(catalog["damage"]["stages"]), 36)

    def test_multiple_curves_and_rejected_missing_number(self):
        ladder = "<div class='lad'><i class='r6'>Myt <b>-1.5%</b></i></div>"
        data = rune_curves(ladder + "<span class='sub'>chance</span>" + ladder)
        self.assertEqual(data[1], dict(metric="chance", unit="%", values={"Mythic": -1.5}))
        with self.assertRaises(ValueError):
            rune_curves(ladder.replace("-1.5", "?"))

    def test_shuriken_uses_tag_product_and_whole_boost(self):
        stats = {
            "Final ATK": 10000,
            "Shuriken DMG Multiplier": 0.1,
            "Skill DMG": 50,
            "Physical DMG": 100,
            "Shuriken DMG": 100,
            "Final DMG Boost": 125,
            "Weapon Attack DMG": 200,
            "Crit Damage %": 150,
            "DMG vs Boss": 25,
        }
        self.assertEqual(shuriken_hit(stats, build_catalog()), 45000)
        self.assertEqual(shuriken_hit(stats, build_catalog(), critical=True), 67500)
        self.assertEqual(shuriken_hit(stats, build_catalog(), boss=True), 56250)
        self.assertEqual(
            shuriken_hit(stats, build_catalog(), defense=90000, reduction=20), 3600
        )
        self.assertAlmostEqual(curve(90), 0.573684, places=5)
        self.assertAlmostEqual(curve(100, 15), 0.65)


class RecognitionTest(unittest.TestCase):
    def test_scrolled_versus_and_unknown_label(self):
        self.assertEqual(stat_label("Mount HP®"), "Mount HP%")
        self.assertEqual(stat_label("DMG Reduction us Boss"), "DMG Reduction vs Boss")
        with self.assertRaises(ValueError):
            stat_label("DMG Reduction vs Unknown")

    def test_numeric_glyphs_and_units(self):
        for number, pattern in GLYPHS.items():
            mask = np.array([[ch == "#" for ch in row] for row in pattern.split("/")])
            self.assertEqual(glyph(np.kron(mask, np.ones((4, 4), bool))), number)
        self.assertEqual(reading("Final HP", "1.2b").value, 1_200_000_000)
        self.assertEqual(reading("Skill Crit Rate", "+2.5%").value, 2.5)
        self.assertEqual(reading("Shuriken DMG Multiplier", "+0.02").unit, "coefficient")
        with self.assertRaises(ValueError):
            reading("Crit Rate", "12")
        with self.assertRaises(ValueError):
            glyph(np.ones((30, 50), bool))

    def test_page_keeps_decimal_and_discards_clipped_row(self):
        image = np.full((2772, 1272, 3), 220, np.uint8)
        image[736:748, 160:280] = 0
        image[810:842, 160:280] = 0
        image[816:835, 970:989] = 0
        image[833:840, 1016:1023] = 0
        for start, digit in [(992, "1"), (1026, "5")]:
            mask = np.array([[ch == "#" for ch in row] for row in GLYPHS[digit].split("/")])
            image[812:840, start : start + 20][np.kron(mask, np.ones((4, 4), bool))] = 0
        image[810:842, 1050:1075] = 0
        with patch(
            "rogue_bot.adapters.vision.stats.recognize_mask", return_value="Skill Crit Rate"
        ):
            self.assertEqual(parse_page(image, STANDARD), [reading("Skill Crit Rate", "+1.5%")])

    def test_no_gaps_or_inconsistent_overlap(self):
        self.assertEqual(merge_page(BASIC, BASIC[1:] + END), BASIC + END)
        for page in [
            END,
            BASIC,
            BASIC[-1:] + END,
            BASIC[1:] + BASIC[:1],
            [BASIC[1], reading("Base DEF", "2m"), *END],
        ]:
            with self.assertRaises(ValueError):
                merge_page(BASIC, page)
        with self.assertRaises(ValueError):
            merge_page([], END)


class ScrollTest(unittest.TestCase):
    def setUp(self):
        self.phone = Mock()
        self.cancel = Mock()
        self.cancel.is_set.return_value = self.cancel.wait.return_value = False

        def mock(name, value):
            return self.enterContext(
                patch("rogue_bot.application.build." + name, return_value=value)
            )

        self.home = mock("home_screen", True)
        mock("equipment", STANDARD)
        self.details = mock("details", STANDARD)
        self.stable = mock("same_table", True)
        self.parse = mock("parse_page", BASIC + END)

    def test_wait_for_inertia_before_reading(self):
        self.stable.side_effect = [False] * 7 + [True] * 5
        self.parse.side_effect = [BASIC, BASIC[1:] + END]
        self.assertEqual(scan(self.phone, self.cancel), BASIC + END)
        self.phone.scroll_stats.assert_called_once()
        self.assertEqual(
            self.phone.tap.call_args_list,
            [
                call(point, False, cancelled=self.cancel.is_set)
                for point in [(85, 650), (209, 278), (159, 578), (159, 650)]
            ],
        )

    def test_changed_home_cancels_first_tap(self):
        self.home.side_effect = [True, None]
        with self.assertRaises(RuntimeError):
            scan(self.phone, self.cancel)
        self.phone.tap.assert_not_called()

    def test_changed_table_cancels_swipe(self):
        self.parse.return_value = BASIC
        self.stable.side_effect = [True, False]
        with self.assertRaises(RuntimeError):
            scan(self.phone, self.cancel)
        self.phone.scroll_stats.assert_not_called()
        self.assertEqual(self.phone.tap.call_count, 2)

    def test_cancel_during_reading(self):
        def cancel(*args):
            self.cancel.is_set.return_value = True
            return BASIC

        self.parse.side_effect = cancel
        with self.assertRaises(ScanCancelled):
            scan(self.phone, self.cancel)
        self.phone.scroll_stats.assert_not_called()


class HistoryTest(unittest.TestCase):
    def test_profile_history_and_rollback(self):
        history = BuildHistory(Path(self.enterContext(TemporaryDirectory())) / "builds.db")
        self.assertIsNone(history.latest())
        history.save("a", "Shuriken", BASIC + END)
        history.save("b", "Shuriken", BASIC + END)
        history.save("a", "Fire", BASIC + END)
        with self.assertRaises(ValueError):
            history.save("a", "Shuriken", BASIC)
        with self.assertRaises(sqlite3.IntegrityError):
            history.save("a", "Shuriken", BASIC + BASIC + END)
        self.assertEqual(history.latest("a", "Shuriken")["id"], 1)
        history.save("a", "Shuriken", BASIC + END)
        self.assertEqual(history.latest("a", "Shuriken")["id"], 4)
        with closing(sqlite3.connect(history.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM stats").fetchone()[0], 24)
