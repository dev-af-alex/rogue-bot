import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np
from pydantic import ValidationError

from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Options
from tests.support import make_session


class RecordingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = self.enterContext(
            patch("rogue_bot.adapters.storage.recording.time.monotonic", return_value=0)
        )
        self.img = np.zeros((209, 96, 3), np.uint8)

    def send(self, r, t, screen="wait", action=None):
        self.now.return_value = t
        path = self.root / f"{t}.png"
        r.capture(path, self.img)
        r.observe(self.img, {"screen": screen}, action)
        return path

    def test_only_window_and_decisions_survive_failure(self):
        r = Recorder("context", 10)
        before = self.send(r, 0)
        first = self.send(r, 1)
        decision = self.send(r, 4, "shop", "exit")
        last = self.send(r, 11)
        self.assertTrue(decision.is_file())
        self.assertFalse(last.exists())
        r.flush()
        self.assertFalse(before.exists())
        self.assertTrue(first.is_file())
        self.assertTrue(last.is_file())

    def test_levels(self):
        for i, mode in enumerate(("context", "decisions", "all")):
            r = Recorder(mode)
            path = self.send(r, 10 * i + 1)
            self.assertEqual(path.exists(), mode == "all")
            self.assertTrue(self.send(r, 10 * i + 2, "unknown").exists())
            self.assertTrue(self.send(r, 10 * i + 3, "camp", "camp").exists())
            r.flush()
            self.assertEqual(path.exists(), mode != "decisions")

    def test_rejected_shop_observation_records_separate_capture_and_recheck(self):
        import json

        run = make_session(self)
        run.series.phase = "playing"
        offer = dict(
            screen="shop", skills=["", "", ""], balance_label="120", stat="ATK", refresh=False
        )
        frame = np.zeros((2772, 1272, 3), np.uint8)

        def capture():
            run.phone.frame_metrics = dict(transport="grpc-mmap", focus=0.01, frame_wait=0.02)
            return frame

        run.phone.frame.side_effect = capture
        with (
            patch("rogue_bot.application.recognition.local", return_value=offer),
            patch(
                "rogue_bot.adapters.vision.verification.local",
                return_value=dict(offer, balance_label="110"),
            ),
        ):
            run.step()
        raw, action, payload = run.db.execute(
            "SELECT view,action,metrics FROM log JOIN step_details USING(frame)"
        ).fetchone()
        self.assertEqual(json.loads(raw), {"stale": offer})
        self.assertIsNone(action)
        metrics = json.loads(payload)
        self.assertEqual(metrics["shop_rejection"], "balance")
        self.assertTrue(callable(run.watch))
        self.assertIn("recheck", metrics)
        self.assertIn("local", metrics)
        self.assertNotIn("entry_screen", metrics)
        for stage in ("capture", "verification"):
            self.assertEqual(metrics[stage], [run.phone.frame_metrics])
        run.phone.tap.assert_not_called()

    def test_slow_worker_owns_one_copy_and_keeps_decisions_synchronous(self):
        from threading import Event

        started, release = Event(), Event()
        r = Recorder()
        self.addCleanup(r.close)
        original = cv2.imencode

        def wait_for_release(*args):
            started.set()
            if not release.wait(2):
                raise TimeoutError("encoding blocked the game loop")
            return original(*args)

        with patch.object(cv2, "imencode", side_effect=wait_for_release):
            try:
                first = self.send(r, 0)
                self.assertTrue(started.wait(1))
                self.img.fill(255)
                decision = self.root / "decision.png"
                r.capture(decision, self.img)
                r.keep()
                self.assertTrue(decision.is_file())
                self.assertFalse(first.exists())
            finally:
                release.set()
            r.flush()
        first_frame = cv2.imread(str(first))
        if first_frame is None:
            self.fail(f"Cannot read recorded frame {first}")
        self.assertFalse(first_frame.any())
        self.assertEqual(r.pending_bytes, 0)

    def test_previous_encode_failure_cannot_leave_an_unconfirmed_tap(self):
        run = make_session(self)
        run.series.phase = "playing"
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        run.stale = Mock(return_value=False)
        with (
            patch.object(cv2, "imencode", return_value=(False, None)),
            patch.object(
                run, "recognize", side_effect=[{"screen": "wait"}, {"screen": "camp"}]
            ),
        ):
            run.step()
            with self.assertRaisesRegex(OSError, "encode"):
                run.step()
        run.phone.tap.assert_not_called()
        self.assertEqual(run.db.execute("SELECT COUNT(*) FROM inputs").fetchone()[0], 0)

    def test_worker_failure_is_reported_and_raw_context_is_recoverable(self):
        r = Recorder()
        self.addCleanup(r.close)
        with patch.object(cv2, "imencode", return_value=(False, None)):
            path = self.send(r, 0)
            with self.assertRaisesRegex(OSError, "encode"):
                r.drain()
        r.flush()
        np.testing.assert_array_equal(cv2.imread(str(path)), self.img)

    def test_byte_budget_evicts_oldest_and_close_joins_worker(self):
        r = Recorder()
        first = self.send(r, 0)
        r.drain()
        with patch("rogue_bot.adapters.storage.recording.MAX_CONTEXT_BYTES", r.pending_bytes):
            second = self.send(r, 1)
            r.flush()
        self.assertFalse(first.exists())
        self.assertTrue(second.is_file())
        self.send(r, 2)
        r.close()
        self.assertIsNone(r.encoder)
        self.assertIsNone(r.encoding)
        self.assertFalse(r.pending)

    def test_slow_encoding_expiration_and_retry_after_failed_flush(self):
        r = Recorder(seconds=2)
        encode = cv2.imencode

        def delayed(*args):
            self.now.return_value += 0.25
            return encode(*args)

        with patch.object(cv2, "imencode", side_effect=delayed):
            expired = self.send(r, 0)
            r.drain()
            first = self.send(r, 1)
            r.drain()
            last = self.send(r, 2.5)
            r.drain()
            decision = self.send(r, 3, "shop", "exit")
        pending = sum(data.nbytes for _, _, data in r.pending)
        self.assertTrue(decision.exists())
        self.assertEqual([path for _, path, _ in r.pending], [first, last])
        write = Path.write_bytes

        def fail_second(path, data):
            if path == last:
                raise OSError("disk full")
            return write(path, data)

        with patch.object(Path, "write_bytes", fail_second), self.assertRaises(OSError):
            r.flush()
        self.assertEqual([path for _, path, _ in r.pending], [last])
        self.assertEqual(first.stat().st_size + r.pending[0][2].nbytes, pending)
        r.flush()
        self.assertTrue(last.exists())
        self.assertFalse(expired.exists())
        self.assertFalse(r.pending)

    def test_still_screen_saves_context_and_movement_clears_warning(self):
        r = Recorder()
        self.send(r, 0)
        early = self.send(r, 5)
        self.send(r, 15)
        self.assertEqual(r.snapshot()["warning"], "static")
        self.assertTrue(early.exists())
        self.img.fill(255)
        self.send(r, 16)
        self.assertIsNone(r.snapshot()["warning"])
        self.now.return_value = 31
        self.assertEqual(r.snapshot()["warning"], "heartbeat")
        r.reset()
        self.assertIsNone(r.snapshot()["warning"])

    def test_recorder_accepts_an_independent_progress_clock(self):
        from tests.support import Clock

        clock = Clock()
        recorder = Recorder(clock=clock)
        self.addCleanup(recorder.close)
        clock.advance(15)
        self.assertEqual(recorder.snapshot()["warning"], "heartbeat")
        recorder.update("codex")
        self.assertIsNone(recorder.snapshot()["warning"])

    def test_motion_without_actions_and_animation_sampling(self):
        r = Recorder()
        for t in range(90):
            self.img.fill(t * 2)
            self.send(r, t)
            self.assertIsNone(r.snapshot()["warning"])
        r.animation(self.root, self.img)
        r.animation(self.root, self.img)
        self.assertEqual(len(r.pending), 14)
        self.assertFalse(list(self.root.glob("*.png")))
        r.flush()
        self.assertEqual(len(list(self.root.glob("*.png"))), 14)

    def test_error_during_step_saves_last_frame(self):
        run = make_session(self)
        run.recorder = Recorder()
        pending = self.send(run.recorder, 0)
        current = self.root / "current.png"
        run.recorder.capture(current, self.img)
        run._play = Mock(side_effect=RuntimeError("test"))
        with self.assertRaisesRegex(RuntimeError, "test"):
            run.play()
        self.assertTrue(pending.exists())
        np.testing.assert_array_equal(cv2.imread(str(current)), self.img)

    def test_settings_validation(self):
        for opts in (
            dict(frames="bad"),
            dict(context_seconds=0),
            dict(context_seconds=61),
        ):
            with self.subTest(options=opts), self.assertRaises(ValidationError):
                Options.model_validate({"mode": "elite", **opts})

    def test_dashboard_remembers_retention_on_resume(self):
        from rogue_bot.adapters.storage.history import saved_options
        from rogue_bot.application.controller import Controller

        control = Controller(self.root)

        def wait_for_failure():
            if control.thread is None:
                self.fail("Controller did not start a worker")
            control.thread.join(3)
            self.assertEqual(control.status, "error")

        with (
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.entry_screen", return_value=None),
            patch("rogue_bot.application.controller.data_dir", return_value=self.root),
            patch("rogue_bot.application.session.data_dir", return_value=self.root),
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            patch.object(Run, "_play", side_effect=RuntimeError("test failure")),
        ):
            control.start(
                Options(mode="elite", join=True, frames="context", context_seconds=18)
            )
            wait_for_failure()
            if control.folder is None:
                self.fail("Failed run did not retain its folder")
            self.assertEqual(saved_options(control.folder).context_seconds, 18)
            control.resume(control.folder.name, frames="decisions")
            wait_for_failure()
            self.assertEqual(saved_options(control.folder).frames, "decisions")
            if control.options is None:
                self.fail("Resumed run did not retain its options")
            self.assertTrue(control.options.local_only)
