import unittest
from unittest.mock import patch

from rogue_bot.adapters.vision import daily
from rogue_bot.application.commands import command_for
from rogue_bot.application.planning import policy_for
from rogue_bot.domain.daily import DailyActivity


class ModesTest(unittest.TestCase):
    def setUp(self):
        self.activity = DailyActivity()
        self.policy = policy_for(self.activity)
        self.step("open_modes", screen="home", task="modes", modes=True)

    def step(self, action, **view):
        decision = self.policy.plan(view)
        self.assertEqual(decision.action, action)
        if action:
            command_for(decision, self.activity)
            self.policy.confirm(view, action)
        return decision.point

    def test_sweep_only_with_ticket_and_wait_for_each_receipt(self):
        self.step("open_mine", screen="modes", bottom=False)
        self.step(None, screen="sweep", mode="pet", tickets=3)
        mine = dict(screen="sweep", mode="mine", tickets=1)
        self.assertEqual(self.step("sweep", **mine), (98, 518))
        self.step(None, **mine)
        self.step("collect_daily", screen="daily_reward")
        self.step(None, **mine)
        ad = dict(screen="ticket_offer", mode="mine", tickets=0, ads=1)
        self.step(None, **ad, video=False)
        self.step("ticket_ad", **ad, video=True)
        self.step("close_notice", screen="notice", footer_y=631)
        self.step(None, **ad, video=True)
        self.step("collect_daily", screen="daily_reward")
        self.step("sweep", **mine)
        self.step("collect_daily", screen="daily_reward")
        self.step(None, **ad, video=True)
        self.step("leave_sweep", **dict(mine, tickets=0))
        self.step("scroll_modes", screen="modes", bottom=False)
        self.step(None, screen="modes", bottom=False)
        self.step("open_pet", screen="modes", bottom=True)
        self.step("leave_sweep", screen="sweep", mode="pet", tickets=0)
        self.step("open_dive", screen="modes", bottom=True)
        self.step("leave_dive", screen="dive", tickets=0)
        self.step("close_modes", screen="modes", bottom=True)
        self.assertIn("modes", self.activity.finished)

    def test_dive_rechecks_ticket_price_skills_and_remaining_runs(self):
        for mode in ("mine", "pet"):
            self.step("open_" + mode, screen="modes", bottom=True)
            self.step("leave_sweep", screen="sweep", mode=mode, tickets=0)
        self.step("open_dive", screen="modes", bottom=True)
        lobby = dict(screen="dive", tickets=2, cost=1)
        for cost in (None, 2):
            changed = dict(lobby, cost=cost)
            self.step(None, **changed)
            with patch.object(daily, "detect", return_value=changed):
                self.assertTrue(daily.stale(None, lobby, self.activity))
        self.step("dive_start", **lobby)
        self.step(None, **lobby)
        self.step("dive_continue", screen="dive_modifiers")
        cards = dict(
            screen="dive_skills", skills=["Skilled Fighter", "Ice Mastery", "Darkside"]
        )
        self.assertEqual(self.step("Ice Mastery", **cards), (156, 399))
        self.step(None, **cards)
        self.step("roll", screen="dive_board", depth=1)
        self.step(None, screen="dive_board", depth=4)
        self.step("dive_finish", screen="dive_result")
        self.step(None, **lobby)
        self.step("dive_start", **dict(lobby, tickets=1))

    def test_fast_capture_waits_for_each_new_set_of_cards(self):
        from rogue_bot.application.actions import ActionVerifier
        from rogue_bot.application.context import GameContext

        verifier = ActionVerifier(GameContext(activity=self.activity))

        def waiting(t, skills):
            return verifier.animation_wait(
                None,
                dict(screen="dive_skills", skills=skills),
                capture="grpc",
                previous=None,
                clock=lambda: t,
                last_action=0,
            )

        self.assertIsNotNone(waiting(1, ["a", "b", "c"]))
        self.assertIsNone(waiting(2, ["a", "b", "c"]))
        self.assertIsNotNone(waiting(2.2, ["a", "b", "d"]))

    def test_ticket_symbol_required_even_if_price_is_one(self):
        import numpy as np

        from rogue_bot.adapters.vision import daily_modes

        f = np.zeros((2772, 1272, 3), np.uint8)
        f[662 * 4, 32 * 4] = [215, 241, 255]
        f[57 * 4, 129 * 4] = [24, 22, 110]
        f[661 * 4, [111 * 4, 208 * 4]] = [0, 193, 249]
        f[673 * 4, 153 * 4] = [31, 43, 141]
        f[671 * 4, 152 * 4] = [24, 22, 110]
        labels = {49: "1/2", 155: "Rewards", 91: "Dungeon Dive", 645: "Challenge", 661: "1"}
        with patch.object(daily_modes, "read", lambda frame, box, *args: labels[box[1]]):
            self.assertEqual(daily_modes.lobby(f), dict(screen="dive", cost=1, tickets=1))
            f[671 * 4, 152 * 4] = [255, 160, 20]
            self.assertIsNone(daily_modes.lobby(f)["cost"])

    def test_blank_frame_cannot_confirm_dungeon_recovery(self):
        import numpy as np

        from rogue_bot.adapters.vision import daily_modes

        f = np.zeros((2772, 1272, 3), np.uint8)
        with patch.object(daily_modes, "read", return_value=""):
            self.assertIsNone(daily_modes.dungeon(f))
        with patch.object(daily_modes, "read", return_value="Modifiers"):
            self.assertEqual(daily_modes.dungeon(f), dict(screen="wait", reason="dive_auto"))
