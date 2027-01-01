import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import VideoFrame
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.vision import (
    minigames,
    ocr,
    screens,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.series import Series
from tests.support import make_session


class LuckyTreasureTest(unittest.TestCase):
    def test_wise_monk_requires_matching_spin_prompt(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (98, 59, 221, 86): "Wise Monk",
            (113, 615, 205, 653): "SPIN",
            (53, 502, 265, 530): "Meditate to learn a skill",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view, {"screen": "spin", "game": "wise_monk"})
            series = Series(1, phase="playing")
            self.assertEqual(plan(view, series, set(), frame), ("spin", (159, 634)))
            self.assertFalse(stale(frame, view, (159, 634), series, None))
            labels[113, 615, 205, 653] = "SPIN 10"
            self.assertTrue(stale(frame, view, (159, 634), series, None))
            labels[26, 504, 290, 530] = "Spend 25% HP to meditate again"
            labels.pop((53, 502, 265, 530))
            frame[634 * 4, 43 * 4] = [215, 241, 255]
            frame[635 * 4, 25 * 4] = [69, 38, 50]
            paid = minigames.wise_monk(frame)
            self.assertEqual(paid, {"screen": "dismiss", "game": "wise_monk"})
            self.assertEqual(plan(paid, series, set(), frame), ("dismiss", (44, 634)))
            self.assertTrue(stale(frame, view, (159, 634), series, None))
            frame[634 * 4, 43 * 4] = 0
            self.assertTrue(stale(frame, paid, (44, 634), series, None))

    def test_higher_spin_requires_same_free_spin_prompt(self):
        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.layout import HIGHER

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {(32, 186, 290, 227): "LUCKY TREASURE", (91, 562, 228, 601): "SPIN!"}
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame, layout=HIGHER)
            self.assertEqual(view, {"screen": "spin", "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("spin", (158, 581)))
            self.assertFalse(stale(frame, view, (158, 581), run, None))
            labels[91, 562, 228, 601] = "Buy"
            self.assertTrue(stale(frame, view, (158, 581), run, None))

    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.frame[1080, [204, 1080]] = [0, 166, 217]
        self.claim = dict(screen="dismiss", reason="tap anywhere to claim", gained=None)

    def test_ribbon_and_footer_wake_ocr_but_do_not_authorize_tap(self):
        self.assertFalse(minigames.claim_visible(self.frame))
        self.frame[2520:2610, 360:820] = 255
        self.assertTrue(minigames.claim_visible(self.frame))
        with patch("rogue_bot.adapters.vision.ocr.read", return_value="Buy"):
            self.assertIsNone(minigames.claim_reward(self.frame))
        with patch(
            "rogue_bot.adapters.vision.ocr.read",
            side_effect=["Tap anywhere to claim", "You Received", "", ""],
        ):
            self.assertEqual(screens.local(self.frame), self.claim)
        self.assertEqual(
            plan(self.claim, Series(1), set(), self.frame), ("dismiss", (159, 540))
        )

    def test_higher_reward_ribbon_requires_receipt_and_footer(self):
        self.frame[1080] = 0
        self.frame[252 * 4, [204, 1080]] = [0, 166, 217]
        self.frame[2520:2610, 360:820] = 255
        labels = {
            (59, 626, 262, 662): "Tap anywhere to claim",
            (39, 234, 282, 278): "You Received",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a: labels.get(box, "")):
            self.assertTrue(minigames.claim_visible(self.frame))
            self.assertEqual(screens.local(self.frame), self.claim)
            labels[39, 234, 282, 278] = "Buy"
            self.assertIsNone(minigames.claim_reward(self.frame))
            labels[39, 234, 282, 278] = "You Received"
            del labels[59, 626, 262, 662]
            self.assertIsNone(minigames.claim_reward(self.frame))

    def test_shifted_forgotten_skill_requires_grey_ribbon_and_claim_prompt(self):
        from rogue_bot.adapters.vision.verification import stale

        self.frame[1080] = 0
        self.frame[252 * 4, [204, 1080]] = 90
        self.frame[2520:2610, 360:820] = 255
        labels = {
            (59, 626, 262, 662): "Tap anywhere to claim",
            (39, 234, 282, 278): "You Forgot",
            (45, 275, 275, 298): "Affliction Affection Lv. 2+",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a: labels.get(box, "")):
            view = screens.local(self.frame)
            self.assertEqual(
                view,
                dict(
                    screen="dismiss",
                    reason="tap anywhere to claim",
                    lost="Affliction Affection",
                ),
            )
            series = Series(1, phase="playing")
            point = (159, 540)
            self.assertEqual(plan(view, series, set(), self.frame), ("dismiss", point))
            self.assertFalse(stale(self.frame, view, point, series, None))
            labels[59, 626, 262, 662] = "Buy"
            self.assertTrue(stale(self.frame, view, point, series, None))
            labels[59, 626, 262, 662] = "Tap anywhere to claim"
            self.frame[252 * 4, 204] = 0
            self.assertTrue(stale(self.frame, view, point, series, None))

    def test_recheck_before_claiming(self):
        run = make_session(self)
        run.phone = Mock()
        with patch(
            "rogue_bot.adapters.vision.minigames.claim_reward", side_effect=[None, self.claim]
        ):
            self.assertTrue(run.stale(self.claim, (159, 540)))
            self.assertFalse(run.stale(self.claim, (159, 540)))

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
