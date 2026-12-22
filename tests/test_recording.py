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
        self.assertTrue(np.array_equal(cv2.imread(str(current)), self.img))

    def test_settings_validation(self):
        for opts in (
            dict(frames="bad"),
            dict(context_seconds=0),
            dict(context_seconds=61),
        ):
            with self.assertRaises(ValidationError):
                Options(mode="elite", **opts)

    def test_dashboard_remembers_retention_on_resume(self):
        from rogue_bot.application.controller import Controller, saved_options

        c = Controller(self.root)
        with (
            patch("rogue_bot.application.controller.Thread"),
            patch("rogue_bot.application.session.lock_phone"),
            patch("rogue_bot.application.session.entry_screen", return_value=None),
        ):
            c.start(Options(mode="elite", join=True, frames="context", context_seconds=18))
            with self.assertRaisesRegex(RuntimeError, "test failure"):
                run = Run(c.folder, False, join=True, mode="elite", phone=Mock())
                try:
                    run._play = Mock(side_effect=RuntimeError("test failure"))
                    run.play()
                finally:
                    run.close()
            self.assertEqual(saved_options(c.folder).context_seconds, 18)
            c.status = "error"
            c.start(None, resume_id=c.folder.name, frames="decisions")
            self.assertEqual(saved_options(c.folder).frames, "decisions")
            self.assertTrue(c.options.local_only)
