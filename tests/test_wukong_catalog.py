import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import VideoFrame
from rogue_bot.adapters.device.drag import Drag
from rogue_bot.adapters.dodge import features
from rogue_bot.adapters.storage.time_attack import TrainingLog
from rogue_bot.adapters.storage.volleys import frame_from_sample, segments
from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.application.device_errors import InputNotStarted
from rogue_bot.application.time_attack import play
from rogue_bot.domain.time_attack import Arena, Motion, Track
from tools.catalog_wukong import attempt, catalog


class RecordingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.frame = np.zeros((693, 318, 3), dtype=np.uint8)

    def command_log(self, *, skip=None, abrupt=False):
        with closing(TrainingLog(self.root)) as log:
            at = log.start - 0.1
            arena = Arena((159, 525))
            step = Motion().plan(arena, (), (), at, at + 0.01)
            point = (159, 580)
            log.begin_command()
            log.contact(point, 512, at + 0.02)
            if abrupt:
                return log.directory
            if skip == "cancelled":
                log.contact(point, 0, at + 0.03)
            elif skip == "TransportInterrupted":
                log.contact(point, 512, at + 0.03, error="UNAVAILABLE")
            log.sample(
                self.frame,
                at,
                arena,
                (),
                (),
                step.path[0],
                skip is None,
                video=VideoFrame(self.frame, 1, at, 1),
                recognized=at + 0.005,
                planning=at + 0.01,
                decided=at + 0.015,
                decision=step,
                contact=None if skip in ("cancelled", "unchanged") else point,
                skip_reason=skip,
            )
            if skip in (None, "TransportInterrupted"):
                log.contact(point, 0, monotonic())
        return log.directory

    def test_sent_touch_requires_command_id(self):
        log = self.command_log()
        source = log / "samples.jsonl"
        rows = list(map(json.loads, source.read_text().splitlines()))
        rows[0]["command_id"] = None
        source.write_text("".join(json.dumps(row) + "\n" for row in rows))
        self.assertIn("contact_id", attempt(log)["issues"])

    def test_motion_timestamp_used_after_contact_is_recorded(self):
        phone = Mock()

        def frame():
            phone.last = VideoFrame(self.frame, phone.frame.call_count, monotonic(), 1)
            return self.frame

        phone.frame.side_effect = frame
        phone._guard_input_frame.side_effect = lambda: (None, phone.last)
        with (
            closing(TrainingLog(self.root)) as log,
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", return_value=Arena((159, 600))),
            patch.object(Motion, "sent", autospec=True) as sent,
        ):
            drag = Drag(
                phone, lambda point, pressure: log.contact(point, pressure, monotonic())
            )
            play(phone, lambda: sent.called, drag=drag, training=log)
        events = list(
            map(json.loads, (log.directory / "samples.jsonl").read_text().splitlines())
        )
        contact, flight, release = events[-3:]
        self.assertEqual(flight["motion_at"], sent.call_args.args[-1] - log.start)
        self.assertGreaterEqual(flight["motion_at"], contact["finished"])
        self.assertLessEqual(flight["motion_at"], flight["elapsed"])
        self.assertFalse(release["pressure"])
        self.assertEqual(attempt(log.directory)["issues"], {})

    def test_press_without_flight_is_incomplete(self):
        log = self.command_log(abrupt=True)
        self.assertIn("missing_flight", attempt(log)["issues"])

    def test_unchanged_cannot_hide_a_successful_press(self):
        log = self.command_log(skip="unchanged")
        self.assertIn("contact_mismatch", attempt(log)["issues"])

    def test_cancelled_move_failed_rpc_and_external_release(self):
        for skip in ("cancelled", "TransportInterrupted", None):
            with self.subTest(skip=skip):
                self.assertEqual(attempt(self.command_log(skip=skip))["issues"], {})

    def test_focus_loss_between_down_and_move_releases_outside_command(self):
        phone = Mock()

        def frame():
            phone.last = VideoFrame(self.frame, phone.frame.call_count, monotonic(), 1)
            return self.frame

        phone.frame.side_effect = frame
        phone._verify_input_focus.side_effect = [None, InputNotStarted("foreground")]
        phone._guard_input_frame.side_effect = lambda: (None, phone.last)
        with (
            closing(TrainingLog(self.root)) as log,
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", return_value=Arena((159, 600))),
        ):
            drag = Drag(
                phone, lambda point, pressure: log.contact(point, pressure, monotonic())
            )
            with self.assertRaises(InputNotStarted):
                play(phone, lambda: False, drag=drag, training=log)
            log.event("stop", reason="InputNotStarted")
        self.assertIsNone(drag.point)
        samples = (log.directory / "samples.jsonl").read_text().splitlines()
        warmup, down, flight, up, stop = map(json.loads, samples)
        self.assertEqual(warmup["skip_reason"], "warmup")
        self.assertEqual((down["pressure"], down["command_id"]), (512, 2))
        self.assertFalse(flight["sent"])
        self.assertEqual(flight["skip_reason"], stop["reason"])
        self.assertEqual(flight["contact"], [159, 580])
        self.assertEqual((up["pressure"], up["command_id"]), (0, None))
        self.assertEqual(attempt(log.directory)["issues"], {})

    def test_decision_round_trip_and_first_visible_motion(self):
        observations = []

        def prefer(hero, hazards, warnings, arena):
            observations.append(features(hero, hazards, warnings, version=5, arena=arena))
            return {(24, 0): 1.0, (-24, 0): 0.0}

        with closing(TrainingLog(self.root)) as log:
            at = log.start - 0.2
            arena = Arena(
                (159, 525),
                boss="Bat Queen",
                shots=((183, 525),),
                gems=((151, 538),),
                hp_width=29,
                warnings=((140, 501),),
            )
            tracks = (
                Track(2, (183, 525), 0, 0, at, 4),
                Track(3, (200, 350), 0, 175, at - 0.01, 2),
            )
            motion = Motion(policy=prefer, neural_boss=True)
            decision = motion.plan(arena, tracks, (), at, at + 0.01)
            self.assertEqual(decision.path[0], (-24, 0))
            log.begin_command()
            log.contact((130, 580), 512, at + 0.02)
            log.sample(
                self.frame,
                at,
                arena,
                tracks,
                (),
                decision.path[0],
                True,
                video=VideoFrame(self.frame, 3, at, 1),
                recognized=at + 0.005,
                planning=at + 0.01,
                decided=at + 0.015,
                decision=decision,
                contact=(130, 580),
            )
            for i, x in enumerate((159, 150), 1):
                t = at + i * 0.05
                log.begin_command()
                still = Arena((x, 525), hp_width=29)
                step = motion.plan(still, (), (), t, t + 0.01)
                log.sample(
                    self.frame,
                    t,
                    still,
                    (),
                    (),
                    step.path[0],
                    False,
                    video=VideoFrame(self.frame, 3 + i, t, 1),
                    recognized=t + 0.005,
                    planning=t + 0.01,
                    decided=t + 0.015,
                    decision=step,
                    contact=(130, 580),
                    skip_reason="unchanged",
                )
        source = log.directory / "samples.jsonl"
        rows = list(map(json.loads, source.read_text().splitlines()))
        touch, first, second, third = rows
        self.assertEqual(attempt(log.directory)["issues"], {})
        self.assertEqual(first["guard"], "collision")
        self.assertEqual(first["proposed"], [24, 0])
        self.assertEqual(first["chosen"], [-24, 0])
        self.assertEqual(first["command_id"], touch["command_id"])
        self.assertEqual(second["responses"], [])
        (response,) = third["responses"]
        self.assertEqual(response["command_id"], touch["command_id"])
        self.assertAlmostEqual(response["delay_ms"], 80, places=3)
        self.assertAlmostEqual(response["uncertainty_ms"], 50, places=3)
        self.assertEqual(response["displacement"], [-9, 0])
        frame = frame_from_sample(first)
        self.assertEqual(frame.arena, arena)
        replay = motion.plan(
            frame.arena, frame.shots, frame.enemies, frame.capture, first["planning"]
        )
        self.assertEqual(replay, decision)
        for before, after in zip(*observations, strict=True):
            np.testing.assert_array_equal(before, after)
        first.update(guard="swipe", nominal=[24, 0])
        second["guard"] = "exit_veto"
        source.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(attempt(log.directory)["issues"], {})
        first["nominal"] = first["chosen"]
        source.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertIn("guard", attempt(log.directory)["issues"])
        first.update(guard="collision", nominal=first["chosen"])
        first["mask"][0] = False
        second["sequence"] = first["sequence"]
        second["delta"] = [-900, 0]
        third["hero"] = [1, -1]
        source.write_text("".join(json.dumps(r) + "\n" for r in rows) + '{"event":')
        self.assertEqual(
            set(attempt(log.directory)["issues"]),
            {"coordinates", "delta", "mask", "duplicate_or_reversed_sequence", "truncated"},
        )

    def test_generations_and_stale_does_not_send(self):
        phone = Mock()

        def frame():
            n = phone.frame.call_count
            phone.last = VideoFrame(self.frame, n, monotonic() - 1, 1 if n < 5 else 2)
            return self.frame

        phone.frame.side_effect = frame
        phone._guard_input_frame.side_effect = lambda: (None, phone.last)
        send = Mock()
        with (
            closing(TrainingLog(self.root)) as log,
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", return_value=Arena((159, 525))),
        ):
            play(
                phone, lambda: phone.frame.call_count >= 6, drag=Drag(phone, send), training=log
            )
        send.assert_not_called()
        frames = list(segments(log.directory))
        self.assertEqual([len(s) for s in frames], [2, 2])
        for (warmup, stale), reason in zip(frames, ("stale_frame", "cancelled"), strict=True):
            self.assertEqual(warmup["skip_reason"], "warmup")
            self.assertEqual(stale["skip_reason"], reason)
            self.assertFalse(stale["sent"])
        self.assertEqual(attempt(log.directory)["issues"], {})

    def test_damage_skill_windows_and_contact_failure(self):
        with closing(TrainingLog(self.root)) as log:
            for i in range(25):
                if i == 17:
                    log.event("skill", name="Max HP", offer=["A", "Max HP", "B"])
                    log.boundary()
                log.sample(
                    self.frame,
                    log.start + i * 0.03,
                    Arena((100, 500), hp_width=33 if i < 6 else 30),
                    (),
                    (),
                    None,
                    False,
                )
            log.begin_command()
            log.contact((111, 580), 512, monotonic(), error="UNAVAILABLE")
        rows = list(map(json.loads, (log.directory / "samples.jsonl").read_text().splitlines()))
        images = {r["frame_id"] for r in rows if r.get("image")}
        self.assertTrue(set(range(2, 24)) <= images)
        self.assertEqual(rows[-1]["error"], "UNAVAILABLE")
        self.assertEqual(rows[-1]["command_id"], 26)
        self.assertIn(
            "logging_ms_p99", json.loads((log.directory / "summary.json").read_text())
        )

    def test_legacy_continuation_duplicates_and_release(self):
        for name in ("attempt-a", "attempt-b"):
            path = self.root / name
            path.mkdir()
            rows = [
                dict(event="continued", previous="attempt-x", elapsed=0),
                dict(
                    event="flight",
                    capture=0.1,
                    elapsed=0.12,
                    boss=None,
                    hero=[100, 500],
                    shots=[],
                    enemies=[],
                    sent=False,
                ),
                dict(event="contact", elapsed=0.13, point=[111, 580], pressure=0),
            ]
            rows.append(dict(rows[1], capture=0.15, elapsed=0.16))
            (path / "samples.jsonl").write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual([len(s) for s in segments(path)], [1, 1])
        for row in catalog(self.root):
            self.assertEqual(row["issues"], {"duplicate_log": 1})
            self.assertEqual(row["previous"], "attempt-x")
            self.assertFalse(row["has_summary"])
            self.assertIsNone(row["metadata"]["weights"])
            self.assertIsNone(row["result"])
