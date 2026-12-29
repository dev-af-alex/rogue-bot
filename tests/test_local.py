import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import screens as vision
from rogue_bot.application.session import plan
from rogue_bot.domain import strategy
from rogue_bot.domain.series import Series
from tests.support import decide, make_session, target


class GameSpeedTest(unittest.TestCase):
    def test_read_maximum_without_cycling_speed(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        with (
            patch.object(vision, "speed_visible", return_value=True),
            patch.object(
                vision,
                "read",
                side_effect=lambda _, box, t: (
                    "x4" if box == (42, 648, 66, 667) and t == 150 else "XG"
                ),
            ),
        ):
            self.assertEqual(vision.game_speed(frame), 4)
            self.assertIsNone(vision.speed_control(frame))

    def test_wait_for_speed_transition_without_repeating_a_stuck_button(self):
        run = make_session(self)
        run.clock = Mock(return_value=0.2)
        run.last_action = 0
        run.record = Mock()
        view = {"screen": "speed", "multiplier": 2}
        run.previous = ("speed", None, view)
        self.assertTrue(run.animation_pending(None, view))
        run.clock.return_value = 1
        self.assertFalse(run.animation_pending(None, dict(view, multiplier=3)))
        with self.assertRaises(RuntimeError):
            run.animation_pending(None, view)
        run.phone.tap.assert_not_called()

    def test_raise_only_visible_lower_speeds_and_verify_latest_frame(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        badge = vision.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        playing = Series(1, phase="playing")
        for value in (1, 2, 3):
            with patch.object(vision, "read", return_value=f"x{value}"):
                view = vision.local(frame)
                self.assertEqual(view, {"screen": "speed", "multiplier": value})
                self.assertEqual(plan(view, playing, set(), frame), ("speed", (41, 659)))
                self.assertEqual(plan(view, Series(1), set(), frame), (None, None))
                self.assertFalse(stale(frame, view, (41, 659), playing, None))
        for label in ("x4", "x10", "1", "", "x2.5"):
            with patch.object(vision, "read", return_value=label):
                self.assertEqual(vision.local(frame), {"screen": "wait"})
                self.assertTrue(stale(frame, view, (41, 659), playing, None))
        self.assertIsNone(decide({"screen": "speed", "multiplier": 4}, set()))
        badge[:] = 0
        with patch.object(vision, "read", return_value="x3"):
            self.assertTrue(stale(frame, view, (41, 659), playing, None))


class PowerUpTest(unittest.TestCase):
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
        with patch.object(vision, "read", lambda _, box, *a, **kw: labels.get(box, "")):
            view = vision.local(frame)
            self.assertEqual(view["skills"], ["Fire Wave", "Counter Icicle", "Poison Strike"])
            action, point = plan(view, series, set(view["skills"]), frame)
            self.assertEqual((action, point), ("Counter Icicle", (156, 404)))
            self.assertFalse(stale(frame, view, point, series, None))
            markers[[140 * 4, 165 * 4]] = inactive
            self.assertEqual(vision.local(frame), {"screen": "settling"})
            markers[[140 * 4, 165 * 4]] = inactive, active
            self.assertTrue(stale(frame, view, point, series, None))
            second = vision.local(frame)
            self.assertEqual(second["skills"], view["skills"])
            labels[89, 365, 285, 385] = "Warrior"
            self.assertTrue(stale(frame, second, point, series, None))
            labels[89, 365, 285, 385] = ""
            self.assertEqual(vision.local(frame), {"screen": "settling"})
            self.assertTrue(stale(frame, second, point, series, None))
            labels[92, 188, 225, 214] = "BUY"
            self.assertIsNone(vision.quick_dialog(frame, None))

    def test_single_trash_fallback_has_same_contract_for_both_layouts(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext
        from rogue_bot.domain.layout import HIGHER, STANDARD

        for layout in (STANDARD, HIGHER):
            dy = layout.skills
            frame = np.full((2772, 1272, 3), 35, np.uint8)
            vision.crop(frame, (100, 303 - dy, 260, 329 - dy))[:] = 180
            labels = {
                (70, 197 - dy, 245, 232 - dy): "POWER UP!",
                (89, 266 - dy, 285, 286 - dy): "Trash |",
                (89, 266 - dy, 200, 286 - dy): "Trash",
            }
            with (
                self.subTest(layout=layout),
                patch.object(
                    vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
                ),
            ):
                # Color probes can be absent while the title and cards are legible.
                offer = vision.local(frame)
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
        vision.crop(frame, (100, 289, 260, 315))[:] = 180
        labels = {
            (70, 183, 245, 218): "POWER UP!",
            (89, 252, 285, 272): "Trash ;",
            (89, 252, 200, 272): "Trash",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            event = EncounterContext()
            partial = vision.local(frame)
            self.assertEqual(partial.get("cards"), ["Trash"])
            self.assertEqual(event.recheck(partial, lambda: 0)["screen"], "wait")
            view = event.recheck(partial, lambda: 1)
            series = Series(1, phase="playing")
            self.assertEqual(plan(view, series, set(), frame), ("forced_trash", (156, 291)))
            self.assertFalse(stale(frame, view, (156, 291), series, None))
            vision.crop(frame, (100, 372, 260, 398))[:] = 180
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
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.encounters import EncounterContext

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[255 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        vision.crop(frame, (100, 346, 260, 372))[:] = 180
        labels = {
            (92, 242, 225, 270): "POWER UP!",
            (83, 278, 233, 299): "Select a Skill to learn!",
            (89, 309, 285, 329): "Trash",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            event = EncounterContext()
            partial = vision.local(frame)
            self.assertEqual(event.recheck(partial, lambda: 0)["screen"], "wait")
            view = event.recheck(partial, lambda: 1)
            series = Series(1, phase="playing")
            self.assertEqual(plan(view, series, set(), frame), ("forced_trash", (156, 348)))
            self.assertFalse(stale(frame, view, (156, 348), series, None))
            vision.crop(frame, (100, 429, 260, 455))[:] = 180
            self.assertTrue(stale(frame, view, (156, 348), series, None))

    def test_centered_pair_requires_both_cards_to_match(self):
        from rogue_bot.adapters.vision.verification import preview, stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[255 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        for row in (309, 392):
            vision.crop(frame, (100, row + 37, 260, row + 63))[:] = 180
        labels = {
            (92, 242, 225, 270): "POWER UP!",
            (83, 278, 233, 299): "Select a Skill to learn!",
            (89, 309, 285, 329): "Cleave",
            (89, 392, 285, 412): "Shuriken Throw",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.skill_dialog(frame, None, vision.STANDARD, quick=True)
            self.assertIsNotNone(view)
            self.assertIsNotNone(plan(view, Series(1, phase="playing"), set(), frame)[0])
            point = target(view, "Shuriken Throw")
            self.assertEqual(point, (156, 431))
            self.assertFalse(stale(frame, view, point, Series(1), preview(frame)))
            labels[92, 242, 225, 270] = "LEVEL UP!"
            labels[113, 588, 206, 614] = "Reroll (1)"
            view = vision.skill_dialog(frame, None, vision.STANDARD)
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
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.quick_dialog(frame, None)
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
            self.assertIsNone(vision.quick_dialog(frame, None))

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
            patch.object(vision, "read", side_effect=read_header),
            patch.object(vision, "skill_names", return_value=cards + [None]) as names,
        ):
            offer = vision.local(frame)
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

    def test_four_upgrades_require_stable_cards(self):
        from rogue_bot.domain.decisions import settled_offer

        cards = ["Affliction Affection", "Corrosion", "Energetic", "Ultimate Poison"]
        self.assertIsNone(decide({"screen": "skills", "skills": cards}, set()))
        view = settled_offer({"screen": "settling", "cards": cards}, cards)
        self.assertEqual(decide(view, {"Ultimate Poison"}), "Corrosion")
        self.assertEqual(target(view, cards[0]), (156, 280))
        self.assertEqual(target(view, cards[-1]), (156, 529))


class VendorTest(unittest.TestCase):
    def test_forced_pair_preserves_basic_attacks_in_either_order(self):
        trip = "50% chance to trip and take damage instead of Basic Attacking"
        initiative = "Enemies will always act first"
        self.assertEqual(strategy.vendor_side(trip, initiative), "right")
        self.assertEqual(strategy.vendor_side(initiative + ".", trip), "left")
        self.assertIsNone(strategy.vendor_side(trip, "Enemies act first"))

    def test_either_side_can_have_a_dangerous_curse(self):
        for curse in (
            "50% chance to trip when attacking.",
            "You get tripped.",
            "Tripping on attack",
            "Enemies always move first.",
            "Enemy attacks first",
            "Enemies go first",
            "Enemies will attack you first.",
        ):
            with self.subTest(curse=curse):
                safe = "Shop prices are doubled."
                self.assertEqual(strategy.vendor_side(curse, safe), "right")
                self.assertEqual(strategy.vendor_side(safe, curse), "left")

    def test_ties_preserve_hp_then_revives(self):
        revives = "Revives are disabled."
        self.assertEqual(strategy.vendor_side(revives, "Shop prices are doubled."), "right")
        self.assertEqual(
            strategy.vendor_side(revives, "Lose 5% Max HP after each battle"), "left"
        )
        self.assertEqual(strategy.vendor_side(revives, "Enemies attack first"), "left")

    def test_no_blind_signing(self):
        for left, right in [
            ("", "Enemies attack first"),
            ("???", "abcd"),
            ("Chance to trip", "Enemies act first"),
        ]:
            self.assertIsNone(strategy.vendor_side(left, right))

    def test_vendor_uses_sign_buttons_only_during_play(self):
        series = Series(1, phase="playing")
        for curses, choice in [
            (
                ["Enemies move first.", "Shop prices are doubled."],
                ("right", (237, 657)),
            ),
            (["Revives are disabled.", "Chance to trip"], ("left", (80, 657))),
        ]:
            view = {"screen": "vendor", "curses": curses}
            self.assertEqual(plan(view, series, set(), None), choice)
            self.assertEqual(plan(view, Series(1), set(), None), (None, None))


class BanditDiceTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.labels = {(19, 95, 301, 135): "Captured by Bandits!"}
        self.enterContext(patch.object(vision, "read", self.read_label))

    def read_label(self, frame, box, *args):
        return self.labels.get(box, "")

    def test_automatic_rolls_get_time_to_finish_but_cannot_block_forever(self):
        from rogue_bot.domain.encounters import EncounterContext

        event = EncounterContext()
        rolling = vision.event_screen(self.frame, None)
        for elapsed in (0, 2.85, 5.7, 7):
            view = event.recheck(rolling, lambda: elapsed)
            self.assertEqual(view, {"screen": "wait", "reason": "bandit dice"})
            self.assertIsNone(decide(view, set()))
        self.assertIsNone(event.recheck(rolling, lambda: 8))

    def test_one_obscured_letter_still_requires_the_rest_of_the_title(self):
        for title in ("Capt2red by Bandits!", "Captcred by Bandits!", "Captfred by Bandits!"):
            with self.subTest(title=title):
                self.labels[19, 95, 301, 135] = title
                self.assertEqual(
                    vision.event_screen(self.frame, None),
                    {"screen": "retry", "reason": "bandit dice"},
                )
        self.labels[19, 95, 301, 135] = "Defeated by Bandits!"
        self.assertIsNone(vision.event_screen(self.frame, None))

    def test_continue_prompt_takes_priority_over_dice_wait(self):
        from rogue_bot.domain.encounters import EncounterContext

        event = EncounterContext()
        rolling = vision.event_screen(self.frame, None)
        self.assertEqual(event.recheck(rolling, lambda: 0)["screen"], "wait")
        self.labels[77, 650, 245, 684] = "Tap to Continue"
        prompt = vision.event_screen(self.frame, None)
        self.assertEqual(decide(event.recheck(prompt, lambda: 1), set()), "dismiss")


class LocalRecognitionTest(unittest.TestCase):
    def test_loading_over_result_does_not_repeat_continue(self):
        frame = np.full((2772, 1272, 3), 18, dtype=np.uint8)
        vision.crop(frame, (110, 340, 210, 355))[:] = 255
        with (
            patch("rogue_bot.adapters.vision.screens.read", return_value="Loading..."),
            patch("rogue_bot.adapters.vision.screens.battle_result") as result,
        ):
            self.assertEqual(vision.local(frame), {"screen": "wait", "reason": "loading"})
            result.assert_not_called()

    def test_combat_retry_never_masks_a_visible_die(self):
        frame = np.full((2772, 1272, 3), 100, dtype=np.uint8)
        for die in (None, "roll"):
            with (
                patch(
                    "rogue_bot.adapters.vision.screens.automatic_play",
                    side_effect=[False, True],
                ) as auto,
                patch("rogue_bot.adapters.vision.screens.dice_state", return_value=die),
                patch("rogue_bot.adapters.vision.screens.read", return_value=""),
            ):
                view = vision.local(frame)
                if die:
                    self.assertIsNone(view)
                    self.assertEqual(auto.call_count, 1)
                else:
                    self.assertEqual(view, {"screen": "wait", "reason": "auto combat"})

    def test_dark_crown_animation_only_waits(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        vision.crop(frame, (145, 95, 175, 140))[:] = (125, 242, 255)
        self.assertEqual(vision.local(frame), {"screen": "wait", "reason": "victory animation"})
        with patch("rogue_bot.adapters.vision.screens.read", side_effect=["", "", "Continue"]):
            self.assertEqual(vision.continue_point(frame), (92, 616))
        with patch("rogue_bot.adapters.vision.screens.read", return_value="x2 Rewards"):
            self.assertIsNone(vision.continue_point(frame))

    def test_higher_victory_cancels_when_continue_moves(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (80, 227, 239, 270): "30 Rolls",
            (74, 140, 245, 181): "VIGTORY!",
            (26, 574, 154, 631): "Continue",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertEqual(view, {"screen": "victory", "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("victory", (92, 598)))
            self.assertFalse(stale(frame, view, (92, 598), run, None))
            labels[26, 574, 154, 631] = "x2"
            labels[99, 565, 219, 604] = "Continue"
            self.assertTrue(stale(frame, view, (92, 598), run, None))
            self.assertEqual(plan(view, run, set(), frame), ("victory", (159, 584)))
            labels[80, 227, 239, 270] = "9 Rolls"
            self.assertTrue(stale(frame, view, (159, 584), run, None))

    def test_higher_dice_battle_rechecks_title_and_score(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (70, 25, 245, 62): "Dice Battle!",
            (46, 624, 140, 659): "STAND",
            (137, 522, 208, 555): "0/21",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertEqual(view, {"screen": "dice", "points": 0, "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("throw", (224, 637)))
            self.assertFalse(stale(frame, view, (224, 637), run, None))
            labels[137, 522, 208, 555] = "18/21"
            self.assertTrue(stale(frame, view, (224, 637), run, None))
            self.assertEqual(plan(vision.local(frame), run, set(), frame), ("stand", (91, 637)))
            labels[46, 624, 140, 659] = "CLAIM"
            self.assertEqual(plan(vision.local(frame), run, set(), frame), ("claim", (91, 637)))
            del labels[70, 25, 245, 62]
            self.assertTrue(stale(frame, view, (224, 637), run, None))

    def test_higher_anvil_requires_take_before_input(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {(40, 38, 279, 72): "Blacksmith's Anvil", (49, 593, 149, 634): "Take"}
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertEqual(view, {"screen": "anvil", "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("anvil", (100, 612)))
            self.assertFalse(stale(frame, view, (100, 612), run, None))
            labels[49, 593, 149, 634] = "Enhance"
            self.assertTrue(stale(frame, view, (100, 612), run, None))

    def test_higher_shop_price_icon_can_cover_the_yellow_probe(self):
        frame = np.full((2772, 1272, 3), 75, np.uint8)
        vision.crop(frame, (258, 422, 264, 426))[:] = (242, 203, 152)
        frame[332 * 4, 250 * 4] = (0, 193, 249)
        frame[336 * 4, 250 * 4] = (52, 26, 0)
        labels = {
            (40, 640, 123, 670): "Exit",
            (150, 632, 238, 657): "Reroll",
            (85, 291, 290, 312): "Poison Strike",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], ["Poison Strike", "", ""])
            frame[332 * 4, 250 * 4] = 90
            self.assertEqual(vision.local(frame)["skills"], ["", "", ""])

    def test_higher_shop_requires_silver_footer_and_unchanged_stock(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        vision.crop(frame, (168, 264, 174, 270))[:] = (242, 203, 152)
        frame[336 * 4, 250 * 4] = (5, 200, 220)
        labels = {
            (40, 640, 123, 670): "Exit",
            (150, 632, 238, 657): "Reroll",
            (85, 291, 290, 312): "Fire Weapon",
            (24, 36, 69, 57): "243",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], ["Fire Weapon", "", ""])
            self.assertEqual(view["balance_label"], "243")
            point = target(view, "Fire Weapon")
            self.assertEqual(point, (270, 339))
            self.assertFalse(stale(frame, view, point, Series(1), None))
            labels[85, 291, 290, 312] = "Ice Weapon"
            self.assertTrue(stale(frame, view, point, Series(1), None))
            del labels[40, 640, 123, 670]
            self.assertIsNone(vision.local(frame))

    def test_silver_shop_skips_board_ocr_and_retries_unreadable_stock(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        vision.crop(frame, (168, 280, 174, 286))[:] = (242, 203, 152)
        stock = {"screen": "shop", "skills": ["", "", ""]}
        with (
            patch("rogue_bot.adapters.vision.screens.read", side_effect=["Exit", "Reroll"]),
            patch("rogue_bot.adapters.vision.screens.shop", side_effect=[None, stock]) as shop,
            patch("rogue_bot.adapters.vision.screens.shop_path") as path,
        ):
            self.assertEqual(vision.local(frame), stock)
            path.assert_not_called()
            self.assertEqual(shop.call_count, 2)

    def test_higher_token_balance_rechecked_at_path(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        vision.crop(frame, (4, 42, 26, 49))[:] = (242, 203, 152)
        labels = {
            (57, 606, 142, 631): "Path A",
            (176, 606, 262, 631): "Path B",
            (24, 36, 69, 57): "86",
        }
        with patch.object(vision, "read", side_effect=lambda _, box, *a: labels.get(box, "")):
            view = vision.read_path(frame, ["shop", "camp"], False)
            self.assertEqual(view, {"screen": "path", "shop_side": "left", "tokens": 86})
            self.assertEqual(plan(view, Series(1, phase="playing"), set(), None)[0], "right")
            labels[24, 36, 69, 57] = "8?"
            self.assertIsNone(vision.read_path(frame, ["shop", "camp"], False))

    def test_path_retries_merged_digits_before_choosing_camp(self):
        for balance, side in [("88", "right"), ("190", "left"), ("8?", None)]:
            with (
                self.subTest(balance=balance),
                patch(
                    "rogue_bot.adapters.vision.screens.read",
                    side_effect=["PathA", "Path B", "", balance],
                ) as read,
            ):
                frame = np.zeros((2772, 1272, 3), np.uint8)
                view = vision.read_path(frame, ["shop", "camp"], False)
                read.assert_called_with(frame, (24, 71, 69, 92), 225)
                if side is None:
                    self.assertIsNone(view)
                else:
                    self.assertEqual(view["tokens"], int(balance))
                    self.assertEqual(
                        plan(view, Series(1, phase="playing"), set(), None)[0], side
                    )

    def test_house_is_not_a_second_shop(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        vision.crop(frame, (74, 523, 126, 573))[:] = (20, 120, 200)
        vision.crop(frame, (200, 512, 238, 555))[:] = (54, 90, 189)
        with patch("rogue_bot.adapters.vision.screens.read", side_effect=["PathA", "Path B"]):
            view = vision.shop_path(frame)
        self.assertEqual(view["alternative"], "house")
        self.assertEqual(plan(view, Series(1, phase="playing"), set(), frame)[0], "left")

    def test_atlantis_shop_opposite_removed_camp(self):
        for shop, empty, side in [(100, 219, "left"), (219, 100, "right")]:
            frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
            vision.crop(frame, (shop - 26, 523, shop + 26, 573))[:] = (20, 120, 200)
            self.assertIsNone(vision.shop_path(frame))
            vision.crop(frame, (empty - 26, 535, empty + 26, 585))[:] = (194, 203, 139)
            with patch(
                "rogue_bot.adapters.vision.screens.read", side_effect=["Path A", "Path B"]
            ):
                view = vision.shop_path(frame)
            self.assertEqual(view["alternative"], "empty")
            self.assertEqual(plan(view, Series(1, phase="playing"), set(), frame)[0], side)
            with patch("rogue_bot.adapters.vision.screens.read", return_value=""):
                self.assertIsNone(vision.shop_path(frame))

    def test_black_market_requires_both_awning_and_flask(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        patch_area = vision.crop(frame, (193, 523, 245, 573))
        patch_area[:80] = (85, 85, 81)
        self.assertIsNone(vision.path_icon(frame, 219))
        patch_area[110:145, 80:115] = (180, 160, 45)
        self.assertEqual(vision.path_icon(frame, 219), "shop")

    def test_higher_roll_counter_requires_a_die_and_a_full_counter(self):
        frame = np.full((2772, 1272, 3), 75, np.uint8)
        die = vision.crop(frame, (127, 574, 184, 617))
        die[:] = (40, 50, 230)
        die[:35] = (210, 230, 250)
        counter = "0/30"

        def read(_, box, *args, **kwargs):
            return counter if box == (0, 360, 46, 385) else ""

        with patch.object(vision, "read", side_effect=read):
            self.assertEqual(vision.local(frame), {"screen": "roll"})
            counter = "30"
            self.assertIsNone(vision.local(frame))
            counter = "0/30"
            die[:] = 0
            self.assertIsNone(vision.local(frame))

    def test_automatic_play_does_not_resample_or_read_unrelated_dialogs(self):
        from collections import Counter

        frame = np.zeros((2772, 1272, 3), np.uint8)
        badge = vision.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        with (
            patch.object(vision, "read", return_value="x4") as read,
            patch.object(vision, "resample", wraps=vision.resample) as scale,
        ):
            self.assertEqual(vision.local(frame), {"screen": "wait"})
            boxes = Counter(call.args[1] for call in read.call_args_list)
            self.assertEqual(boxes, {(42, 648, 66, 667): 1})
            scale.assert_not_called()

    def test_red_skill_during_auto_combat_does_not_hide_roll(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        badge = vision.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        die = vision.crop(frame, (127, 574, 184, 617))
        die[:50] = (40, 50, 230)
        self.assertTrue(vision.automatic_play(frame))
        die[:] = (40, 50, 230)
        die[:35] = (210, 230, 250)
        self.assertFalse(vision.automatic_play(frame))

    def test_higher_chest_requires_matching_prompt_on_both_frames(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (52, 73, 266, 108): "You found a Chest!",
            (60, 557, 255, 590): "Tap anywhere to open!",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertEqual(
                view, {"screen": "dismiss", "reason": "open chest", "shifted": True}
            )
            self.assertFalse(stale(frame, view, (157, 406), Series(1), None))
            del labels[60, 557, 255, 590]
            self.assertTrue(stale(frame, view, (157, 406), Series(1), None))

    def test_chest_requires_same_prompt_before_tapping(self):
        run = make_session(self)
        run.phone = Mock()
        view = {"screen": "dismiss", "reason": "open chest"}
        with patch(
            "rogue_bot.adapters.vision.screens.read",
            side_effect=[
                "You found a Chest!",
                "Tap anywhere to open!",
                "You found a Chest!",
                "",
                "Shop",
            ],
        ):
            self.assertFalse(run.stale(view, (157, 406)))
            self.assertTrue(run.stale(view, (157, 406)))
            self.assertTrue(run.stale(view, (157, 406)))

    def test_treasure_cards_wait_for_counter_and_stop_at_three(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        frame[424, 280] = (0, 168, 217)
        frame[1300:2200] = (120, 55, 13)
        with patch("rogue_bot.adapters.vision.screens.read", return_value="Dig for Treasure"):
            for i in range(3):
                view = vision.treasure_cards(frame)
                self.assertEqual((view["x"], view["y"]), (45 + i * 76, 363))
                x = view["x"]
                frame[333 * 4 : 393 * 4, (x - 30) * 4 : (x + 30) * 4] = 170
                self.assertEqual(vision.treasure_cards(frame)["screen"], "wait")
                cx = 51 + i * 40
                frame[188 * 4 : 210 * 4, (cx - 11) * 4 : (cx + 11) * 4] = 130
            self.assertEqual(vision.treasure_cards(frame)["screen"], "wait")

    def test_short_offer_only_when_unused_slots_are_dark(self):
        for header in ("LEVEL UP!", "POWER UP!"):
            for count in (1, 2):
                frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
                cards = ["Fuma Shuriken", "Energetic"][:count]
                names = cards + [None] * (3 - count)
                for y in (303, 386)[:count]:
                    frame[y * 4 : (y + 26) * 4] = 180
                with patch("rogue_bot.adapters.vision.screens.skill_names", return_value=names):
                    self.assertEqual(vision.skill_offer(frame, header)["cards"], cards)
                    for light in (110, 180, 255):
                        frame[469 * 4 : 495 * 4] = light
                        self.assertNotIn("cards", vision.skill_offer(frame, header))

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
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=labels):
                self.assertEqual(vision.power_next(None), expected)

    def test_confirmed_card_outcomes(self):
        cases = [
            (
                "a moment to rest",
                "Rest",
                "Eat",
                "Restore 100% HP",
                "Improve 2 Existing Skills",
                "right",
            ),
            (
                "generous fairy's new blessing",
                "Special Blessing",
                "Regular Blessing",
                "Replace oe Cleave witha Random Skill of the same Rarity",
                "Upgradea Skill",
                "right",
            ),
            (
                "the boiling springs",
                "Enter Hot Spring",
                "Leave",
                "Gain +5% Max HP Take -8% HP Damage",
                "Walk Away",
                "right",
            ),
            (
                "another deal with the devil",
                "Sign",
                "Leave",
                "Learn 1 Legendary Skill Forget 2 Common Skills",
                "Walk Away",
                "right",
            ),
            (
                "potion maker's new brew",
                "Green Potion",
                "Blue Potion",
                "Upgrade a Random Skill",
                "Learna Common Skill",
                "left",
            ),
            (
                "the mysterious herb",
                "Make Tea",
                "Eat It",
                "Upgrade a Random Skill",
                "Replace a random skill with another skill of a higher rarity",
                "left",
            ),
            (
                "a disorienting vista",
                "Resist",
                "Gaze",
                "-30% Max HP",
                "Forget a Random Skill",
                "right",
            ),
            (
                "generous fairy's new blessing",
                "Special Blessing",
                "Regular Blessing",
                "Replace Dodge Rate Up with a Random Skill of the same Rarity",
                "Upgradea Skill",
                "right",
            ),
            (
                "the fairy prince",
                "Refuse",
                "Embarass Yourself",
                "Get sent to jail",
                "Forgeta Random Skill",
                "left",
            ),
            (
                "the slime culinarian",
                "Indulge",
                "Refuse",
                "Pay 75 Shop Tokens Receive a Random Reward",
                "Walk Away",
                "right",
            ),
            (
                "another abandoned cart",
                "Grab Some Coins",
                "Grab Many Coins",
                "Gain +50 Shop Tokens",
                "Gain +150 Shop Tokens Lose -25% ATK",
                "left",
            ),
            (
                "haunting spirits",
                "Embrace Darkness",
                "Ignore",
                "Lose -40% Max HP Gain +5%",
                "Walk Away",
                "right",
            ),
            (
                "a deal you can refuse",
                "Accept",
                "Refuse",
                "Lose ALL Shop Tokens Buff tiles",
                "Walk Away",
                "right",
            ),
            (
                "a deal you cannot refuse",
                "Refuse",
                "Accept",
                "Lose ALL your Shop Tokens",
                "All Buff tiles become Debuff tiles (12 tiles affected)",
                "left",
            ),
        ]
        for title, left, right, a, b, side in cases:
            with (
                self.subTest(title=title),
                patch(
                    "rogue_bot.adapters.vision.screens.read",
                    side_effect=[left, right, a, b, left, right, b, a],
                ),
            ):
                self.assertEqual(vision.card_event(None, title)["side"], side)
                self.assertIsNone(vision.card_event(None, title))

    def test_recheck_forced_trade_before_losing_tokens(self):
        view = {"screen": "event", "side": "left", "reason": "a deal you cannot refuse"}
        run = make_session(self)
        run.phone = Mock()
        with patch("rogue_bot.adapters.vision.verification.local", side_effect=[view, None]):
            self.assertFalse(run.stale(view, (103, 553)))
            self.assertTrue(run.stale(view, (103, 553)))

    def test_dice_uses_only_player_total(self):
        for score, expected in [("4 / 21", 4), ("18/21", 18), ("h/21", None)]:
            with patch(
                "rogue_bot.adapters.vision.screens.read", side_effect=["STAND", score]
            ) as read:
                view = vision.dice_battle(None)
                read.assert_called_with(None, (137, 540, 208, 573))
                self.assertEqual(view and view["points"], expected)

    def test_kidnapped_receipt_requires_both_confirmation_and_continue(self):
        frame = np.full((2772, 1272, 3), 130, dtype=np.uint8)
        labels = {(4, 360, 315, 395): "Kidnapped!"}
        message = (49, 470, 270, 500)
        footer = (77, 650, 245, 684)

        def read(frame, rect, *args, **kwargs):
            return labels.get(rect, "")

        with patch("rogue_bot.adapters.vision.screens.read", side_effect=read):
            labels[footer] = "Tap to Continue"
            self.assertEqual(vision.local(frame)["screen"], "unknown")
            labels[message] = "You lost 100 Shop Tokens"
            self.assertEqual(vision.local(frame)["screen"], "dismiss")
            del labels[footer]
            self.assertEqual(vision.local(frame)["screen"], "unknown")

    def test_higher_token_cost_requires_silver_icon_and_rechecked_balance(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        icon = vision.crop(frame, (4, 42, 26, 49))
        icon[:] = (242, 203, 152)
        labels = {
            (4, 360, 315, 395): "Kidnapped!",
            (40, 470, 161, 500): "Escape",
            (166, 470, 284, 500): "Pay Them",
            (50, 601, 153, 666): "-25% Max HP",
            (163, 601, 287, 679): "Lose 100 Shop Tokens",
            (25, 35, 72, 58): "375",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertEqual(view["reason"], "Pay Them")
            self.assertFalse(stale(frame, view, (215, 553), Series(1), None))
            labels[25, 35, 72, 58] = "99"
            self.assertTrue(stale(frame, view, (215, 553), Series(1), None))
            labels[25, 35, 72, 58] = "375"
            icon[:] = 75
            self.assertTrue(stale(frame, view, (215, 553), Series(1), None))

    def test_kidnapped_only_pays_confirmed_affordable_token_cost(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        labels = ["Escape", "Pay Them", "-25% Max\nHP", "Lose 100\nShop\nTokens", "100"]
        with patch("rogue_bot.adapters.vision.screens.read", side_effect=labels):
            view = vision.choice_event(frame, "kidnapped!")
        self.assertEqual(
            plan(view, Series(1, phase="playing"), set(), None), ("right", (215, 553))
        )
        for index, value in [
            (0, "Leave"),
            (1, "Buy"),
            (2, "Free"),
            (3, "Lose 100 Gems"),
            (3, "Lose 200 Shop Tokens"),
            (4, "99"),
            (4, "?"),
        ]:
            altered = labels.copy()
            altered[index] = value
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=altered):
                self.assertIsNone(vision.choice_event(frame, "kidnapped!"))
        run = make_session(self)
        run.phone = Mock()
        with patch("rogue_bot.adapters.vision.verification.local", side_effect=[view, None]):
            self.assertFalse(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))

    def test_unreadable_row_anywhere_defers_selection(self):
        for missing in range(3):
            names = ["Dispel", "Warrior", "Cleave"]
            names[missing] = None
            frame = np.full((2772, 1272, 3), 202, dtype=np.uint8)
            with (
                patch("rogue_bot.adapters.vision.screens.skill_names", return_value=names),
                patch("rogue_bot.adapters.vision.screens.read", return_value="LEVEL UP!"),
            ):
                self.assertEqual(vision.skill_offer(frame, "LEVEL UP!"), {"screen": "settling"})

    def test_check_both_labels_and_costs_before_event_tap(self):
        for title, labels, side in [
            (
                "goblin encampment",
                ["Sneak In", "Raid Camp", "Lose -15% Max HP", "Legendary Skill"],
                "right",
            ),
            (
                "the magical shop taxi",
                ["No Thanks", "Travel to Shop", "Heal +15%", "Pay 50 Shop"],
                "left",
            ),
        ]:
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=labels):
                self.assertEqual(vision.choice_event(None, title)["side"], side)
            with patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=labels[:-1] + ["Unexpected cost"],
            ):
                self.assertIsNone(vision.choice_event(None, title))

    def fallback_run(self):
        run = make_session(self)
        run.series = Series(1, phase="playing")
        run.recognition.allow_codex = True
        run.recognition.codex_settings = None
        run.path = run.folder / "test.png"
        run.snap = np.zeros((100, 100, 3), dtype=np.uint8)
        return run

    def test_limit_repeated_model_calls_even_if_dice_verification_fails(self):
        run = self.fallback_run()
        run.clock = Mock(side_effect=range(20))
        dice = {"screen": "dice", "points": 4}
        with (
            patch("rogue_bot.application.recognition.local", return_value=None),
            patch("rogue_bot.application.recognition.inspect_game", return_value=dice) as model,
        ):
            self.assertEqual(run.recognize(None)["screen"], "wait")
            self.assertEqual(run.recognize(None), dice)
            run.path = run.folder / "second.png"
            run.snap = run.snap.copy()
            run.snap[:2] = 255
            self.assertEqual(run.recognize(None), dice)
            self.assertEqual(run.recognize(None)["screen"], "unknown")
            self.assertEqual(model.call_count, 2)
            run.path = run.folder / "third.png"
            run.snap = np.full_like(run.snap, 255)
            self.assertEqual(run.recognize(None), dice)
            self.assertEqual(model.call_count, 3)

    def test_one_retry_before_fallback_and_reset_after_local_recognition(self):
        run = self.fallback_run()
        run.clock = Mock(side_effect=range(20))
        revive = {"screen": "revive", "free_left": 1}
        with (
            patch(
                "rogue_bot.application.recognition.local",
                side_effect=[None, revive, None, None],
            ),
            patch(
                "rogue_bot.application.recognition.inspect_game",
                return_value={"screen": "unknown"},
            ) as model,
        ):
            self.assertEqual(run.recognize(None)["screen"], "wait")
            self.assertEqual(run.recognize(None), revive)
            self.assertEqual(run.recognize(None)["screen"], "wait")
            model.assert_not_called()
            self.assertEqual(run.recognize(None)["screen"], "unknown")
            model.assert_called_once()

    def test_second_flash_recovers_only_a_known_power_up(self):
        names = ["Shields Up!", None, "Cleave"]
        with patch("rogue_bot.adapters.vision.screens.read", return_value="Warrior Lv. 2+ |"):
            self.assertIsNone(vision.recover_power_up(names, set(), None))
            self.assertEqual(
                vision.recover_power_up(names, {"Warrior"}, None)["skills"],
                ["Shields Up!", "Warrior", "Cleave"],
            )

    def test_victory_title_without_continue_does_not_finish_run(self):
        with patch("rogue_bot.adapters.vision.screens.read", side_effect=["", "-VICTORY!."]):
            self.assertEqual(vision.battle_result(None)["screen"], "retry")

    def test_higher_vendor_checks_both_sign_buttons_and_curses(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        frame[62 * 4, 38 * 4] = (65, 20, 145)
        labels = {
            (50, 47, 272, 77): "Cursed Vendor",
            (30, 623, 130, 652): "Sign",
            (183, 623, 282, 652): "Sign",
            (12, 523, 148, 603): "EXP gain is halved.",
            (169, 523, 305, 603): "Lose HP.",
        }
        with patch.object(
            vision, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")
        ):
            view = vision.local(frame)
            self.assertIsNotNone(view)
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("left", (80, 639)))
            self.assertFalse(stale(frame, view, (80, 639), run, None))
            labels[169, 523, 305, 603] = "Enemies act first."
            self.assertTrue(stale(frame, view, (80, 639), run, None))
            del labels[183, 623, 282, 652]
            self.assertIsNone(vision.local(frame))

    def test_vendor_checks_both_contracts_again_before_tapping(self):
        run = make_session(self)
        run.phone = Mock()
        view = {
            "screen": "vendor",
            "curses": ["Revives are disabled.", "Shop prices are doubled."],
        }
        with patch(
            "rogue_bot.adapters.vision.verification.cursed_vendor",
            side_effect=[view, dict(view, curses=view["curses"][::-1])],
        ):
            self.assertFalse(run.stale(view, (237, 657)))
            self.assertTrue(run.stale(view, (237, 657)))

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

    def test_moving_board_retries_clipped_counter_but_excludes_forks_and_roll(self):
        frame = np.full((2772, 1272, 3), [255, 239, 240], dtype=np.uint8)

        def read(_, box, threshold=180):
            if box == (0, 378, 46, 403) and threshold < 220:
                return ""
            return labels.get(box, "")

        labels = {(0, 378, 46, 403): "26/30"}
        with (
            patch.object(vision, "read", side_effect=read),
            patch.object(vision, "dice_state", return_value=None) as die,
        ):
            self.assertTrue(vision.moving_on_board(frame))
            die.return_value = "roll"
            self.assertFalse(vision.moving_on_board(frame))
            die.return_value = None
            labels[57, 606, 142, 631] = "Path A"
            self.assertFalse(vision.moving_on_board(frame))
            labels.clear()
            self.assertFalse(vision.moving_on_board(frame))

    def test_two_digit_board_number_does_not_hide_the_die(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        frame[146 * 4 : 191 * 4, 137 * 4 : 181 * 4] = [255, 238, 239]
        frame[156 * 4 : 181 * 4, 166 * 4 : 176 * 4] = 0
        with patch.object(vision, "read", side_effect=["17/30", "", ""]):
            self.assertTrue(vision.moving_on_board(frame))
            frame[146 * 4 : 191 * 4, 166 * 4 : 181 * 4] = 0
            self.assertFalse(vision.moving_on_board(frame))

    def test_board_counter_readable_only_at_recording_scale(self):
        frame = np.full((2772, 1272, 3), [255, 238, 239], dtype=np.uint8)
        replay = vision.resample(frame)
        labels = {}

        def read(image, box, threshold=180):
            if box == (0, 378, 46, 403) and threshold == 230 and image is replay:
                return "19/30"
            return labels.get(box, "")

        with (
            patch.object(vision, "read", side_effect=read),
            patch.object(vision, "resample", return_value=replay),
            patch.object(vision, "dice_state", return_value=None) as die,
        ):
            self.assertTrue(vision.moving_on_board(frame))
            die.return_value = "roll"
            self.assertFalse(vision.moving_on_board(frame))
            die.return_value = None
            labels[176, 606, 262, 631] = "Path B"
            self.assertFalse(vision.moving_on_board(frame))

    def test_long_board_movement_uses_elapsed_time_before_fallback(self):
        run = make_session(self)
        run.clock = Mock(side_effect=[0, 0.05, 2.86, 3.99, 4, 5])
        moving = {"screen": "retry", "reason": "moving"}
        for _ in range(4):
            self.assertEqual(run.recheck(moving)["screen"], "wait")
        self.assertIsNone(run.recheck(moving))
        self.assertEqual(run.recheck({"screen": "roll"}), {"screen": "roll"})
        self.assertEqual(run.recheck(moving)["screen"], "wait")

    def test_free_common_skill_over_a_max_hp_trade(self):
        for title, free, paid, cost in [
            ("the dark fissure", "Peek", "Put Arm Inside", "Lose -50% Max HP"),
            ("two fight, the third benefits", "Observe", "Steal", "Lose -25% Max HP"),
        ]:
            with patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=[free, paid, "Learna\nCommon\nSkill", cost],
            ):
                self.assertEqual(vision.choice_event(None, title)["side"], "left")
            with patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=[free, paid, "Lose HP", cost],
            ):
                self.assertIsNone(vision.choice_event(None, title))
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=[paid, free]):
                self.assertIsNone(vision.choice_event(None, title))
