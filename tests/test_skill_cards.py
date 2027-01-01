import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import (
    ocr,
    screens,
    skill_cards,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.layout import STANDARD
from rogue_bot.domain.series import Series
from tests.support import decide, make_session, target


class PowerUpTest(unittest.TestCase):
    def test_shifted_next_requires_matching_title_and_button(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 35, dtype=np.uint8)
        frame[288 * 4, [51 * 4, 266 * 4]] = (0, 168, 217)
        labels = {(110, 562, 207, 605): "NEXT", (97, 270, 222, 309): "POWER UP!"}
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view, {"screen": "power_next", "shifted": True})
            run = Series(1, phase="playing")
            point = (159, 583)
            self.assertEqual(plan(view, run, set(), frame), ("power_next", point))
            self.assertFalse(stale(frame, view, point, run, None))
            labels[110, 562, 207, 605] = "Buy"
            self.assertTrue(stale(frame, view, point, run, None))
            labels[110, 562, 207, 605] = "NEXT"
            labels[97, 270, 222, 309] = "SHOP"
            self.assertTrue(stale(frame, view, point, run, None))

    def test_double_power_up_rechecks_step_and_shifted_cards(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 35, dtype=np.uint8)
        frame[199 * 4, [51 * 4, 266 * 4]] = (0, 168, 217)
        markers = frame[258 * 4]
        active, inactive = (74, 112, 215), (170, 134, 135)
        markers[[140 * 4, 165 * 4]] = active, inactive
        labels = {
            (92, 188, 225, 214): "POWER UP!",
            (83, 224, 233, 245): "Select a Skill to learn!",
            (89, 282, 285, 302): "Fire Wave+",
            (89, 365, 285, 385): "Counter Icicle+",
            (89, 448, 285, 468): "Poison Strike Lv. 2+",
        }
        series = Series(1, phase="playing")
        with patch.object(ocr, "read", lambda _, box, *a, **kw: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view["skills"], ["Fire Wave", "Counter Icicle", "Poison Strike"])
            action, point = plan(view, series, set(view["skills"]), frame)
            self.assertEqual((action, point), ("Counter Icicle", (156, 404)))
            self.assertFalse(stale(frame, view, point, series, None))
            markers[[140 * 4, 165 * 4]] = inactive
            self.assertEqual(screens.local(frame), {"screen": "settling"})
            markers[[140 * 4, 165 * 4]] = inactive, active
            self.assertTrue(stale(frame, view, point, series, None))
            second = screens.local(frame)
            self.assertEqual(second["skills"], view["skills"])
            labels[89, 365, 285, 385] = "Warrior"
            self.assertTrue(stale(frame, second, point, series, None))
            labels[89, 365, 285, 385] = ""
            self.assertEqual(screens.local(frame), {"screen": "settling"})
            self.assertTrue(stale(frame, second, point, series, None))
            labels[92, 188, 225, 214] = "BUY"
            self.assertIsNone(screens.quick_dialog(frame, None))

    def test_single_trash_fallback_has_same_contract_for_both_layouts(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext
        from rogue_bot.domain.layout import HIGHER, STANDARD

        for layout in (STANDARD, HIGHER):
            dy = layout.skills
            frame = np.full((2772, 1272, 3), 35, np.uint8)
            ocr.crop(frame, (100, 303 - dy, 260, 329 - dy))[:] = 180
            labels = {
                (70, 197 - dy, 245, 232 - dy): "POWER UP!",
                (89, 266 - dy, 285, 286 - dy): "Trash |",
                (89, 266 - dy, 200, 286 - dy): "Trash",
            }
            with (
                self.subTest(layout=layout),
                patch.object(
                    ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
                ),
            ):
                # Color probes can be absent while the title and cards are legible.
                offer = screens.local(frame)
                self.assertIsNotNone(offer)
                self.assertEqual(offer.get("cards"), ["Trash"])
                event = EncounterContext()
                self.assertEqual(event.recheck(offer, lambda: 0)["screen"], "wait")
                view = event.recheck(offer, lambda: 1)
                run = Series(1, phase="playing")
                point = (156, 305 - dy)
                self.assertEqual(plan(view, run, set(), frame), ("forced_trash", point))
                self.assertFalse(stale(frame, view, point, run, None))
                labels[89, 266 - dy, 200, 286 - dy] = "Trask"
                self.assertTrue(stale(frame, view, point, run, None))

    def test_higher_forced_trash_requires_empty_slots_and_two_matching_frames(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext

        frame = np.full((2772, 1272, 3), 25, np.uint8)
        frame[199 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        ocr.crop(frame, (100, 289, 260, 315))[:] = 180
        labels = {
            (70, 183, 245, 218): "POWER UP!",
            (89, 252, 285, 272): "Trash ;",
            (89, 252, 200, 272): "Trash",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            event = EncounterContext()
            partial = screens.local(frame)
            self.assertEqual(partial.get("cards"), ["Trash"])
            self.assertEqual(event.recheck(partial, lambda: 0)["screen"], "wait")
            view = event.recheck(partial, lambda: 1)
            series = Series(1, phase="playing")
            self.assertEqual(plan(view, series, set(), frame), ("forced_trash", (156, 291)))
            self.assertFalse(stale(frame, view, (156, 291), series, None))
            ocr.crop(frame, (100, 372, 260, 398))[:] = 180
            self.assertTrue(stale(frame, view, (156, 291), series, None))

    def test_emulator_waits_for_dialog_animation(self):
        for screen in ("power_next", "modifiers"):
            with self.subTest(screen=screen):
                run = make_session(self)
                run.phone.mode = "grpc"
                run.record = Mock()
                run.clock = Mock(side_effect=[0, 0.3, 0.8])
                view = {"screen": screen}
                self.assertTrue(run.animation_pending(None, view))
                self.assertTrue(run.animation_pending(None, view))
                self.assertFalse(run.animation_pending(None, view))
                run.phone.tap.assert_not_called()

    def test_centered_trash_requires_empty_second_slot(self):
        for offset in (0, 24):
            with self.subTest(offset=offset):
                self.check_centered_trash(offset)

    def check_centered_trash(self, dy):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[(255 + dy) * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        ocr.crop(frame, (100, 346 + dy, 260, 372 + dy))[:] = 180
        labels = {
            (92, 242 + dy, 225, 270 + dy): "POWER UP!",
            (83, 278 + dy, 233, 299 + dy): "Select a Skill to learn!",
            (89, 309 + dy, 285, 329 + dy): "Trash",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            event = EncounterContext()
            partial = screens.local(frame)
            self.assertEqual(event.recheck(partial, lambda: 0)["screen"], "wait")
            view = event.recheck(partial, lambda: 1)
            series = Series(1, phase="playing")
            self.assertEqual(plan(view, series, set(), frame), ("forced_trash", (156, 348)))
            self.assertFalse(stale(frame, view, (156, 348), series, None))
            ocr.crop(frame, (100, 429 + dy, 260, 455 + dy))[:] = 180
            self.assertTrue(stale(frame, view, (156, 348), series, None))

    def test_lower_three_cards_require_every_card_and_match_on_recheck(self):
        from rogue_bot.adapters.vision.verification import preview, stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[279 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        labels = {
            (92, 266, 225, 294): "LEVEL UP!",
            (83, 302, 233, 323): "Select a Skill to learn!",
        }
        names = ["Skilled Fighter", "Vampiric", "Quick Throw"]
        for row, name in zip((333, 416, 499), names, strict=True):
            ocr.crop(frame, (100, row + 37, 260, row + 63))[:] = 180
            labels[89, row, 285, row + 20] = name
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(
                view, dict(screen="skills", skills=names, reroll=False, centered_cards=True)
            )
            series = Series(1, phase="playing")
            for name, y in zip(names, (372, 455, 538), strict=True):
                self.assertEqual(target(view, name), (156, y))
            _, point = plan(view, series, set(), frame)
            self.assertFalse(stale(frame, view, point, series, preview(frame)))
            labels[89, 416, 285, 436] = ""
            self.assertTrue(stale(frame, view, point, series, preview(frame)))
            self.assertEqual(screens.local(frame), {"screen": "settling"})

    def test_centered_pair_requires_both_cards_to_match(self):
        from rogue_bot.adapters.vision.verification import preview, stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[255 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        for row in (309, 392):
            ocr.crop(frame, (100, row + 37, 260, row + 63))[:] = 180
        labels = {
            (92, 242, 225, 270): "POWER UP!",
            (83, 278, 233, 299): "Select a Skill to learn!",
            (89, 309, 285, 329): "Cleave",
            (89, 392, 285, 412): "Shuriken Throw",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = skill_cards.skill_dialog(frame, None, STANDARD, quick=True)
            self.assertIsNotNone(view)
            self.assertIsNotNone(plan(view, Series(1, phase="playing"), set(), frame)[0])
            point = target(view, "Shuriken Throw")
            self.assertEqual(point, (156, 431))
            self.assertFalse(stale(frame, view, point, Series(1), preview(frame)))
            labels[92, 242, 225, 270] = "LEVEL UP!"
            labels[113, 588, 206, 614] = "Reroll (1)"
            view = skill_cards.skill_dialog(frame, None, STANDARD)
            self.assertTrue(view["reroll"])
            labels[89, 392, 285, 412] = "Corrosion"
            self.assertTrue(stale(frame, view, point, Series(1), preview(frame)))

    def test_higher_skill_dialog_requires_fresh_matching_cards(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[199 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        cards = ["Ice Weapon", "Fire Weapon", "Lightning Weapon"]
        # A normal higher offer also matches both captions of the two-step dialog.
        labels = {
            (70, 183, 245, 218): "POWER UP!",
            (92, 188, 225, 214): "POWER UP!",
            (83, 224, 233, 245): "Select a Skill to learn!",
        }
        for row, name in zip((252, 335, 418), cards, strict=True):
            labels[89, row, 285, row + 20] = name
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.quick_dialog(frame, None)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], cards)
            self.assertEqual(target(view, "Fire Weapon"), (156, 374))
            self.assertFalse(stale(frame, view, (156, 374), Series(1), None))
            frame[258 * 4, [140 * 4, 165 * 4]] = (74, 112, 215), (170, 134, 135)
            self.assertTrue(stale(frame, view, (156, 374), Series(1), None))
            frame[258 * 4, [140 * 4, 165 * 4]] = 0
            labels[89, 335, 285, 355] = "Corrosion"
            self.assertTrue(stale(frame, view, (156, 374), Series(1), None))
            labels[70, 183, 245, 218] = ""
            self.assertIsNone(screens.quick_dialog(frame, None))

    def test_raised_three_upgrades_require_empty_fourth_slot(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.decisions import settled_offer

        frame = np.full((2772, 1272, 3), 35, dtype=np.uint8)
        cards = ["Shuriken Throw", "Affliction Affection", "Deadly Fireball"]
        for y in (278, 361, 444):
            frame[y * 4 : (y + 26) * 4] = 180

        def read_header(frame, box, *args, **kwargs):
            return "POWER UP!" if box == (50, 145, 264, 180) else ""

        with (
            patch.object(ocr, "read", side_effect=read_header),
            patch.object(skill_cards, "skill_names", return_value=cards + [None]) as names,
        ):
            offer = screens.local(frame)
            self.assertEqual(offer, {"screen": "settling", "cards": cards})
            self.assertIsNone(settled_offer(offer, None))
            view = settled_offer(offer, cards)
            action = decide(view, set())
            self.assertEqual(action, "Affliction Affection")
            point = target(view, action)
            self.assertEqual(point, (156, 363))
            self.assertFalse(stale(frame, view, point, Series(1), None))
            frame[527 * 4 : 553 * 4] = 180
            self.assertTrue(stale(frame, view, point, Series(1), None))
            names.return_value = cards + ["Energetic"]
            self.assertTrue(stale(frame, view, point, Series(1), None))

    def test_shifted_four_upgrades_use_matching_rows_and_cancel_on_change(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext

        frame = np.full((2772, 1272, 3), 35, dtype=np.uint8)
        cards = ["Lash Out", "Freezing Cold", "Ice Weapon", "Counter Rate Up"]
        labels = {(50, 131, 264, 166): "POWER UP!"}
        for y, card in zip((227, 310, 393, 476), cards, strict=True):
            labels[89, y, 285, y + 20] = card
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            offer = screens.local(frame)
            self.assertEqual(offer, dict(screen="settling", cards=cards, shifted=True))
            event = EncounterContext()
            self.assertEqual(event.recheck(offer, lambda: 0)["screen"], "wait")
            view = event.recheck(offer, lambda: 1)
            series = Series(1, phase="playing")
            action, point = plan(view, series, set(), frame)
            self.assertIn(action, cards)
            self.assertEqual(point, (156, 266 + cards.index(action) * 83))
            self.assertFalse(stale(frame, view, point, series, None))
            labels[89, 476, 285, 496] = "Corrosion"
            self.assertTrue(stale(frame, view, point, series, None))

    def test_four_upgrades_require_stable_cards(self):
        from rogue_bot.domain.decisions import settled_offer

        cards = ["Affliction Affection", "Corrosion", "Energetic", "Ultimate Poison"]
        self.assertIsNone(decide({"screen": "skills", "skills": cards}, set()))
        view = settled_offer({"screen": "settling", "cards": cards}, cards)
        self.assertEqual(decide(view, {"Ultimate Poison"}), "Corrosion")
        self.assertEqual(target(view, cards[0]), (156, 280))
        self.assertEqual(target(view, cards[-1]), (156, 529))


class SkillOfferTest(unittest.TestCase):
    def test_short_offer_only_when_unused_slots_are_dark(self):
        for header in ("LEVEL UP!", "POWER UP!"):
            for count in (1, 2):
                frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
                cards = ["Fuma Shuriken", "Energetic"][:count]
                names = cards + [None] * (3 - count)
                for y in (303, 386)[:count]:
                    frame[y * 4 : (y + 26) * 4] = 180
                with patch(
                    "rogue_bot.adapters.vision.skill_cards.skill_names", return_value=names
                ):
                    self.assertEqual(skill_cards.skill_offer(frame, header)["cards"], cards)
                    for light in (110, 180, 255):
                        frame[469 * 4 : 495 * 4] = light
                        self.assertNotIn("cards", skill_cards.skill_offer(frame, header))

    def test_late_card_cancels_tap(self):
        run = make_session(self)
        run.phone = Mock()
        view = {"screen": "skills", "settled": True, "skills": ["Fuma Shuriken"]}
        with patch(
            "rogue_bot.adapters.vision.verification.local",
            side_effect=[
                {"screen": "settling", "cards": ["Fuma Shuriken"]},
                {"screen": "settling", "cards": ["Fuma Shuriken", "Energetic"]},
                {"screen": "settling"},
            ],
        ):
            self.assertFalse(run.stale(view, (156, 305)))
            self.assertTrue(run.stale(view, (156, 305)))
            self.assertTrue(run.stale(view, (156, 305)))

    def test_auto_upgrade_needs_next_and_power_title(self):
        for labels, expected in (
            (["NEXT", "POWER UP!"], True),
            (["NEXT", "SHOP"], False),
            ([""], False),
        ):
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels):
                self.assertEqual(skill_cards.power_next(None), expected)

    def test_unreadable_row_anywhere_defers_selection(self):
        for missing in range(3):
            names = ["Dispel", "Warrior", "Cleave"]
            names[missing] = None
            frame = np.full((2772, 1272, 3), 202, dtype=np.uint8)
            with (
                patch("rogue_bot.adapters.vision.skill_cards.skill_names", return_value=names),
                patch("rogue_bot.adapters.vision.ocr.read", return_value="LEVEL UP!"),
            ):
                self.assertEqual(
                    skill_cards.skill_offer(frame, "LEVEL UP!"), {"screen": "settling"}
                )

    def test_second_flash_recovers_only_a_known_power_up(self):
        names = ["Shields Up!", None, "Cleave"]
        with patch("rogue_bot.adapters.vision.ocr.read", return_value="Warrior Lv. 2+ |"):
            self.assertIsNone(skill_cards.recover_power_up(names, set(), None))
            self.assertEqual(
                skill_cards.recover_power_up(names, {"Warrior"}, None)["skills"],
                ["Shields Up!", "Warrior", "Cleave"],
            )

    def test_glare_during_deal_allows_fresh_local_read_before_codex(self):
        run = make_session(self)
        run.clock = Mock(side_effect=[0, 0.39, 0.8, 2, 3.5])
        dealing = {"screen": "settling"}
        for _ in range(3):
            self.assertEqual(run.recheck(dealing), {"screen": "wait", "reason": "dealing"})
        offer = {"screen": "skills", "skills": ["Dispel", "Skilled Fighter", "Exoplating"]}
        self.assertEqual(decide(run.recheck(offer), set()), "Dispel")
        self.assertEqual(run.recheck(dealing)["screen"], "wait")
        self.assertIsNone(run.recheck(dealing))
        run.phone.tap.assert_not_called()
