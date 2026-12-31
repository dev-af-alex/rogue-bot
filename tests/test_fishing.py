"""Synthetic scales and a simulated phone. No game images or device required."""

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import FrameBuffer, StaleFrame, VideoFrame
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.storage.history import recent, saved_options
from rogue_bot.adapters.vision import fishing, verification
from rogue_bot.application.actions import InputOutcomeUnknown
from rogue_bot.application.analytics import summarize
from rogue_bot.application.commands import NotSent, Reel
from rogue_bot.application.controller import Controller, create_run
from rogue_bot.application.device_errors import TransportInterrupted
from rogue_bot.application.replay import replay
from rogue_bot.application.session import Run, plan
from rogue_bot.bootstrap.config import Options
from rogue_bot.domain.fishing import REEL, Exchange, Line, cast_delay, pull_ms, release_line
from rogue_bot.domain.modes import DEFAULT_LEVEL
from rogue_bot.domain.series import Series
from tests.support import Clock, fishing_scale, simulated_phone


class FishingTest(unittest.TestCase):
    def cast(self, phone, at, cancelled, sample):
        return phone.cast(REEL, at, cancelled, sample, fishing.CAST_STRIP, fishing.cast_marker)

    def reel_session(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        phone = Phone.__new__(Phone)
        phone.executable = "adb"
        phone.serial = "test"
        phone.mode = "grpc"
        phone.verify = Mock()
        phone.source = Mock()
        phone.last = Mock(generation=1)
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        return self.enterContext(closing(Run(root, False, phone=phone, mode="fishing")))

    def send_reel(self, run):
        return run.executor.send("reel.png", Reel(REEL, {}))

    def test_expired_frame_before_reel_cancels_the_intent_without_touching(self):
        run = self.reel_session()
        run.phone.source.frames.guard.side_effect = StaleFrame("expired")
        with patch("subprocess.Popen") as start:
            self.assertIs(self.send_reel(run), NotSent.CANCELLED)
        start.assert_not_called()
        self.assertFalse(journal.input_pending(run.db))
        self.assertFalse(journal.has_history(run.db))

    def test_stream_lost_after_reel_down_releases_touch_and_blocks_retry(self):
        run = self.reel_session()
        run.phone.source.frames.wait_update.side_effect = TransportInterrupted("stream lost")
        with (
            patch("subprocess.Popen") as start,
            self.assertRaises(InputOutcomeUnknown) as error,
        ):
            self.send_reel(run)
        self.assertIs(
            error.exception.__cause__, run.phone.source.frames.wait_update.side_effect
        )
        start.return_value.communicate.assert_called_once_with(input=b"up\n", timeout=6)
        self.assertTrue(journal.input_pending(run.db))
        with self.assertRaisesRegex(RuntimeError, "outcome of the last command is unknown"):
            journal.bind_series(
                run.db,
                "fishing",
                DEFAULT_LEVEL,
                None,
            )

    def test_perfect_center_and_timing_in_both_directions(self):
        first = fishing.casting_scale(fishing_scale(88))
        latest = fishing.casting_scale(fishing_scale(121))
        self.assertEqual(latest, dict(screen="aim", target=231, needle=121))
        for latency in (0.055, 0.095, 0.145):
            self.assertAlmostEqual(cast_delay(first, latest, 0.1, latency), 110 / 330 - latency)
            self.assertAlmostEqual(
                cast_delay(
                    dict(target=90, needle=233), dict(target=90, needle=200), 0.1, latency
                ),
                110 / 330 - latency,
            )
        for latency in (None, 0, -0.02, 0.5):
            self.assertIsNone(cast_delay(first, latest, 0.1, latency))

    def test_wide_cast_band_and_verification(self):
        def wide_scale(needle):
            frame = fishing_scale(needle)
            strip = frame[fishing.CAST_STRIP]
            strip[5:103, 179:309] = (0, 198, 43)
            strip[13:91, 216:261] = (0, 243, 54)
            return frame

        first, latest = wide_scale(88), wide_scale(121)
        with patch.object(fishing, "read", return_value="Fishing Event"):
            view = fishing.detect(first, "aiming")
            self.assertEqual(view, dict(screen="aim", target=238, needle=88))
            self.assertEqual(fishing.cast_marker(latest[fishing.CAST_STRIP]), 121)
            series = Series(None, mode="fishing", phase="aiming")
            self.assertEqual(plan(view, series, set(), None), ("cast", REEL))
            delay = verification.verified_cast_delay(latest, view, 0.1, 0.07)
            self.assertAlmostEqual(delay, 117 / 330 - 0.07)
            latest[fishing.CAST_STRIP][5:103, 150:179] = (0, 198, 43)
            self.assertIsNone(verification.verified_cast_delay(latest, view, 0.1, 0.07))

    def test_no_guess_on_good_only_wrong_direction_or_stale_sample(self):
        self.assertIsNone(fishing.casting_scale(fishing_scale(100, bright=False)))
        first = fishing.casting_scale(fishing_scale(88))
        latest = fishing.casting_scale(fishing_scale(121))
        for other, elapsed in [
            (None, 0.1),
            (first, 0.1),
            (latest, 1),
            (dict(latest, needle=55), 0.1),
            (dict(latest, target=211), 0.1),
            (dict(latest, needle=148), 0.1),
        ]:
            self.assertIsNone(cast_delay(first, other, elapsed, 0.075))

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

    def test_high_event_header_uses_matching_balance_and_rechecks_lake_cost(self):
        frame = fishing_scale(100)
        series = Series(None, mode="fishing")
        labels = {
            (2, 10, 113, 35): "Fishing Event",
            (145, 15, 175, 34): "38",
            (145, 50, 175, 69): "0",
            (90, 445, 235, 469): "Fishing Journey",
            (113, 601, 139, 624): "x1",
            (148, 572, 170, 595): "1",
        }
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            event = fishing.detect(frame, "initial")
            self.assertIsNotNone(event)
            self.assertEqual(event["bait"], 38)
            self.assertEqual(plan(event, series, set(), None), ("open_lake", (159, 542)))
            labels.pop((90, 445, 235, 469))
            lake = fishing.detect(frame, "initial")
            self.assertEqual(lake, dict(screen="lake", bait=38, cost=1))
            self.assertEqual(plan(lake, series, set(), None), ("aim", REEL))
            self.assertFalse(verification.stale(frame, lake, REEL, series, None))
            labels[148, 572, 170, 595] = "5"
            self.assertTrue(verification.stale(frame, lake, REEL, series, None))
            labels.pop((145, 15, 175, 34))
            self.assertIsNone(fishing.detect(frame, "returning"))

    def test_empty_balance_with_disabled_reel(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        with patch.object(fishing, "read", side_effect=["Fishing Event", "", "", "0", "x1"]):
            view = fishing.detect(frame, "returning")
        self.assertEqual(view, dict(screen="lake", bait=0))
        series = Series(None, mode="fishing", phase="returning")
        self.assertEqual(plan(view, series, set(), None), ("leave_lake", (33, 662)))
        self.assertEqual(
            plan(dict(view, exchange=Exchange().record()), series, set(), None)[0], "leave_lake"
        )

    def test_pond_cost_and_recheck(self):
        frame = fishing_scale(100)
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

    def test_shifted_retry_only_closes_the_verified_cross(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        series = Series(1, phase="playing", mode="fishing")
        for dx in (-8, 0, 8):
            for dy in (-8, 0, 8):
                frame[4 * (445 + dy), 4 * (159 + dx)] = (
                    (195, 228, 255) if abs(dx) == abs(dy) else (69, 38, 50)
                )
        labels = {(2, 10, 113, 35): "Fishing Event", (105, 238, 213, 264): "Retry Now!"}
        with patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")):
            view = fishing.detect(frame, "playing")
            self.assertIsNotNone(view)
            self.assertEqual(plan(view, series, set(), None), ("decline_retry", (159, 445)))
            frame[4 * 445, 4 * 159] = 0
            self.assertTrue(verification.stale(frame, view, (159, 445), series, None))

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
            self.assertFalse(self.cast(phone, 0.98, lambda: False, fishing.casting_scale))
            self.assertFalse(self.cast(phone, 1.0, lambda: True, fishing.casting_scale))
            phone.verify.side_effect = RuntimeError("foreground")
            with self.assertRaises(RuntimeError):
                self.cast(phone, 1.0, lambda: False, fishing.casting_scale)
        phone.adb.assert_not_called()

    def test_cast_rechecks_the_moving_needle_immediately_before_dispatch(self):
        # A measured 80 ms tap and a 20 ms old frame leave 33 px to travel.
        for needle, stamp, bright, reset, sent in (
            (198, 0.980, True, False, True),
            (185, 0.980, True, False, False),  # slowed down
            (211, 0.980, True, False, False),  # sped up
            (139, 0.980, True, False, False),  # stalled
            (198, 0.980, False, False, False),
            (178, 0.920, True, False, False),  # latest frame too old
            (198, 0.980, True, True, False),
        ):
            phone = Phone.__new__(Phone)
            phone._reset_cast_timing()
            phone.verify = Mock()
            phone.adb = Mock()
            phone.mode = "grpc"
            phone.frame_metrics = {}
            phone.cast_latency = 0.080
            frames = FrameBuffer()
            phone.source = Mock(frames=frames)
            original = fishing_scale(139)
            frames.publish(original, 0.8)
            phone.last = frames.latest
            if reset:
                frames.reset()
            for step in range(1, 9):
                frames.publish(original, 0.8 + (stamp - 0.8) * step / 9)
            frames.publish(fishing_scale(needle, bright=bright), stamp)
            with (
                self.subTest(needle=needle, stamp=stamp, bright=bright, reset=reset),
                patch("rogue_bot.adapters.device.phone.time.monotonic", return_value=1.0),
            ):
                self.assertIs(self.cast(phone, 1.0, lambda: False, fishing.casting_scale), sent)
                self.assertEqual(phone.adb.call_count, int(sent))

    def test_cast_rejects_the_marginal_pass_that_scored_good(self):
        from rogue_bot.domain.fishing import cast_on_target

        # A recorded pass reached the old 6 px margin before the tap was sent.
        previous = dict(target=216, needle=95)
        latest = dict(target=216, needle=173)
        self.assertFalse(cast_on_target(previous, latest, 0.227979, 0.019988, 0.122951))
        self.assertFalse(cast_on_target(previous, latest, 0.227979, 0.021601, 0.122951))
        # A separate trial scored Perfect after the timing correction.
        self.assertTrue(
            cast_on_target(
                dict(target=157, needle=68),
                dict(target=157, needle=117),
                0.149891,
                0.027276,
                0.099562,
            )
        )

    def test_slow_stream_skips_aligned_pass_then_recovers_without_extra_tap(self):
        from rogue_bot.adapters.device.gestures import send_gesture
        from rogue_bot.application.commands import Cast, Sent

        phone = Phone.__new__(Phone)
        phone._reset_cast_timing()
        phone.verify = Mock()
        phone.adb = Mock()
        phone.cast_latency = 0.080
        phone.frame_metrics = {"focus": 0.030}
        frames = FrameBuffer("grpc-mmap")
        phone.source = Mock(frames=frames)
        clock = Clock(1)

        def pass_at(now, gaps):
            clock.now = now
            original = fishing_scale(139)
            frames.publish(original, now - 0.2)
            phone.last = frames.latest
            for gap in gaps:
                frames.publish(original, now - gap)
            frames.publish(fishing_scale(198), now - 0.02)
            return send_gesture(phone, Cast(REEL, now), lambda: False)

        with patch("time.monotonic", clock):
            missed = pass_at(1, [0.18, 0.16, 0.14, 0.12, 0.10, 0.08])
            self.assertIs(missed, NotSent.MISSED_CAST)
            self.assertEqual(phone.frame_metrics["cast"]["skip"], "frame_gap")
            phone.adb.assert_not_called()
            self.assertEqual(
                pass_at(2, [0.18, 0.16, 0.14, 0.12, 0.10, 0.08, 0.06, 0.04]), Sent()
            )
        phone.adb.assert_called_once()

    def test_cast_confidence_uses_live_frame_cadence_and_focus_cost(self):
        from rogue_bot.domain.fishing import sweep_issue

        steady = [i / 60 for i in range(20)]
        self.assertIsNone(sweep_issue(steady, 0.016, 0.032, 0.031))
        self.assertEqual(sweep_issue(steady, 0.045, 0.032, 0.031), "old_frame")
        self.assertEqual(sweep_issue(steady, 0.016, 0.090, 0.031), "slow_focus")
        self.assertEqual(sweep_issue(steady[:2], 0.016, 0.032, 0.031), "warming_up")
        self.assertIsNone(sweep_issue([i / 30 for i in range(20)], 0.04, 0.032, 0.031))

    def test_stop_measurement_uses_first_stationary_frame_in_either_direction(self):
        from rogue_bot.domain.fishing import needle_stop

        for direction in (1, -1):
            trace = [
                (stamp, 150 + direction * offset)
                for stamp, offset in zip(
                    (0.014, 0.031, 0.048, 0.065, 0.082, 0.099, 0.116),
                    (5, 10, 10, 21, 27, 27, 27),
                )
            ]
            stop = needle_stop(trace, direction)
            assert stop is not None
            self.assertEqual((stop.source, stop.latency), ("stop", 0.082))
            self.assertEqual(stop.position, 150 + direction * 27)
            self.assertIsNone(needle_stop(trace, -direction))

    def test_stop_requires_motion_and_confirmed_end_of_sweep(self):
        from rogue_bot.domain.fishing import needle_stop

        moving = [(0.01, 181), (0.026, 186), (0.042, 191)]
        for trace in (
            [],
            moving,
            [(0.01, 181), (0.03, 181), (0.05, 181)],
            moving + [(0.058, "hidden")],
            moving + [(0.058, None), (0.074, "hidden"), (0.09, "hidden")],
            moving + [(0.14, "hidden"), (0.16, "hidden")],
            moving + [(0.058, 191), (0.074, 191), (0.09, 206)],
        ):
            self.assertIsNone(needle_stop(trace, 1))
        end = needle_stop(moving + [(0.058, "hidden"), (0.074, "hidden")], 1)
        assert end is not None
        self.assertEqual(end.source, "disappearance")
        self.assertIsNone(end.position)
        self.assertAlmostEqual(end.latency, 0.050)

    def test_measured_stops_replace_opening_latency_and_resist_spikes(self):
        from rogue_bot.domain.fishing import CastTiming, NeedleStop

        timing = CastTiming()
        self.assertEqual(timing.estimate(0.129), (0.129, "opening"))
        timing.observe(NeedleStop("disappearance", 0.090))
        self.assertEqual(timing.estimate(0.129), (0.090, "disappearance"))
        for latency in [0.072, 0.071, 0.073, 0.180]:
            timing.observe(NeedleStop("stop", latency, 230))
        self.assertAlmostEqual(timing.estimate(0.129)[0], 0.072)
        self.assertEqual(timing.estimate(0.129)[1], "stop")
        for _ in range(7):
            timing.observe(NeedleStop("stop", 0.106, 231))
        self.assertEqual(timing.estimate(0.070), (0.106, "stop"))

    def test_actual_stop_is_measured_during_adb_and_reused_on_next_aim(self):
        from rogue_bot.adapters.device.gestures import send_gesture
        from rogue_bot.application.commands import Cast, Sent, Tap

        with (
            patch("rogue_bot.adapters.device.phone.adb_executable", return_value="adb"),
            patch("subprocess.check_output", return_value="test"),
        ):
            phone = Phone("grpc")
        frames = FrameBuffer("grpc-mmap")
        phone.source = Mock(frames=frames)
        phone.verify = Mock()
        phone.cast_latency = 0.080
        original = fishing_scale(139)
        frames.publish(original, 0.8)
        phone.last = frames.latest
        for i in range(1, 9):
            frames.publish(original, 0.8 + i * 0.020)
        frames.publish(fishing_scale(198), 0.98)
        clock = Clock(1.0)

        def cast(*args):
            for i, needle in enumerate((208, 214, 219, 225, 225, 225)):
                frames.publish(fishing_scale(needle), 1.010 + i * 0.017)
            clock.advance(0.110)

        phone.adb = cast
        with patch("time.monotonic", clock):
            self.assertEqual(send_gesture(phone, Cast(REEL, 1.0), lambda: False), Sent())
            metrics = phone.frame_metrics["cast"]
            self.assertAlmostEqual(metrics["stop_latency"], 0.061)
            self.assertEqual(metrics["stop_position"], 225)
            self.assertEqual(metrics["stop_source"], "stop")
            self.assertAlmostEqual(metrics["latency"], 0.080)
            phone.last = frames.latest
            aim = fishing_scale(150)
            aim[fishing.REEL_LABEL] = (28, 205, 255)
            phone.adb = lambda *args: frames.publish(aim, 1.239)
            self.assertEqual(send_gesture(phone, Tap("aim", REEL), lambda: False), Sent())
            self.assertAlmostEqual(phone.frame_metrics["aim"]["latency"], 0.129)
            self.assertAlmostEqual(phone.cast_latency, 0.061)
        self.assertFalse(frames._regions)

    def test_panel_reuses_measured_stops_only_on_the_same_device_and_transport(self):
        from rogue_bot.domain.fishing import CastTiming, NeedleStop

        panel = Controller(Path(self.enterContext(tempfile.TemporaryDirectory())))

        def start(serial, transport):
            phone = Mock(
                serial=serial, last=Mock(transport=transport), cast_timing=CastTiming()
            )
            panel._reuse_cast_samples(phone)
            return phone.cast_timing

        first = start("device", "grpc-mmap")
        first.observe(NeedleStop("stop", 0.079, 223))
        second = start("device", "grpc-mmap")
        self.assertEqual(second.estimate(0.126), (0.079, "stop"))
        self.assertFalse(start("device", "grpc-rgb").recent)
        self.assertFalse(start("other", "grpc-mmap").recent)

    def test_bad_feedback_after_tap_never_retries_or_replaces_stop_history(self):
        from rogue_bot.adapters.device.gestures import send_gesture
        from rogue_bot.application.commands import Cast, Sent
        from rogue_bot.domain.fishing import NeedleStop

        for reason in ("stream_change", "cancelled", "unconfirmed"):
            phone = Phone.__new__(Phone)
            phone._reset_cast_timing()
            phone.cast_timing.observe(NeedleStop("stop", 0.080, 230))
            phone.cast_latency = 0.080
            phone.cast_source = "stop"
            phone.frame_metrics = {}
            phone.verify = Mock()
            frames = FrameBuffer("grpc-mmap")
            phone.source = Mock(frames=frames)
            frames.publish(fishing_scale(139), 0.8)
            phone.last = frames.latest
            for i in range(1, 10):
                frames.publish(fishing_scale(139 + round(i * 59 / 9)), 0.8 + i * 0.020)
            clock = Clock(1)

            def dispatch(*args):
                for i, needle in enumerate((208, 214, 219, 225, 225, 225)):
                    if reason == "stream_change" and i == 3:
                        frames.reset(overwritten=True)
                    if reason == "unconfirmed":
                        needle = 208 + i * 5
                    frames.publish(fishing_scale(needle), 1.010 + i * 0.017)
                clock.advance(0.210)

            def cancelled():
                return reason == "cancelled" and clock.now > 1

            phone.adb = Mock(side_effect=dispatch)
            with self.subTest(reason=reason), patch("time.monotonic", clock):
                self.assertEqual(send_gesture(phone, Cast(REEL, 1.0), cancelled), Sent())
                phone.adb.assert_called_once()
                self.assertEqual(phone.frame_metrics["cast"]["stop_rejected"], reason)
                self.assertEqual(len(phone.cast_timing.recent), 1)
                self.assertFalse(frames._regions)

    def test_cast_retimes_both_directions_and_checks_again_after_sleep(self):
        for direction, drift, pause in (
            (1, 0, False),
            (-1, 0, False),
            (1, 8, False),
            (1, 0, True),
        ):
            clock = Clock(0.88)
            phone = Phone.__new__(Phone)
            phone._reset_cast_timing()
            phone.mode = "grpc"
            phone.cast_latency = 0.100
            phone.frame_metrics = {"focus": 0.040}
            phone.adb = Mock()
            frames = FrameBuffer()
            phone.source = Mock(frames=frames)
            target = 160

            def scale(distance):
                return dict(needle=target - direction * distance, target=target)

            frames.publish(scale(111), 0.750)
            phone.last = frames.latest

            def focus():
                clock.advance(0.040)
                for i in range(1, 10):
                    frames.publish(scale(111 - i * 6), 0.750 + i * 0.019)
                frames.publish(scale(47), 0.940)

            phone.verify = focus

            def sleep(seconds):
                clock.advance(seconds)
                if clock.now >= 0.963:
                    frames.publish(scale(40 - drift), 0.963)

            with (
                self.subTest(direction=direction, drift=drift, pause=pause),
                patch("time.monotonic", clock),
                patch("time.sleep", sleep),
            ):
                sent = self.cast(phone, 1.0, lambda: pause and clock.now > 0.975, lambda d: d)
            self.assertEqual(sent, not drift and not pause)
            self.assertEqual(phone.adb.call_count, int(sent))
            self.assertAlmostEqual(clock.now, 0.981, places=3)

    def test_aim_measures_feedback_from_dispatch_to_video_timestamp(self):
        from rogue_bot.adapters.device.gestures import send_gesture
        from rogue_bot.application.commands import Sent, Tap

        phone = Phone.__new__(Phone)
        phone._reset_cast_timing()
        phone.mode = "grpc"
        phone.frame_metrics = {}
        phone.verify = Mock()
        lake = np.zeros((2772, 1272, 3), np.uint8)
        aim = lake.copy()
        aim[2200:2360, 580:690] = (28, 205, 255)
        lake[2200:2360, 580:690] = (28, 205, 255)
        lake[2210:2240, 580:690] = 0
        for stamp, generation, latency in [
            (1.072, 1, 0.072),
            (1.134, 1, 0.134),
            (1.225, 1, None),
            (1.1, 2, None),
        ]:
            frames = FrameBuffer()
            phone.source = Mock(frames=frames)
            frames.publish(lake, 0.95)
            phone.last = frames.latest

            def dispatch(*args):
                frames.publish(aim, 0.995)
                frames.publish(lake, 1.042)
                if generation == 2:
                    frames.reset()
                frames.publish(aim, stamp)
                frames.publish(aim, stamp + 0.030)

            phone.adb = dispatch
            with patch("time.monotonic", return_value=1.0):
                self.assertEqual(send_gesture(phone, Tap("aim", REEL), lambda: False), Sent())
            if latency is None:
                self.assertIsNone(phone.cast_latency)
            else:
                assert phone.cast_latency is not None
                self.assertAlmostEqual(phone.cast_latency, latency)

    def test_aim_cancelled_before_input_clears_previous_measurement(self):
        phone = Phone.__new__(Phone)
        phone.cast_latency = 0.09
        phone.verify = Mock()
        phone.adb = Mock()
        frames = FrameBuffer()
        phone.source = Mock(frames=frames)
        frames.publish(fishing_scale(139), time.monotonic())
        phone.last = frames.latest
        self.assertFalse(phone.aim(REEL, fishing.REEL_LABEL, fishing.aim_started, lambda: True))
        phone.adb.assert_not_called()
        self.assertIsNone(phone.cast_latency)

    def test_verifier_applies_current_latency_once_from_frame_time(self):
        from rogue_bot.application.actions import ActionVerifier, Verified
        from rogue_bot.application.context import GameContext

        verifier = ActionVerifier(
            GameContext(activity=Series(None, mode="fishing", phase="aiming"))
        )
        first = dict(screen="aim", target=231, needle=88)
        latest = dict(first, needle=121)
        for latency in (0.072, 0.134, None):
            phone = simulated_phone(mode="grpc", cast_latency=latency)
            phone.last = VideoFrame(fishing_scale(88), 1, 1.0, 0)

            def read():
                phone.last = VideoFrame(fishing_scale(121), 2, 1.1, 0)
                return phone.last.image

            phone.frame.side_effect = read
            with patch.object(fishing, "detect", return_value=latest):
                if latency is None:
                    with self.assertRaisesRegex(RuntimeError, "measure the reel response"):
                        verifier.verify(phone, None, first, REEL)
                else:
                    result = verifier.verify(phone, None, first, REEL)
                    self.assertEqual(result, Verified(cast_at=1.1 + (110 / 330 - latency)))

    def test_grade_checks_shifted_dialog_and_header_positions(self):
        for y, text in ((191, "Perfect!"), (173, "Good!"), (156, "Perfect!")):
            with patch.object(
                fishing,
                "read",
                side_effect=lambda f, box, *args, **kw: text if box[1] == y else "",
            ):
                self.assertEqual(fishing.grade(None), text.rstrip("!"))

    def test_resume_cannot_enable_codex(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "sample"
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        with closing(Run(folder, False, phone=Mock(), mode="fishing")) as run:
            run.db.execute("INSERT INTO log VALUES (0,NULL,'{}','cast',0)")
            run.db.commit()
        controller = Controller(root)
        with patch("rogue_bot.application.controller.Thread"):
            controller.resume("sample", local_only=False)
        if controller.options is None:
            self.fail("Resume did not set launch options")
        self.assertTrue(controller.options.local_only)

    def test_only_local_streaming_capture(self):
        with self.assertRaises(ValueError):
            Options(mode="fishing", join=True)
        with self.assertRaises(ValueError):
            Options(mode="fishing", local_only=False)
        with self.assertRaisesRegex(RuntimeError, "scrcpy"):
            create_run(None, Options(mode="fishing"), Mock(mode="adb"), None, resume=False)
        for mode in ("scrcpy", "grpc", "grpc-rgb"):
            with self.subTest(mode=mode), patch.object(fishing, "detect", return_value=None):
                phone = Mock(mode=mode)
                with self.assertRaisesRegex(RuntimeError, "Open Fishing Journey"):
                    create_run(None, Options(mode="fishing"), phone, None, resume=False)
                phone.frame.assert_called_once()

    def test_bait_limit_is_optional_and_only_for_fishing(self):
        self.assertIsNone(Options(mode="fishing").bait_limit)
        for value in (0, -1, 1000, True, 1.5, "10"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Options.model_validate(dict(mode="fishing", bait_limit=value))
        with self.assertRaises(ValueError):
            Options(mode="adventure", bait_limit=10)

    def test_resume_at_bait_limit_cannot_spend_another_bait(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "sample"
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        options = Options(mode="fishing", bait_limit=1)
        phone = simulated_phone(mode="grpc")
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        with closing(Run(folder, options=options, phone=phone)) as run, run.db:
            run.db.executemany(
                "INSERT INTO log VALUES (0,NULL,'{}',?,1)",
                [("aim",), ("cast",), ("escaped",)],
            )
        saved = saved_options(folder)
        self.assertEqual(saved, options)
        with self.assertRaises(ValueError):
            Run(folder, options=Options(mode="fishing"), phone=phone)
        with closing(Run(folder, options=saved, phone=phone)) as run:
            lake = dict(screen="lake", cost=1, bait=9)
            hub = dict(screen="fishing_event", bait=9)
            self.assertEqual(
                plan(dict(hub, bait=0, tasks=True), run.series, set(), None)[0], "done"
            )
            with patch.object(fishing, "detect", side_effect=[lake, lake, hub, hub]):
                run.clock = Mock(side_effect=iter(range(100)))
                run.play()
            self.assertEqual(run.series.phase, "done")
        phone.cast.assert_not_called()
        self.assertEqual(recent(folder)["stats"]["limit"], 1)
        self.assertEqual(replay(folder)["matched"], 2)

    def test_simulated_two_casts_one_miss_and_a_cancelled_input(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "sample"
        self.enterContext(patch("rogue_bot.application.session.data_dir", return_value=root))
        phone = simulated_phone(mode="scrcpy")
        blank = np.zeros((2772, 1272, 3), np.uint8)

        def frame():
            phone.last = VideoFrame(blank, 0, phone.last.timestamp + 0.1, 0)
            return blank

        phone.last = VideoFrame(blank, 0, 0, 0)
        phone.frame.side_effect = frame
        phone.cast.side_effect = [False, True, True]
        phone.cast_latency = 0.085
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

    def test_reel_tracks_a_fresh_sample_after_a_brief_mmap_overwrite_only(self):
        for overwritten, gap, expected in (
            (True, 0.035, 3),
            (False, 0.035, 1),
            (True, 0.12, 1),
        ):
            clock = Clock(1)
            frames = FrameBuffer("grpc-mmap")
            frames.publish(("green", 34), clock())
            generation = frames.generation
            updates = iter([(0.015, 34), (gap, 38), (0.017, 87)])

            def update(after, timeout):
                dt, tension = next(updates)
                clock.advance(dt)
                if tension == 38:
                    frames.reset(overwritten=overwritten)
                frames.publish(("red", tension), clock())
                return frames.latest

            with (
                self.subTest(overwritten=overwritten, gap=gap),
                patch.object(frames, "wait_update", side_effect=update),
                patch("time.monotonic", clock),
            ):
                samples = Phone._watch_line(
                    frames, generation, clock(), {}, lambda x: x, lambda: False
                )
                self.assertEqual(len(samples), expected)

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
