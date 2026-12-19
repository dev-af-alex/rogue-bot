import unittest
from unittest.mock import Mock, patch

from bot import Run, Series, plan
from modes import MODES, challenge_move, elite_dialog


class EliteFlowTest(unittest.TestCase):
    def setUp(self):
        self.series = Series(2, mode="elite", level=82)

    def act(self, view):
        action, point = plan(view, self.series, set(), None)
        if action:
            self.series.apply(action)
        return action, point

    def test_selects_elite_then_repeats_through_challenge(self):
        lobby = {"screen": "home", "mode": "elite"}
        listing = {"screen": "challenge", "level": 82, "ready_y": 421, "energy": 15}
        self.assertEqual(self.act({"screen": "home", "mode": "adventure"})[0], "toggle")
        for _ in range(2):
            self.assertEqual(self.act(lobby)[0], "challenge")
            self.assertEqual(self.act(listing), ("ready", (159, 421)))
            for energy in (5, 10):
                self.assertEqual(
                    self.act({"screen": "elite", "cost": energy})[0], "increase"
                )
            self.assertEqual(
                self.act({"screen": "elite", "cost": 15}), ("home", (159, 424))
            )
            self.assertEqual(self.series.phase, "playing")
            self.series.apply("victory")
        self.assertEqual(self.act(listing)[0], "back")
        self.assertEqual(self.act(lobby)[0], "done")

    def test_dialog_must_follow_verified_row(self):
        self.assertEqual(self.act({"screen": "elite", "cost": 15})[0], "cancel")
        self.assertIsNone(
            self.act(
                {"screen": "challenge", "level": 83, "energy": 100, "ready_y": 421}
            )[0]
        )
        self.assertIsNone(self.act({"screen": "home"})[0])
        self.assertIsNone(
            self.act(
                {"screen": "challenge", "level": 82, "energy": 14, "ready_y": 421}
            )[0]
        )
        self.assertFalse(self.series.selected)

    def test_adventure_can_switch_back(self):
        action, point = plan(
            {"screen": "home", "mode": "elite"}, Series(1), set(), None
        )
        self.assertEqual(action, "toggle")
        self.assertNotEqual(point, (141, 573))
        self.assertEqual(MODES["elite"].energy, 15)

    def test_no_start_for_inconsistent_multiplier(self):
        for price, label, plus, expected in [
            ("X5", "1x Reward", "yellow", 5),
            ("X10", "2x Reward", "yellow", 10),
            ("X15", "3x Reward", "grey", 15),
            ("X15", "2x Reward", "grey", None),
            ("X15", "3x Reward", "yellow", None),
            ("X5", "1x Reward", "grey", None),
            ("X15", "3x Reward", "unknown", None),
        ]:
            with patch("modes.read", side_effect=["START", price, label]), patch(
                "modes.button_color", side_effect=["yellow", plus]
            ):
                self.assertEqual(elite_dialog(None).get("cost"), expected)

    def test_scroll_towards_target(self):
        self.assertEqual(challenge_move([81, 82], 79), "earlier")
        self.assertEqual(challenge_move([79, 80], 82), "later")
        self.assertIsNone(challenge_move([81, 83], 82))
        self.assertIsNone(challenge_move([], 82))

    def test_changed_price_aborts_tap(self):
        run = Run.__new__(Run)
        run.series = self.series
        run.phone = Mock()
        with patch("bot.entry_screen", return_value={"screen": "elite", "cost": 10}):
            self.assertTrue(
                run.stale(None, {"screen": "elite", "cost": 15}, (159, 424))
            )

    def test_remembered_maximum_and_no_double_start(self):
        self.act({"screen": "challenge", "level": 82, "energy": 15, "ready_y": 421})
        maximum = {"screen": "elite", "cost": 15}
        self.assertEqual(self.act(maximum), ("home", (159, 424)))
        self.assertEqual(self.act(maximum), (None, None))

    def test_unverified_home_never_starts(self):
        self.assertEqual(plan({"screen": "home"}, Series(1), set(), None), (None, None))
