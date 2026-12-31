import gzip
import unittest
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.phone import Phone


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.phone = Phone.__new__(Phone)
        self.phone.compress = True
        self.verify = self.enterContext(patch.object(self.phone, "verify"))
        self.adb = self.enterContext(patch.object(self.phone, "adb"))

    def test_lossless(self):
        raw = bytes(1272 * 2772 * 4 + 16)
        self.adb.return_value = gzip.compress(raw, 1)
        self.assertEqual(self.phone.raw_capture(), raw)
        self.adb.assert_called_once_with("exec-out", "screencap | gzip -1")

    def test_truncated_or_unsupported(self):
        for data in (b"not found", gzip.compress(b"partial"), gzip.compress(b"test")[:-2]):
            self.phone.compress = True
            with patch.object(self.phone, "adb", side_effect=[data, b"raw", b"next"]) as adb:
                self.assertEqual(self.phone.raw_capture(), b"raw")
                self.assertFalse(self.phone.compress)
                self.assertEqual(self.phone.raw_capture(), b"next")
                adb.assert_called_with("exec-out", "screencap")

    def test_stale_automated_tap_is_cancelled_before_adb(self):
        from rogue_bot.adapters.device.capture import FrameBuffer

        self.phone.mode = "grpc"
        self.phone.source = Mock(frames=FrameBuffer())
        self.phone.last = None
        self.assertFalse(self.phone.tap((156, 348), False, cancelled=lambda: False))
        self.adb.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.phone.tap((156, 348), False)

    def test_focus_deadline_and_frame_metrics(self):
        phone = self.phone
        phone.mode = "grpc"
        phone.source = Mock()
        phone.source.frames.read.return_value.transport = "grpc-mmap"
        phone.source.frames.read.return_value.timestamp = 0.480
        phone.after_input = 0
        for elapsed in (0.499, 0.5, 0.501):
            self.verify.reset_mock()
            with patch("time.monotonic", side_effect=[0, 0.01, elapsed, elapsed + 0.02]):
                phone.frame()
            self.assertEqual(self.verify.call_count, 1 + (elapsed > 0.5))
            self.assertEqual("refocus" in phone.frame_metrics, elapsed > 0.5)
            self.assertAlmostEqual(phone.frame_metrics["frame_wait"], elapsed - 0.01)
            self.assertEqual(phone.frame_metrics["transport"], "grpc-mmap")
            self.assertAlmostEqual(phone.frame_metrics["frame_age"], elapsed - 0.480)
        self.verify.side_effect = [None, RuntimeError("foreground")]
        with (
            patch("time.monotonic", side_effect=[0, 0.01, 0.501]),
            self.assertRaises(RuntimeError),
        ):
            phone.frame()
        self.adb.assert_not_called()

    def test_focus_lost(self):
        self.verify.side_effect = RuntimeError("foreground")
        with self.assertRaises(RuntimeError):
            self.phone.frame()
        self.adb.assert_not_called()
