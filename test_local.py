import unittest
from unittest.mock import Mock, patch

import numpy as np

from bot import Run, Series, plan
import strategy
import vision


class VendorTest(unittest.TestCase):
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
        self.assertEqual(
            strategy.vendor_side(revives, "Shop prices are doubled."), "right"
        )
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


class LocalRecognitionTest(unittest.TestCase):
    def test_unreadable_row_anywhere_defers_selection(self):
        for missing in range(3):
            names = ["Dispel", "Warrior", "Cleave"]
            names[missing] = None
            frame = np.full((2772, 1272, 3), 202, dtype=np.uint8)
            with patch("vision.skill_names", return_value=names), patch(
                "vision.read", return_value="LEVEL UP!"
            ):
                self.assertEqual(
                    vision.skill_offer(frame, "LEVEL UP!"), {"screen": "settling"}
                )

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
            with patch("vision.read", side_effect=labels):
                self.assertEqual(vision.choice_event(None, title)["side"], side)
            with patch("vision.read", side_effect=labels[:-1] + ["Unexpected cost"]):
                self.assertIsNone(vision.choice_event(None, title))

    def test_one_retry_before_fallback_and_reset_after_local_recognition(self):
        run = Run.__new__(Run)
        run.series = Series(1, phase="playing")
        run.owned = set()
        run.allow_codex = True
        run.partial_cards = None
        run.retry_reason = None
        run.path = Mock()
        run.db = Mock()
        revive = {"screen": "revive", "free_left": 1}
        with patch("bot.local", side_effect=[None, revive, None, None]), patch(
            "bot.inspect_game", return_value={"screen": "unknown"}
        ) as model:
            self.assertEqual(run.recognize(None)["screen"], "wait")
            self.assertEqual(run.recognize(None), revive)
            self.assertEqual(run.recognize(None)["screen"], "wait")
            model.assert_not_called()
            self.assertEqual(run.recognize(None)["screen"], "unknown")
            model.assert_called_once()

    def test_second_flash_recovers_only_a_known_power_up(self):
        names = ["Shields Up!", None, "Cleave"]
        with patch("vision.read", return_value="Warrior Lv. 2+ |"):
            self.assertIsNone(vision.recover_power_up(names, set(), None))
            self.assertEqual(
                vision.recover_power_up(names, {"Warrior"}, None)["skills"],
                ["Shields Up!", "Warrior", "Cleave"],
            )

    def test_victory_title_without_continue_does_not_finish_run(self):
        with patch("vision.read", side_effect=["", "-VICTORY!."]):
            self.assertEqual(vision.battle_result(None)["screen"], "retry")

    def test_vendor_checks_both_contracts_again_before_tapping(self):
        run = Run.__new__(Run)
        run.phone = Mock()
        view = {
            "screen": "vendor",
            "curses": ["Revives are disabled.", "Shop prices are doubled."],
        }
        with patch(
            "bot.cursed_vendor",
            side_effect=[view, dict(view, curses=view["curses"][::-1])],
        ):
            self.assertFalse(run.stale(None, view, (237, 657)))
            self.assertTrue(run.stale(None, view, (237, 657)))

    def test_long_board_movement_waits_three_frames_then_falls_back(self):
        run = Run.__new__(Run)
        run.retry_reason = None
        run.partial_cards = None
        moving = {"screen": "retry", "reason": "moving"}
        for _ in range(3):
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
                "vision.read", side_effect=[free, paid, "Learna\nCommon\nSkill", cost]
            ):
                self.assertEqual(vision.choice_event(None, title)["side"], "left")
            with patch("vision.read", side_effect=[free, paid, "Lose HP", cost]):
                self.assertIsNone(vision.choice_event(None, title))
            with patch("vision.read", side_effect=[paid, free]):
                self.assertIsNone(vision.choice_event(None, title))
