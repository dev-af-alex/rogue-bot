"""Synthetic scales and a simulated phone. No game images or device required."""

import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import VideoFrame
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage.history import recent, saved_options
from rogue_bot.adapters.vision import fishing, verification
from rogue_bot.application.analytics import summarize
from rogue_bot.application.controller import Controller, create_run
from rogue_bot.application.replay import replay
from rogue_bot.application.session import Run, plan
from rogue_bot.bootstrap.config import Options
from rogue_bot.domain.fishing import REEL, Exchange, Line, cast_delay, pull_ms, release_line
from rogue_bot.domain.series import Series


def scale(needle, *, bright=True):
    frame = np.zeros((2772, 1272, 3), np.uint8)
    frame[2250:2300, 540:580] = (23, 204, 254)
    strip = frame[1812:2028:2, 312:960:2]
    strip[10:90, 190:280] = (0, 198, 43)
    if bright:
        strip[10:90, 221:242] = (0, 243, 54)
    strip[10:90, needle - 2 : needle + 3] = (0, 198, 254)
    return frame


class FishingTest(unittest.TestCase):
    def test_perfect_center_and_timing_in_both_directions(self):
        first = fishing.casting_scale(scale(88))
        latest = fishing.casting_scale(scale(121))
        self.assertEqual(latest, dict(screen="aim", target=231, needle=121))
        self.assertAlmostEqual(cast_delay(first, latest, 0.1), 110 / 330 - 0.108)
        self.assertAlmostEqual(
            cast_delay(dict(target=90, needle=233), dict(target=90, needle=200), 0.1),
            110 / 330 - 0.108,
        )

    def test_no_guess_on_good_only_wrong_direction_or_stale_sample(self):
        self.assertIsNone(fishing.casting_scale(scale(100, bright=False)))
        first = fishing.casting_scale(scale(88))
        latest = fishing.casting_scale(scale(121))
        for other, elapsed in [
            (None, 0.1),
            (first, 0.1),
            (latest, 1),
            (dict(latest, needle=55), 0.1),
            (dict(latest, target=211), 0.1),
            (dict(latest, needle=148), 0.1),
        ]:
            self.assertIsNone(cast_delay(first, other, elapsed))

    def test_tension_shape_and_release(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        x = np.arange(-135, 136)
        frame[2 * (945 + x * x // 600), 2 * (318 + x)] = (98, 75, 34)
        for length, expected in [(49, 18), (111, 41), (150, 55), (200, 74)]:
            dx = x[:length]
            frame[2 * (945 + dx * dx // 600), 2 * (318 + dx)] = (101, 200, 254)
            self.assertEqual(fishing.line_tension(frame), expected)
        frame[1950, 366] = 0
        self.assertIsNone(fishing.line_tension(frame))

    def test_empty_balance_with_disabled_reel(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        with patch.object(fishing, "read", side_effect=["Fishing Event", "", "", "0", "x1"]):
            view = fishing.detect(frame, "returning")
        self.assertEqual(view, dict(screen="lake", bait=0))
        series = Series(None, mode="fishing", phase="returning")
        self.assertEqual(plan(view, series, set(), None), ("leave_lake", (33, 662)))
        self.assertEqual(
            plan(dict(view, exchange=asdict(Exchange())), series, set(), None)[0], "leave_lake"
        )

    def test_pond_cost_and_recheck(self):
        frame = scale(100)
        series = Series(2, mode="fishing")
        with patch.object(
            fishing, "read", side_effect=["Fishing Event", "", "", "17", "x1", "1"]
        ):
            view = fishing.detect(frame, "initial")
        self.assertEqual(plan(view, series, set(), None), ("aim", REEL))
        for changed in [dict(view, cost=5), dict(view, bait=0), None]:
            with patch.object(fishing, "detect", return_value=changed):
                self.assertTrue(verification.stale(frame, view, REEL, series, None))
        self.assertEqual(
            plan(dict(view, bait=0), series, set(), None), ("leave_lake", (33, 662))
        )
        for unsafe in [
            dict(view, cost=5),
            {"screen": "lake", "bait": 3},
            {"screen": "home", "mode": "adventure"},
        ]:
            self.assertEqual(plan(unsafe, series, set(), None), (None, None))

    def test_only_verified_retry_cross_and_no_blind_claim(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        series = Series(1, phase="playing", mode="fishing")
        for dx in (-8, 0, 8):
            for dy in (-8, 0, 8):
                frame[4 * (463 + dy), 4 * (159 + dx)] = (
                    (195, 228, 255) if abs(dx) == abs(dy) else (69, 38, 50)
                )
        with patch.object(fishing, "read", side_effect=["Fishing Event", "Retry Now!"]):
            view = fishing.detect(frame, "playing")
        self.assertEqual(plan(view, series, set(), None), ("decline_retry", (159, 463)))
        frame[4 * 463, 4 * 159] = 0
        with patch.object(fishing, "read", return_value="Fishing Event"):
            self.assertTrue(verification.stale(frame, view, (159, 463), series, None))
        with patch.object(fishing, "read", return_value="Rewards"):
            self.assertIsNone(fishing.detect(frame, "playing"))
        self.assertEqual(plan({"screen": "dismiss"}, series, set(), None), (None, None))

    def test_tension_spike_cancels_hold(self):
        series = Series(1, phase="playing", mode="fishing")
        view = dict(screen="tension", tension=25, color="green", floor=18, distance=80)
        with patch.object(fishing, "detect", return_value=dict(view, tension=72)):
            self.assertTrue(verification.stale(None, view, REEL, series, None))

        with patch.object(fishing, "detect", return_value=dict(view, color="red")):
            self.assertTrue(verification.stale(None, view, REEL, series, None))

    def test_marker_color_and_distance(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        for name, color in [
            ("green", (60, 228, 196)),
            ("yellow", (0, 197, 254)),
            ("red", (99, 76, 253)),
        ]:
            frame[1368:1468, 818:918] = color
            frame[1393:1443, 843:893] = 0
            self.assertEqual(fishing.fish_marker(frame), dict(color=name, distance=80))
        frame[1368:1468, 818:918] = (220, 230, 240)
        self.assertIsNone(fishing.fish_marker(frame))

    def test_rarity_only_at_a_stable_single_bait_stop(self):
        for floor, name in [(18, "Rare"), (34, "Epic"), (51, "Legendary"), (27, None)]:
            line = Line()
            self.assertIsNone(line.observe(floor + 1))
            self.assertIsNone(line.rarity(1))
            self.assertEqual(line.observe(floor), floor)
            self.assertEqual(line.observe(65), floor)
            self.assertEqual(line.rarity(1), name)
            self.assertIsNone(line.rarity(5))

    def test_growth_uses_rarity_and_same_color_samples(self):
        view = dict(tension=34, distance=80, color="yellow", floor=34)
        rare_red = pull_ms(dict(view, color="red", rarity="Rare"))
        epic_red = pull_ms(dict(view, color="red", rarity="Epic"))
        self.assertGreater(epic_red, rare_red)
        epic = pull_ms(dict(view, rarity="Epic"))
        line = Line()
        line.learn(
            [
                (0, "red", 35),
                (0.05, "red", 37),
                (0.1, "yellow", 39),
                (0.2, "yellow", 41),
                (0.3, "yellow", 43),
                (0.4, "yellow", 45),
                (1.0, "yellow", 70),
            ]
        )
        self.assertEqual(line.rates, {"yellow": 20})
        self.assertLess(pull_ms(dict(view, rarity="Epic", rates=line.rates)), epic)
        self.assertTrue(release_line("red", 80, {"red": 80}))

    def test_color_stop_and_distance_change_the_hold(self):
        view = dict(tension=34, distance=60, floor=34)
        green = pull_ms(dict(view, color="green"))
        yellow = pull_ms(dict(view, color="yellow"))
        red = pull_ms(dict(view, color="red"))
        self.assertGreater(green, yellow)
        self.assertGreater(yellow, red)
        self.assertGreater(red, 0)
        self.assertEqual(pull_ms(dict(view, color="red", floor=8)), 0)
        self.assertGreater(pull_ms(dict(view, color="red", tension=46)), 0)
        self.assertGreater(pull_ms(dict(view, color="red", distance=100, tension=46)), 0)
        for color in ("green", "yellow", "red", None):
            self.assertEqual(pull_ms(dict(view, color=color, tension=80)), 0)
            self.assertEqual(pull_ms(dict(view, color=color, distance=0)), 0)

    def test_timed_input_cancels_when_late_paused_or_focus_lost(self):
        phone = Phone.__new__(Phone)
        phone.verify = Mock()
        phone.adb = Mock()
        phone.mode = "scrcpy"
        phone.source = Mock()
        phone.last = Mock()
        with patch("rogue_bot.adapters.device.phone.time.monotonic", return_value=1.0):
            self.assertFalse(phone.cast(REEL, 0.98, lambda: False))
            self.assertFalse(phone.cast(REEL, 1.0, lambda: True))
            phone.verify.side_effect = RuntimeError("foreground")
            with self.assertRaises(RuntimeError):
                phone.cast(REEL, 1.0, lambda: False)
        phone.adb.assert_not_called()

    def test_resume_cannot_enable_codex(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "sample"
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        with closing(Run(folder, False, phone=Mock(), mode="fishing")) as run:
            run.db.execute("INSERT INTO log VALUES (0,NULL,'{}','cast',0)")
            run.db.commit()
        controller = Controller(root)
        with patch("rogue_bot.application.controller.Thread"):
            controller.start(None, resume_id="sample", local_only=False)
        self.assertTrue(controller.options.local_only)

    def test_only_local_streaming_capture(self):
        for config in [dict(join=True), dict(local_only=False)]:
            with self.assertRaises(ValueError):
                Options(mode="fishing", **config)
        with self.assertRaisesRegex(RuntimeError, "scrcpy"):
            create_run(None, Options(mode="fishing"), Mock(mode="adb"), None, resume=False)
        for mode in ("scrcpy", "grpc", "grpc-rgb"):
            with self.subTest(mode=mode), patch.object(fishing, "detect", return_value=None):
                phone = Mock(mode=mode)
                with self.assertRaisesRegex(RuntimeError, "Open Fishing Journey"):
                    create_run(None, Options(mode="fishing"), phone, None, resume=False)
                phone.frame.assert_called_once()

    def test_simulated_two_casts_one_miss_and_a_cancelled_input(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "sample"
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        phone = Mock(mode="scrcpy")
        blank = np.zeros((2772, 1272, 3), np.uint8)

        def frame():
            phone.last = VideoFrame(blank, 0, phone.last.timestamp + 0.1, 0)
            return blank

        phone.last = VideoFrame(blank, 0, 0, 0)
        phone.frame.side_effect = frame
        phone.cast.side_effect = [False, True, True]
        phone.reel.return_value = [(1.0, "green", 18), (1.1, "green", 19)]
        lake = dict(screen="lake", cost=1, bait=2)
        aim = dict(screen="aim", target=231, needle=88)
        moving = dict(aim, needle=121)
        tension = dict(screen="tension", tension=18, color="green", distance=80)
        catch = dict(screen="caught", fish="Bluegill", weight="1kg")
        retry = dict(screen="retry_fish")
        miss = dict(screen="escaped")
        frames = [
            lake,
            lake,
            aim,
            moving,
            aim,
            moving,
            tension.copy(),
            tension.copy(),
            tension.copy(),
            catch,
            catch,
            lake,
            lake,
            aim,
            moving,
            retry,
            retry,
            miss,
            miss,
            dict(lake, bait=0),
            dict(lake, bait=0),
            *[dict(screen="fishing_event", bait=0, tasks=True) for _ in range(2)],
            *[dict(screen="fishing_tasks", ready=False, bait=0) for _ in range(2)],
            *[dict(screen="fishing_event", bait=0, tasks=True) for _ in range(2)],
        ]
        with (
            patch.object(fishing, "detect", side_effect=frames),
            patch("rogue_bot.application.recognition.local") as combat,
            closing(Run(folder, False, 1, phone=phone, mode="fishing")) as run,
        ):
            run.clock = Mock(side_effect=iter(range(100)))
            run.play()
            combat.assert_not_called()
            self.assertEqual(run.series.completed, 2)
            self.assertEqual(
                run.db.execute(
                    "SELECT COUNT(*) FROM inputs WHERE completed IS NULL"
                ).fetchone()[0],
                0,
            )
        self.assertEqual(phone.cast.call_count, 3)
        phone.reel.assert_called_once_with(REEL, {}, fishing.line_sample, ANY)
        self.assertEqual(recent(folder)["stats"]["starts"], 2)
        self.assertIsNone(saved_options(folder))
        self.assertEqual(replay(folder)["review"], 0)
        report = summarize(root)
        self.assertEqual((report["wins"], report["finished"]), (1, 2))

    def test_auto_exchange_only_accepts_verified_one_for_one(self):

        exchange = Exchange()
        hub = dict(screen="fishing_event", bait=0)
        exchange.apply(hub, "visit_exchange")
        card = dict(screen="exchange_shop", stock=2, used=18, offer=True)
        self.assertEqual(exchange.plan(dict(card, offer=False)), (None, None))
        self.assertEqual(exchange.plan(card)[0], "select_bait")
        exchange.apply(card, "select_bait")
        dialog = dict(screen="exchange_bait", stock=2, quantity=1)
        self.assertEqual(exchange.plan(dict(dialog, stock=1)), (None, None))
        self.assertEqual(exchange.plan(dialog), ("select_max", (241, 359)))
        exchange.apply(dialog, "select_max")
        self.assertEqual(exchange.plan(dialog), (None, None))
        maximum = dict(dialog, quantity=2)
        self.assertEqual(exchange.plan(maximum)[0], "exchange_max")
        exchange.apply(maximum, "exchange_max")
        self.assertEqual(exchange.plan(maximum), (None, None))
        self.assertEqual(exchange.plan(card), (None, None))
        self.assertEqual(exchange.plan(dict(card, stock=0, used=20))[0], "leave_exchange")
        self.assertEqual(exchange.expected_bait, 2)

    def test_exchange_price_or_currency_change_cancels(self):
        series = Series(1, mode="fishing")
        dialog = dict(screen="exchange_bait", stock=1)
        with (
            patch.object(fishing, "broken_bait", return_value=False),
            patch.object(fishing, "read", side_effect=["Exchange", "Bait", "x1", "1"]),
        ):
            self.assertIsNone(fishing.exchange_dialog(None))
        with (
            patch.object(fishing, "broken_bait", return_value=True),
            patch.object(fishing, "read", side_effect=["Exchange", "Bait", "Max", "1500/2300"]),
        ):
            self.assertIsNone(fishing.exchange_dialog(None))
        with patch.object(fishing, "detect", return_value=dict(dialog, stock=2)):
            self.assertTrue(verification.stale(None, dialog, (159, 419), series, None))

    def test_release_rare_only_with_remaining_exchanges(self):

        for remaining, level, cost, release in [
            (1, 18, 1, True),
            (0, 18, 1, False),
            (None, 18, 1, False),
            (2, 34, 1, False),
            (14, 50, 1, False),
            (2, 50, 1, False),
            (2, 18, 2, False),
        ]:
            from rogue_bot.application.fishing import recognize_fishing

            activity = Series(1, mode="fishing", phase="playing")
            activity.context.line = Line(sample=level)
            activity.context.exchange = Exchange(remaining=remaining)
            activity.context.bait_cost = cost
            view = dict(screen="tension", tension=level, color="green", distance=80)
            with patch.object(fishing, "detect", return_value=view):
                result = recognize_fishing(
                    activity, None, age=0, previous_action=None, recorder=Mock()
                )
            self.assertEqual(result.get("reason") == "release_rare", release)
            self.assertEqual(
                plan(result, activity, set(), None)[0], None if release else "reel"
            )

    def test_last_escape_returns_to_shop_then_uses_replacement(self):

        series = Series(1, mode="fishing", phase="returning", completed=1)
        exchange = Exchange(remaining=1)
        exchange.apply({}, "escaped")
        lake = dict(screen="lake", bait=0)
        hub = dict(screen="fishing_event", bait=0)
        shop = dict(screen="exchange_shop", used=19, stock=1, offer=True)
        self.assertEqual(exchange.plan(dict(shop, stock=0)), (None, None))
        for view, action in [
            (lake, "leave_lake"),
            (hub, "visit_exchange"),
            (shop, "select_bait"),
            (dict(screen="exchange_bait", stock=1, quantity=1), "select_max"),
            (dict(screen="exchange_bait", stock=1, quantity=1), "exchange_max"),
            (dict(screen="bait_reward"), "claim_bait"),
            (dict(shop, used=20, stock=0), "leave_exchange"),
            (dict(hub, bait=1), "open_lake"),
            (dict(lake, bait=1, cost=1), "aim"),
        ]:
            result = plan(dict(view, exchange=asdict(exchange)), series, set(), None)
            self.assertEqual(result[0], action)
            exchange.apply(view, action)
        self.assertEqual(exchange.remaining, 0)

    def test_spend_all_bait_before_each_exchange_batch(self):
        series = Series(1, mode="fishing")
        exchange = Exchange()

        def step(action, screen, **values):
            view = dict(screen=screen, exchange=asdict(exchange), **values)
            self.assertEqual(plan(view, series, set(), None)[0], action)
            exchange.apply(view, action)
            series.apply(action)

        step("visit_exchange", "fishing_event", bait=2)
        step("leave_exchange", "exchange_shop", used=17, stock=1, offer=True)
        self.assertEqual(exchange.remaining, 2)
        step("open_lake", "fishing_event", bait=2)
        for used, stock in [(17, 2), (19, 1)]:
            step("aim", "lake", bait=2, cost=1)
            step("cast", "aim")
            step("escaped", "escaped")
            self.assertEqual(exchange.remaining, 20 - used - stock)
            step("aim", "lake", bait=1, cost=1)
            step("cast", "aim")
            step("caught", "caught")
            step("leave_lake", "lake", bait=0)
            step("visit_exchange", "fishing_event", bait=0)
            step("select_bait", "exchange_shop", used=used, stock=stock, offer=True)
            step("select_max", "exchange_bait", stock=stock, quantity=1)
            step("exchange_max", "exchange_bait", stock=stock, quantity=stock)
            step("claim_bait", "bait_reward", quantity=stock)
            step("leave_exchange", "exchange_shop", used=used + stock, stock=0, offer=True)
            step("open_lake", "fishing_event", bait=stock)
        step("aim", "lake", bait=1, cost=1)
        step("cast", "aim")
        step("caught", "caught")
        step("leave_lake", "lake", bait=0)

    def test_limit_with_surplus_tackle_stops_after_last_bait(self):
        exchange = Exchange(expected_bait=1)
        shop = dict(screen="exchange_shop", used=19, stock=3, offer=True)
        exchange.apply(shop, "leave_exchange")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 1))
        exchange.apply({}, "aim")
        exchange.apply({}, "escaped")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 1))
        exchange.apply(dict(bait=0), "visit_exchange")
        exchange.apply(shop, "select_bait")
        exchange.apply({}, "exchange_one")
        limit = dict(shop, used=20, stock=2)
        self.assertEqual(exchange.plan(limit)[0], "leave_exchange")
        exchange.apply(limit, "leave_exchange")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 0))
        series = Series(1, mode="fishing", phase="returning")
        empty = dict(screen="lake", bait=0)
        self.assertEqual(
            plan(dict(empty, exchange=asdict(exchange)), series, set(), None)[0], None
        )
        exchange.apply({}, "aim")
        self.assertEqual(
            plan(dict(empty, exchange=asdict(exchange)), series, set(), None)[0], "leave_lake"
        )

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
        self.assertEqual(choose(exchange=asdict(Exchange())), "leave_lake")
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
        frame = scale(100)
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

    def test_exchange_displays_stock_before_unit_price(self):
        for price, stock in [("5/1", 5), ("1/1", 1), ("1/5", None), ("0/1", None)]:
            with (
                patch.object(fishing, "broken_bait", return_value=True),
                patch.object(
                    fishing, "read", side_effect=["Exchange", "Bait", "Max", price, "x1"]
                ),
            ):
                self.assertEqual(
                    fishing.exchange_dialog(None),
                    dict(screen="exchange_bait", stock=stock, quantity=1) if stock else None,
                )

    def test_max_must_match_counter_and_reward(self):
        exchange = Exchange(remaining=0, used=18, stock=4, confirming=True, expected_bait=0)
        dialog = dict(screen="exchange_bait", stock=4, quantity=1)
        exchange.apply(dialog, "select_max")
        for count in (1, 3, 4):
            self.assertEqual(exchange.plan(dict(dialog, quantity=count)), (None, None))
        maximum = dict(dialog, quantity=2)
        self.assertEqual(exchange.plan(maximum)[0], "exchange_max")
        exchange.apply(maximum, "exchange_max")
        self.assertEqual((exchange.used, exchange.stock, exchange.expected_bait), (20, 2, 2))
        self.assertEqual(exchange.plan(dict(screen="bait_reward", quantity=1)), (None, None))
        self.assertEqual(exchange.plan(dict(screen="bait_reward", quantity=2))[0], "claim_bait")

    def test_max_rejects_mismatched_multiplier_and_total_cost(self):
        for count in ("x4", "x1"):
            with (
                patch.object(fishing, "broken_bait", return_value=True),
                patch.object(
                    fishing, "read", side_effect=["Exchange", "Bait", "Max", "4/4", count]
                ),
            ):
                view = fishing.exchange_dialog(None)
                self.assertEqual(
                    view,
                    dict(screen="exchange_bait", stock=4, quantity=4)
                    if count == "x4"
                    else None,
                )

    def test_legendary_uses_measured_headroom_at_fifty_percent(self):
        view = dict(tension=50, floor=50, rarity="Legendary", distance=100, color="green")
        self.assertGreaterEqual(pull_ms(view), 800)
        self.assertEqual(pull_ms(view), 5250)
        self.assertTrue(release_line("red", 82, {"red": 60}))
        self.assertEqual(pull_ms(dict(view, tension=72)), 2500)

    def test_release_uses_live_tension_and_color(self):
        for color, tension, release in [
            ("green", 74, False),
            ("red", 74, False),
            ("yellow", 89, True),
            ("green", 89, True),
            (None, None, True),
        ]:
            self.assertEqual(release_line(color, tension), release)

    def test_reel_stops_on_cancel_or_high_tension(self):
        for cancelled in (True, False):
            phone = Phone.__new__(Phone)
            phone.executable = "adb"
            phone.serial = "test"
            phone.verify = Mock()
            phone.source = Mock()
            phone.last = Mock(generation=1)
            phone.source.frames.wait_update.side_effect = lambda *args: Mock(
                timestamp=time.monotonic(), generation=1, image=None
            )
            child = Mock(returncode=0)
            with patch("subprocess.Popen", return_value=child):
                samples = phone.reel(REEL, {}, lambda frame: ("red", 89), lambda: cancelled)
            if cancelled:
                self.assertIsNone(samples)
                child.communicate.assert_not_called()
            else:
                child.communicate.assert_called_once()
                self.assertEqual(len(samples), 1)

    def test_wait_for_slack_then_resume_before_the_stop_in_every_color(self):
        for floor in (18, 34, 50):
            for color in ("green", "yellow", "red"):
                view = dict(floor=floor, color=color, distance=80, tension=floor + 23)
                self.assertGreater(pull_ms(view), 0)
                self.assertEqual(pull_ms(dict(view, tension=floor + 30)), 0)
                self.assertFalse(release_line(color, 74))
                self.assertTrue(release_line(color, 90))

    def test_release_reserves_for_immediate_red_even_on_green(self):
        for color in ("green", "yellow", "red"):
            self.assertTrue(release_line(color, 84, {"green": 5, "red": 40}, 0.20))
            self.assertFalse(release_line(color, 80, {"green": 5, "red": 40}, 0.20))
            self.assertTrue(release_line(color, 80, {"red": 60}, 0.20))

    def test_check_tasks_after_exchange_then_return_for_bait(self):
        for exchange in [None, Exchange(remaining=0), Exchange(remaining=5, expected_bait=0)]:
            series = Series(None, mode="fishing", phase="returning")

            def step(action, screen, **values):
                view = dict(screen=screen, **values)
                if exchange:
                    view["exchange"] = asdict(exchange)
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
                view["exchange"] = asdict(exchange)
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
                side_effect=["", "Rewards", "Tap anywhere to claim", view["fish"], raw],
            ):
                self.assertEqual(
                    verification.stale(None, view, (159, 490), series, None), stale
                )
