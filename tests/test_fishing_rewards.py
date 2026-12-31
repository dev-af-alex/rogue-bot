"""Synthetic scales and a simulated phone. No game images or device required."""

import unittest
from unittest.mock import patch

import numpy as np

from rogue_bot.adapters.vision import fishing, verification
from rogue_bot.application.session import plan
from rogue_bot.domain.fishing import Exchange
from rogue_bot.domain.series import Series
from tests.support import fishing_scale


class FishingRewardsTest(unittest.TestCase):
    def test_pass_heading_moves_but_footer_does_not(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[2648, 128] = (215, 241, 255)
        labels = {(28, 155, 290, 182): "Accumulate total fishing weight to earn rewards!"}
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            self.assertTrue(fishing.fishing_fund(frame))
            frame[2648, 128] = 0
            self.assertFalse(fishing.fishing_fund(frame))

    def test_high_tasks_keep_header_and_dialog_offsets_separate(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[4 * 248, 4 * 268] = (60, 228, 196)
        frame[4 * 265, 4 * 50] = (207, 54, 127)
        labels = {
            (2, 10, 113, 35): "Fishing Event",
            (145, 15, 175, 34): "38",
            (115, 164, 203, 193): "Tasks",
            (232, 262, 275, 284): "CLAIM",
        }
        series = Series(None, mode="fishing")
        with (
            patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")),
            patch.object(fishing, "panel_cross", side_effect=lambda f, y: y == 604),
        ):
            view = fishing.detect(frame, "initial")
            self.assertIsNotNone(view)
            self.assertEqual(plan(view, series, set(), None), ("claim_task", (253, 274)))
            labels[232, 262, 275, 284] = "GO"
            self.assertTrue(verification.stale(frame, view, (253, 274), series, None))
            blocked = fishing.detect(frame, "initial")
            self.assertEqual(plan(blocked, series, set(), None), ("close_tasks", (159, 604)))

    def test_progress_reward_after_catch_or_restart(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[1288, 80] = (71, 39, 51)
        frame[4 * 568, 4 * 140] = (5, 41, 51)
        labels = {
            (2, 45, 113, 70): "Fishing Event",
            (110, 222, 210, 252): "Rewards",
            (60, 614, 260, 641): "Tap anywhere to claim",
        }

        def read(_, rect, threshold=180, **kwargs):
            if rect == (2, 45, 113, 70) and threshold == 180:
                return ""
            return labels.get(rect, "")

        with patch.object(fishing, "read", side_effect=read):
            for phase in ("initial", "returning"):
                series = Series(None, completed=1, mode="fishing", phase=phase)
                view = fishing.detect(frame, phase)
                self.assertEqual(view, {"screen": "fishing_progress"})
                action, point = plan(view, series, set(), None)
                self.assertEqual(action, "claim_progress")
                series.apply(action)
                self.assertEqual((series.completed, series.phase), (1, phase))
                self.assertFalse(verification.stale(frame, view, point, series, None))
            labels.pop((60, 614, 260, 641))
            self.assertTrue(verification.stale(frame, view, point, series, None))

    def test_move_forward_once_per_lake_until_next_milestone(self):
        series = Series(None, mode="fishing", phase="returning")
        lake = dict(
            screen="lake", map_name="Peaceful Lake", bait=1, cost=1, total_kg=59, forward=True
        )

        def choose(**changes):
            return plan(dict(lake, **changes), series, set(), None)[0]

        self.assertEqual(choose(), "aim")
        lake["total_kg"] = 60
        self.assertEqual(choose(forward=False), "aim")
        self.assertEqual(choose(cost=5), None)
        self.assertEqual(choose(bait=0), "leave_lake")
        self.assertEqual(choose(exchange=Exchange().record()), "leave_lake")
        self.assertEqual(choose(), "next_lake")
        series.apply("next_lake", "Peaceful Lake")
        self.assertEqual(choose(), "aim")
        lake["map_name"] = "Tropical Coast"
        self.assertEqual(choose(), "next_lake")
        series.apply("next_lake", "Tropical Coast")
        self.assertEqual(choose(), "aim")
        series.apply("claim_progress")
        self.assertEqual(choose(), "next_lake")

    def test_lake_navigation_requires_stable_arrow_and_weight(self):
        frame = fishing_scale(100)
        for x, y in [(270, 658), (270, 670), (284, 663)]:
            frame[4 * y, 4 * x] = 255
        labels = {
            (2, 45, 113, 70): "Fishing Event",
            (145, 50, 175, 69): "1",
            (113, 601, 139, 624): "x1",
            (148, 572, 170, 595): "1",
            (82, 650, 257, 678): "Peaceful Lake",
            (221, 540, 301, 559): "60,00KG",
        }
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            series = Series(None, mode="fishing")
            view = fishing.detect(frame, "initial")
            action, point = plan(view, series, set(), None)
            self.assertEqual(action, "next_lake")
            frame[4 * 658, 4 * 270] = 0
            self.assertTrue(verification.stale(frame, view, point, series, None))
            frame[4 * 658, 4 * 270] = 255
            labels[(221, 540, 301, 559)] = "6000KG"
            self.assertTrue(verification.stale(frame, view, point, series, None))

    def test_unlock_requires_fishing_backdrop_and_continue_prompt(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[2272, 560] = (5, 41, 51)
        labels = {
            (2, 45, 113, 70): "Fishing Event",
            (60, 614, 260, 641): "Tap anywhere to continue",
        }

        def read(_, rect, threshold=180, **kwargs):
            if rect == (2, 45, 113, 70) and threshold == 180:
                return ""
            return labels.get(rect, "")

        with patch.object(fishing, "read", side_effect=read):
            series = Series(None, mode="fishing", phase="returning")
            view = fishing.detect(frame, series.phase)
            self.assertEqual(view, {"screen": "fishing_progress"})
            self.assertEqual(plan(view, series, set(), None)[0], "claim_progress")
            labels[(60, 614, 260, 641)] = "Unlock"
            self.assertTrue(verification.stale(frame, view, (159, 490), series, None))

    def test_check_tasks_after_exchange_then_return_for_bait(self):
        for exchange in [None, Exchange(remaining=0), Exchange(remaining=5, expected_bait=0)]:
            series = Series(None, mode="fishing", phase="returning")

            def step(action, screen, **values):
                view = dict(screen=screen, **values)
                if exchange:
                    view["exchange"] = exchange.record()
                self.assertEqual(plan(view, series, set(), None)[0], action)
                series.apply(action)
                if exchange:
                    exchange.apply(view, action)

            step("leave_lake", "lake", bait=0)
            step("open_tasks", "fishing_event", bait=0, tasks=True)
            step("close_tasks", "fishing_tasks", ready=False)
            step("open_lake", "fishing_event", bait=2, tasks=True)
            step("aim", "lake", bait=2, cost=1)
            step("cast", "aim")
            step("caught", "caught")
            step("leave_lake", "lake", bait=0)
            step("open_tasks", "fishing_event", bait=0, tasks=True)
            step("close_tasks", "fishing_tasks", ready=False)
            step("done", "fishing_event", bait=0, tasks=True)

    def test_tasks_first_row_must_be_complete_and_claimable(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        for x, y in [(159, 622), (152, 615), (166, 629), (166, 615), (152, 629)]:
            frame[y * 4, x * 4] = (190, 222, 255)
        for x, y in [(147, 622), (159, 609)]:
            frame[y * 4, x * 4] = (69, 37, 49)
        frame[4 * 266, 4 * 268] = (60, 228, 196)
        frame[4 * 283, 4 * 50] = (207, 54, 127)
        labels = {
            (2, 45, 113, 70): "Fishing Event",
            (115, 182, 203, 211): "Tasks",
            (232, 280, 275, 302): "Claim",
            (145, 50, 175, 69): "0",
        }
        series = Series(None, mode="fishing", phase="returning")
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            view = fishing.detect(frame, series.phase)
            self.assertEqual(plan(view, series, set(), None), ("claim_task", (253, 292)))
            series.apply("claim_task")
            reward = dict(screen="bait_reward", quantity=3)
            self.assertEqual(plan(reward, series, set(), None)[0], "claim_task_reward")
            series.apply("claim_task_reward")
            self.assertEqual(plan(reward, series, set(), None), (None, None))
            labels[(232, 280, 275, 302)] = "GO"
            self.assertTrue(verification.stale(frame, view, (253, 292), series, None))
            self.assertEqual(
                plan(fishing.detect(frame, series.phase), series, set(), None)[0], "close_tasks"
            )
            labels[(232, 280, 275, 302)] = "Claim"
            frame[4 * 266, 4 * 268] = 0
            self.assertTrue(verification.stale(frame, view, (253, 292), series, None))
            frame[4 * 622, 4 * 159] = 0
            self.assertIsNone(fishing.detect(frame, series.phase))

    def test_multiple_task_rewards_and_resumed_fishing(self):
        series = Series(None, mode="fishing", phase="returning")
        exchange = Exchange(remaining=0, expected_bait=0)
        for screen, action, values in [
            ("fishing_event", "open_tasks", dict(bait=0, tasks=True)),
            ("fishing_tasks", "claim_task", dict(bait=0, ready=True)),
            ("bait_reward", "claim_task_reward", dict(quantity=3)),
            ("fishing_tasks", "claim_task", dict(bait=3, ready=True)),
            ("bait_reward", "claim_task_reward", dict(quantity=3)),
            ("fishing_tasks", "close_tasks", dict(bait=6, ready=False)),
            ("fishing_event", "open_lake", dict(bait=6, tasks=True)),
            ("lake", "aim", dict(bait=6, cost=1)),
        ]:
            view = dict(screen=screen, **values)
            if screen != "fishing_tasks":
                view["exchange"] = exchange.record()
            self.assertEqual(plan(view, series, set(), None)[0], action)
            series.apply(action)
            exchange.apply(view, action)
        self.assertEqual(series.completed, 0)
        self.assertEqual(exchange.remaining, 0)

    def test_pass_and_packs_once_before_returning_to_fishing(self):
        series = Series(None, mode="fishing", phase="returning")
        hub = dict(
            screen="fishing_event", bait=0, tasks=True, pass_button=True, packs_button=True
        )
        fund = dict(screen="fishing_pass")
        packs = dict(screen="fishing_packs", available=True)
        for view, action in [
            (hub, "open_tasks"),
            (dict(screen="fishing_tasks", ready=False), "close_tasks"),
            (hub, "open_pass"),
            (fund, "claim_pass"),
            (dict(screen="bait_reward", quantity=2), "claim_event_reward"),
            (fund, "close_pass"),
            (dict(hub, bait=2), "open_packs"),
            (packs, "claim_ad_pack"),
            (dict(screen="bait_reward", quantity=2), "claim_event_reward"),
            (packs, "close_packs"),
            (dict(hub, bait=4), "open_lake"),
            (dict(screen="lake", bait=4, cost=1), "aim"),
            (dict(screen="aim"), "cast"),
            (dict(screen="caught"), "caught"),
            (dict(screen="lake", bait=0), "leave_lake"),
            (hub, "open_tasks"),
        ]:
            self.assertEqual(plan(view, series, set(), None)[0], action)
            series.apply(action)
        self.assertEqual(series.completed, 1)

    def test_empty_pass_and_used_pack_end_without_repeat(self):
        series = Series(None, mode="fishing")
        series.apply("close_tasks")
        fund = dict(screen="fishing_pass")
        self.assertEqual(plan(fund, series, set(), None), ("claim_pass", (267, 663)))
        series.apply("claim_pass")
        self.assertEqual(plan(fund, series, set(), None), ("close_pass", (32, 662)))
        series.apply("close_pass")
        packs = dict(screen="fishing_packs", available=False)
        self.assertEqual(plan(packs, series, set(), None), ("close_packs", (159, 613)))
        series.apply("close_packs")
        self.assertEqual(
            plan(
                dict(
                    screen="fishing_event",
                    bait=0,
                    tasks=True,
                    pass_button=True,
                    packs_button=True,
                ),
                series,
                set(),
                None,
            ),
            ("done", None),
        )

    def test_high_pack_panel_checks_limit_before_tapping(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        for x in (218, 274):
            frame[4 * 269, 4 * x] = (231, 221, 130)
        frame[4 * 266, 4 * 241] = (217, 108, 140)
        frame[4 * 268, 4 * 246] = (248, 235, 218)
        labels = {
            (2, 10, 113, 35): "Fishing Event",
            (88, 156, 230, 184): "Event Packs",
            (34, 222, 153, 241): "Ad Fishing Pack",
            (207, 240, 283, 252): "Daily Limit: 0/1",
        }
        series = Series(None, mode="fishing")
        with (
            patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")),
            patch.object(fishing, "panel_cross", side_effect=lambda f, y: y == 595),
        ):
            view = fishing.detect(frame, "initial")
            self.assertIsNotNone(view)
            self.assertEqual(plan(view, series, set(), None), ("claim_ad_pack", (246, 268)))
            labels[207, 240, 283, 252] = "Daily Limit: 1/1"
            self.assertTrue(verification.stale(frame, view, (246, 268), series, None))
            blocked = fishing.detect(frame, "initial")
            self.assertEqual(plan(blocked, series, set(), None), ("close_packs", (159, 595)))

    def test_ad_pack_cancels_for_wrong_label_button_and_limit(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        for x in (218, 274):
            frame[4 * 287, 4 * x] = (230, 219, 128)
        frame[4 * 284, 4 * 241] = (219, 107, 139)
        frame[4 * 286, 4 * 246] = (248, 232, 217)
        labels = {
            (34, 240, 153, 259): "Ad Fishing Pack",
            (207, 258, 283, 270): "Daily Limit: 0/1",
        }
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            self.assertTrue(fishing.ad_pack_available(frame))
            for key, wrong in [
                ((34, 240, 153, 259), "Bait Pack 1"),
                ((207, 258, 283, 270), "Daily Limit: 1/1"),
                ((207, 258, 283, 270), ""),
            ]:
                with patch.dict(labels, {key: wrong}):
                    self.assertFalse(fishing.ad_pack_available(frame))
            frame[4 * 287, 4 * 218] = (50, 220, 190)
            self.assertFalse(fishing.ad_pack_available(frame))

    def test_weight_ocr_is_corrected_only_in_catch_badges(self):
        series = Series(None, mode="fishing", phase="playing")
        for raw, expected in [
            ("Lkg", "4kg"),
            ("Lkeg", "4kg"),
            ("2k¢g", "2kg"),
            ("14kg", "14kg"),
            ("1kg", "1kg"),
            ("L", "L"),
        ]:
            with (
                self.subTest(raw=raw),
                patch.object(
                    fishing,
                    "read",
                    side_effect=["Rewards", "Tap anywhere to claim", "Lionfish", raw],
                ),
            ):
                view = fishing.reward(None)
                self.assertEqual(view, dict(screen="caught", fish="Lionfish", weight=expected))
                self.assertEqual(plan(view, series, set(), None)[0], "caught")

    def test_weight_recheck_accepts_same_digit_but_cancels_changed_catch(self):
        series = Series(None, mode="fishing", phase="playing")
        view = dict(screen="caught", fish="Threadfin Butterflyfish", weight="4kg")
        for raw, stale in [("Lkg", False), ("5kg", True)]:
            with patch.object(
                fishing,
                "read",
                side_effect=["", "", "Rewards", "Tap anywhere to claim", view["fish"], raw],
            ):
                self.assertEqual(
                    verification.stale(None, view, (159, 490), series, None), stale
                )
