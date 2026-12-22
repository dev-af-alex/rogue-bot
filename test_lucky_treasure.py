import unittest
from unittest.mock import Mock, patch

import numpy as np

import vision
from bot import Run, Series, plan
from capture import VideoFrame
from phone import Phone


class LuckyTreasureTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.frame[1080, [204, 1080]] = [0, 166, 217]
        self.claim = dict(screen="dismiss", reason="tap anywhere to claim", gained=None)

    def test_ribbon_and_footer_wake_ocr_but_do_not_authorize_tap(self):
        self.assertFalse(vision.claim_visible(self.frame))
        self.frame[2520:2610, 360:820] = 255
        self.assertTrue(vision.claim_visible(self.frame))
        with patch("vision.read", return_value="Buy"):
            self.assertIsNone(vision.claim_reward(self.frame))
        with patch(
            "vision.read", side_effect=["Tap anywhere to claim", "You Received", "", ""]
        ):
            self.assertEqual(vision.local(self.frame), self.claim)
        self.assertEqual(
            plan(self.claim, Series(1), set(), self.frame), ("dismiss", (159, 540))
        )

    def test_recheck_before_claiming(self):
        run = Run.__new__(Run)
        run.phone = Mock()
        with patch("vision.claim_reward", side_effect=[None, self.claim]):
            self.assertTrue(run.stale(None, self.claim, (159, 540)))
            self.assertFalse(run.stale(None, self.claim, (159, 540)))

    def test_wait_interruptible_and_never_taps(self):
        p = Phone.__new__(Phone)
        p.before_input = VideoFrame(self.frame, 0, 0, 1)
        p.after_input = 0.15
        p.source = Mock()
        p.adb = Mock()
        p.source.frames.wait_update.side_effect = [
            VideoFrame(self.frame, 1, 1, 1),
            VideoFrame(self.frame, 2, 2, 1),
        ]
        p.wait_for_signal(Mock(side_effect=[False, True]), lambda: False, 9)
        self.assertEqual(p.source.frames.wait_update.call_count, 2)
        p.before_input = VideoFrame(self.frame, 0, 0, 1)
        p.wait_for_signal(Mock(), lambda: True, 9)
        self.assertEqual(p.source.frames.wait_update.call_count, 2)
        p.adb.assert_not_called()
