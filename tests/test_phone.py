import gzip
import unittest
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.phone import Phone


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.phone = Phone.__new__(Phone)
        self.phone.compress = True
        self.phone.verify = Mock()
        self.phone.adb = Mock()

    def test_lossless(self):
        raw = bytes(1272 * 2772 * 4 + 16)
        self.phone.adb.return_value = gzip.compress(raw, 1)
        self.assertEqual(self.phone.raw_capture(), raw)
        self.phone.adb.assert_called_once_with("exec-out", "screencap | gzip -1")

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
        self.phone.adb.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.phone.tap((156, 348), False)

    def test_focus_lost(self):
        self.phone.verify.side_effect = RuntimeError("foreground")
        with self.assertRaises(RuntimeError):
            self.phone.frame()
        self.phone.adb.assert_not_called()
