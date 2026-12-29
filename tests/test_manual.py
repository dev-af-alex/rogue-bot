import tempfile
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock, patch

from pydantic import ValidationError

from rogue_bot.adapters.device.capture import Source
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.application.controller import Controller, SessionConflict
from rogue_bot.application.manual import Gesture, View
from rogue_bot.bootstrap.config import Options
from tests.test_game_update import SHEET, SHEET_RECORD


class ManualTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch("rogue_bot.application.manual.data_dir", return_value=self.root)
        )
        self.control = Controller(self.root)
        self.control.folder = self.root
        self.view = View()
        self.token = self.view.token
        self.source = self.view.source = Source("emulator-5554", "grpc")
        self.control.attach(self.view)
        self.addCleanup(self.control.detach, self.view)
        self.phone = self.enterContext(patch("rogue_bot.application.manual.Phone")).return_value
        self.phone.serial = self.source.serial
        self.point = {"x": 937, "y": 1777}

    def fresh(self, age=0):
        self.source.frames.publish("pixels", time.monotonic() - age)
        self.view.sent(self.source.frames.latest)
        return Gesture.model_validate(
            {"frame": self.source.frames.sequence, "start": self.point}
        )

    def test_only_parked_worker_allows_input_and_resume_revokes_it(self):
        self.control.status = "running"
        self.control.handover(self.token, True)
        self.assertTrue((self.root / "pause").exists())
        with self.assertRaises(SessionConflict):
            self.control.gesture(self.token, self.fresh())
        parked = Event()
        release = Event()

        def wait(_):
            parked.set()
            release.wait(2)

        self.enterContext(
            patch("rogue_bot.application.controller.time.sleep", side_effect=wait)
        )
        worker = Thread(target=self.control._pause_wait, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(self.control.stop)
        self.addCleanup(release.set)
        self.assertTrue(parked.wait(1))
        self.assertTrue(self.control.snapshot()[0]["manual_ready"])
        g = self.fresh()
        self.control.gesture(self.token, g)
        self.phone.gesture.assert_called_once_with(g.start, None, 250)
        self.control.pause(False)
        release.set()
        with self.assertRaises(SessionConflict):
            self.control.gesture(self.token, self.fresh())
        worker.join(1)
        self.assertFalse(worker.is_alive())

    def test_error_recovery_excludes_other_series_and_disconnect_releases_lock(self):
        self.control.status = "error"
        self.control.handover(self.token, True)
        with self.assertRaises(RuntimeError):
            lock_phone(self.root / "phone.lock")
        with self.assertRaises(SessionConflict):
            self.control.start(Options(mode="adventure"))
        g = self.fresh()
        self.control.gesture(self.token, g)
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, g)
        self.control.detach(self.view)
        with self.assertRaises(SessionConflict):
            self.control.gesture(self.token, self.fresh())
        lock_phone(self.root / "phone.lock").close()

    def test_detach_before_parking_revokes_pending_handover(self):
        self.control.status = "running"
        self.control.handover(self.token, True)
        self.control.detach(self.view)
        self.control.stop()
        self.control._pause_wait()
        self.assertFalse(self.control.snapshot()[0]["manual_ready"])
        with self.assertRaises(SessionConflict):
            self.control.gesture(self.token, self.fresh())
        self.phone.gesture.assert_not_called()

    def test_replacing_view_revokes_old_token_and_releases_idle_lock(self):
        self.control.handover(self.token, True)
        old_frame = self.fresh()
        next_view = View()
        self.control.attach(next_view)
        self.addCleanup(self.control.detach, next_view)
        self.control.detach(self.view)
        with self.assertRaises(SessionConflict):
            self.control.gesture(self.token, old_frame)
        with self.assertRaises(SessionConflict):
            self.control.gesture(next_view.token, old_frame)
        self.assertFalse(self.view.manual)
        self.assertFalse(next_view.manual)
        lock_phone(self.root / "phone.lock").close()
        self.phone.gesture.assert_not_called()

    def test_external_stop_ends_a_confirmed_pause(self):
        self.control.status = "running"
        self.control.handover(self.token, True)
        (self.root / "stop").touch()
        worker = Thread(target=self.control._pause_wait, daemon=True)
        self.addCleanup(self.control.stop)
        worker.start()
        worker.join(0.5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.control.snapshot()[0]["manual_ready"])

    def test_reject_foreign_view_device_focus_and_stale_frames(self):
        with self.assertRaises(SessionConflict):
            self.control.handover("bad", True)
        self.control.handover(self.token, True)
        with self.assertRaises(SessionConflict):
            self.control.gesture("bad", self.fresh())
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh(1))
        g = self.fresh()
        self.source.frames.reset()
        self.fresh()
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, g)
        self.phone.serial = "phone"
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh())
        self.phone.serial = self.source.serial
        self.phone.verify.side_effect = RuntimeError("focus")
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh())
        self.phone.gesture.assert_not_called()

    def test_detached_source_cannot_authorize_a_gesture(self):
        self.control.handover(self.token, True)
        gesture = self.fresh()
        self.view.source = None
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, gesture)
        self.phone.gesture.assert_not_called()

    def test_manual_update_after_error_requires_verified_managed_listing(self):
        device = self.control.device = Mock()
        device.focus.return_value = f"Window{{123 u0 {SHEET}}}"
        device.adb.return_value = SHEET_RECORD
        self.phone.verify.side_effect = RuntimeError("foreground")
        self.control.handover(self.token, True)
        g = self.fresh()
        self.control.gesture(self.token, g)
        self.phone.gesture.assert_called_once_with(g.start, None, 250)
        self.phone.gesture.reset_mock()
        device.adb.return_value = SHEET_RECORD.replace("roguelegend", "other")
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh())
        device.adb.return_value = SHEET_RECORD
        device.matches_avd.return_value = False
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh())
        device.matches_avd.return_value = True
        device.focus.side_effect = [device.focus.return_value, "Window{123 u0 other/Activity}"]
        with self.assertRaises(RuntimeError):
            self.control.gesture(self.token, self.fresh())
        self.phone.gesture.assert_not_called()

    def test_native_swipe_and_strict_bounds(self):
        phone = Mock()
        g = Gesture.model_validate(
            {"frame": 1, "start": self.point, "end": {"x": 30, "y": 0}, "duration": 420}
        )
        Phone.gesture(phone, g.start, g.end, g.duration)
        phone.adb.assert_called_once_with(
            "shell", "input", "swipe", "937", "1777", "30", "0", "420"
        )
        for extra in ({"x": 1272}, {"y": 2772}, {"x": -1}, {"x": "5"}, {"x": True}):
            with self.assertRaises(ValidationError):
                Gesture.model_validate({"frame": 1, "start": self.point | extra})
