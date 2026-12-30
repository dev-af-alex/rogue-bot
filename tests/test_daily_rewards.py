import unittest
from unittest.mock import patch

from rogue_bot.adapters.vision import daily
from rogue_bot.application.commands import command_for
from rogue_bot.application.planning import policy_for
from rogue_bot.domain.daily import DailyActivity


class RewardTest(unittest.TestCase):
    def setUp(self):
        self.activity = DailyActivity()
        self.policy = policy_for(self.activity)

    def check(self, view, expected):
        decision = self.policy.plan(view)
        self.assertEqual(decision.action, expected)
        if expected:
            command_for(decision, self.activity)
            self.policy.confirm(view, expected)
        return decision.point

    def test_notice_does_not_consume_a_task_or_receipt(self):
        for phase in ("initial", "patrol", "store", "energy", "vip", "quests", "modes"):
            self.activity.phase = phase
            self.assertEqual(
                self.check(dict(screen="notice", footer_y=637), "close_notice"), (159, 637)
            )
            self.check(dict(screen="notice", footer_y=410), None)
            self.assertEqual(self.activity.phase, phase)
            self.assertFalse(self.activity.finished)

    def test_energy_requires_a_decrement_and_never_uses_gems(self):
        self.activity.phase = "energy"
        view = dict(screen="energy", pack=True, ads=2, video=True)
        self.check(view, "daily_pack")
        self.check(view, None)
        self.check(dict(screen="daily_reward"), "collect_daily")
        offer = dict(view, pack=False)
        self.check(offer, "energy_ad")
        self.check(dict(screen="notice", footer_y=630), "close_notice")
        self.check(offer, None)
        self.check(dict(offer, ads=1, video=False), None)
        self.check(dict(offer, ads=1), "energy_ad")
        self.check(dict(offer, ads=0, video=False), "close_energy")

    def test_shop_only_repeats_an_ad_after_reward(self):
        self.activity.phase = "store"
        view = dict(screen="chests", silver="free", obsidian="ad")
        self.check(view, "silver_free")
        self.check(view, None)
        self.check(dict(screen="chest_reward"), "collect_chest")
        ad = dict(view, silver="ad")
        self.check(ad, "silver_ad")
        self.check(ad, None)
        self.check(dict(screen="chest_reward"), "collect_chest")
        self.check(ad, "silver_ad")
        self.check(dict(screen="chest_reward"), "collect_chest")
        self.check(dict(ad, silver=None), "obsidian_ad")
        self.check(dict(screen="chest_reward"), "collect_chest")
        self.check(dict(ad, silver=None, obsidian=None), "top_up")
        self.check(dict(screen="gems", offer="ad"), "gems_ad")
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.check(dict(screen="gems", offer=None), "scroll_coins")
        self.check(dict(screen="coins", offer="free"), "coins_free")
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.assertEqual(self.check(dict(screen="coins", offer="ad"), "coins_ad"), (66, 523))
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.check(dict(screen="coins", offer=None), "close_store")

    def test_vip_only_claim_all_once(self):
        self.activity.phase = "vip"
        self.check(dict(screen="vip", available=True), "vip_all")
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.check(dict(screen="vip", available=True), None)
        self.check(dict(screen="vip", available=False), "close_vip")
        self.assertIn("vip", self.activity.finished)

    def test_changed_ad_or_popup_cancels(self):
        self.activity.phase = "store"
        view = dict(screen="gems", offer="ad")
        for changed in (dict(view, offer=None), dict(screen="notice", footer_y=623)):
            with patch.object(daily, "detect", return_value=changed):
                self.assertTrue(daily.stale(None, view, self.activity))

    def test_daily_quests_only_claim_and_continue_confirmed_rewards(self):
        self.check(dict(screen="home", task="quests", quests=True), "open_quests")
        quest = dict(screen="quests", title="Login 1 days")
        self.check(quest, "claim_quest")
        self.check(quest, None)
        self.check(dict(quest, title="Open 5 Chests"), "claim_quest")
        self.check(dict(screen="quest_cards"), None)
        self.check(dict(screen="quests", milestone=20), "quest_chest")
        self.check(dict(screen="quests", milestone=20), None)
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.check(dict(screen="quest_pack"), "quest_continue")
        self.check(dict(screen="quest_cards"), "quest_cards")
        self.check(dict(screen="quests", milestone=None), "close_quests")

    def test_sweep_reward_retries_outlined_header(self):
        from rogue_bot.adapters.vision import daily_rewards

        def read(frame, box, threshold=180):
            if box[1] == 222:
                return "Rewards" if not threshold else "Kewards"
            return "Tap anywhere to claim"

        with patch.object(daily_rewards, "read", read):
            self.assertTrue(daily_rewards.reward_prompt(None))

    def test_promotion_preempts_a_recognizable_panel(self):
        self.activity.phase = "store"
        notice = dict(screen="notice", footer_y=650)
        with (
            patch.object(daily, "event_notice", return_value=notice),
            patch.object(daily.rewards, "store", return_value=dict(screen="coins", offer="ad")),
        ):
            self.assertEqual(daily.detect(None, self.activity), notice)

    def test_free_gems_once_before_video(self):
        self.activity.phase = "store"
        self.check(dict(screen="chests"), "top_up")
        self.check(dict(screen="gems", offer="free"), "gems_free")
        self.check(dict(screen="daily_reward"), "collect_daily")
        self.check(dict(screen="gems", offer="free"), None)
        self.check(dict(screen="gems", offer="ad"), "gems_ad")

    def test_rewarded_video_waits_for_confirmed_close_and_preserves_receipt(self):
        from unittest.mock import Mock

        import cv2
        import numpy as np

        from rogue_bot.application.context import GameContext
        from rogue_bot.application.daily import DailyRoutine

        frame = np.zeros((2772, 1272, 3), np.uint8)
        x, y = 293 * 4, 55 * 4
        for sign in (-1, 1):
            cv2.line(
                frame, (x - 24, y - 24 * sign), (x + 24, y + 24 * sign), (255, 255, 255), 9
            )
        self.activity.phase = "energy"
        clock = Mock()
        clock.start_time.return_value = None
        routine = DailyRoutine(GameContext(activity=self.activity), clock, lambda: 0)
        with (
            patch.object(daily, "task_screen", return_value=None),
            patch.object(daily, "event_notice", return_value=None),
        ):
            self.assertEqual(routine.recognize(frame)["screen"], "unknown")
            self.check(dict(screen="energy", ads=1, video=True), "energy_ad")
            self.assertEqual(routine.recognize(frame)["screen"], "wait")
            with patch(
                "rogue_bot.adapters.vision.daily_ads.read", return_value="Reward granted"
            ):
                ad = routine.recognize(frame)
                self.assertEqual(self.check(ad, "close_ad"), (293, 55))
                self.assertTrue(daily.stale(np.zeros_like(frame), ad, self.activity))
            self.check(dict(screen="energy", ads=1, video=True), None)
            self.check(dict(screen="daily_reward"), "collect_daily")
            self.check(dict(screen="energy", ads=0, video=False), "close_energy")

    def test_reduced_home_and_quest_frames(self):
        import numpy as np

        from rogue_bot.adapters.vision import daily_rewards as r

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[649 * 4, 30 * 4] = [142, 138, 249]
        frame[646 * 4, 23 * 4] = [59, 30, 127]
        frame[197 * 4, 103 * 4] = [178, 192, 24]
        frame[200 * 4, 103 * 4] = [33, 188, 247]

        def read(frame, box, threshold=180):
            return {227: "Cards", 119: "Daily Quests", 491: "Daily", 257: "GO", 212: "20"}.get(
                box[1], ""
            )

        with (
            patch.object(r, "read", read),
            patch.object(r, "label", lambda frame, box, t: "VIP" if t == 120 else "YIP"),
            patch.object(r, "footer_cross", return_value=560),
        ):
            home = r.home_controls(frame)
            self.assertTrue(home["store_icon"])
            self.assertEqual(home["vip_y"], 211)
            self.assertEqual(r.quests(frame), dict(screen="quests", milestone=20))

    def test_video_symbol_must_disappear_on_paid_coins(self):
        import numpy as np

        from rogue_bot.adapters.vision import daily_rewards as r

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[523 * 4, 52 * 4] = [0, 185, 243]
        frame[520 * 4 : 528 * 4, 59 * 4 : 74 * 4] = [200, 45, 165]
        frame[522 * 4 : 525 * 4, 65 * 4 : 68 * 4] = 255

        def read(frame, box):
            return {662: "Shop", 589: "Top Up", 476: "Coins"}.get(box[1], "")

        with patch.object(r, "read", read):
            self.assertEqual(r.store(frame), dict(screen="coins", offer="ad"))
            frame[520 * 4 : 528 * 4, 59 * 4 : 74 * 4] = [255, 160, 20]
            self.assertEqual(r.store(frame), dict(screen="coins", offer=None))
