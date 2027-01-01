import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import (
    combat,
    ocr,
    pixels,
    screens,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.series import Series
from tests.support import decide, make_session


class GameSpeedTest(unittest.TestCase):
    def test_read_maximum_without_cycling_speed(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        with (
            patch.object(combat, "speed_visible", return_value=True),
            patch.object(
                ocr,
                "read",
                side_effect=lambda _, box, t: (
                    "x4" if box == (42, 648, 66, 667) and t == 150 else "XG"
                ),
            ),
        ):
            self.assertEqual(combat.game_speed(frame), 4)
            self.assertIsNone(combat.speed_control(frame))

    def test_wait_for_speed_transition_without_repeating_a_stuck_button(self):
        run = make_session(self)
        run.clock = Mock(return_value=0.2)
        run.budget.last_action = 0
        run.record = Mock()
        view = {"screen": "speed", "multiplier": 2}
        run.previous = ("speed", None, view)
        self.assertTrue(run.animation_pending(None, view))
        run.clock.return_value = 1
        self.assertFalse(run.animation_pending(None, dict(view, multiplier=3)))
        with self.assertRaises(RuntimeError):
            run.animation_pending(None, view)
        run.phone.tap.assert_not_called()

    def test_raise_only_visible_lower_speeds_and_verify_latest_frame(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.zeros((2772, 1272, 3), np.uint8)
        badge = ocr.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        playing = Series(1, phase="playing")
        for value in (1, 2, 3):
            with patch.object(ocr, "read", return_value=f"x{value}"):
                view = screens.local(frame)
                self.assertEqual(view, {"screen": "speed", "multiplier": value})
                self.assertEqual(plan(view, playing, set(), frame), ("speed", (41, 659)))
                self.assertEqual(plan(view, Series(1), set(), frame), (None, None))
                self.assertFalse(stale(frame, view, (41, 659), playing, None))
        for label in ("x4", "x10", "1", "", "x2.5"):
            with patch.object(ocr, "read", return_value=label):
                self.assertEqual(screens.local(frame), {"screen": "wait"})
                self.assertTrue(stale(frame, view, (41, 659), playing, None))
        self.assertIsNone(decide({"screen": "speed", "multiplier": 4}, set()))
        badge[:] = 0
        with patch.object(ocr, "read", return_value="x3"):
            self.assertTrue(stale(frame, view, (41, 659), playing, None))


class BoardRecognitionTest(unittest.TestCase):
    def test_red_skill_over_die_with_shifted_round_counter(self):
        frame = np.full((2772, 1272, 3), 75, np.uint8)
        badge = ocr.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        die = ocr.crop(frame, (127, 574, 184, 617))
        die[:52] = (30, 60, 240)
        labels = {(76, 38, 242, 58): "Round 2/30", (42, 648, 66, 667): "x4"}
        with patch.object(ocr, "read", side_effect=lambda _, box, *a: labels.get(box, "")):
            self.assertFalse(combat.automatic_play(frame, probe=True))
            self.assertEqual(screens.local(frame), {"screen": "wait"})
            self.assertEqual(combat.combat_position(frame), (2, None))
            labels[76, 38, 242, 58] = "Round 32/30"
            self.assertFalse(combat.automatic_play(frame))
            labels[76, 38, 242, 58] = "Round 2/30"
            die[:] = (30, 60, 240)
            die[:35] = (210, 230, 250)
            self.assertFalse(combat.automatic_play(frame))
            self.assertIsNone(combat.combat_position(frame))

    def test_higher_victory_cancels_when_continue_moves(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (80, 227, 239, 270): "30 Rolls",
            (74, 140, 245, 181): "VIGTORY!",
            (26, 574, 154, 631): "Continue",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view, {"screen": "victory", "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("victory", (92, 598)))
            self.assertFalse(stale(frame, view, (92, 598), run, None))
            labels[26, 574, 154, 631] = "x2"
            labels[99, 565, 219, 604] = "Continue"
            self.assertTrue(stale(frame, view, (92, 598), run, None))
            self.assertEqual(plan(view, run, set(), frame), ("victory", (159, 584)))
            labels[80, 227, 239, 270] = "9 Rolls"
            self.assertTrue(stale(frame, view, (159, 584), run, None))

    def test_higher_roll_counter_requires_a_die_and_a_full_counter(self):
        frame = np.full((2772, 1272, 3), 75, np.uint8)
        die = ocr.crop(frame, (127, 574, 184, 617))
        die[:] = (40, 50, 230)
        die[:35] = (210, 230, 250)
        counter = "0/30"

        def read(_, box, *args, **kwargs):
            return counter if box == (0, 360, 46, 385) else ""

        with patch.object(ocr, "read", side_effect=read):
            self.assertEqual(screens.local(frame), {"screen": "roll"})
            counter = "30"
            self.assertIsNone(screens.local(frame))
            counter = "0/30"
            die[:] = 0
            self.assertIsNone(screens.local(frame))

    def test_automatic_play_does_not_resample_or_read_unrelated_dialogs(self):
        from collections import Counter

        frame = np.zeros((2772, 1272, 3), np.uint8)
        badge = ocr.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        with (
            patch.object(ocr, "read", return_value="x4") as read,
            patch.object(pixels, "resample", wraps=pixels.resample) as scale,
        ):
            self.assertEqual(screens.local(frame), {"screen": "wait"})
            boxes = Counter(call.args[1] for call in read.call_args_list)
            self.assertEqual(boxes, {(42, 648, 66, 667): 1})
            scale.assert_not_called()

    def test_red_skill_during_auto_combat_does_not_hide_roll(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        badge = ocr.crop(frame, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        die = ocr.crop(frame, (127, 574, 184, 617))
        die[:50] = (40, 50, 230)
        self.assertTrue(combat.automatic_play(frame))
        die[:] = (40, 50, 230)
        die[:35] = (210, 230, 250)
        self.assertFalse(combat.automatic_play(frame))

    def test_victory_title_without_continue_does_not_finish_run(self):
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["", "-VICTORY!."]):
            self.assertEqual(combat.battle_result(None)["screen"], "retry")

    def test_moving_board_retries_clipped_counter_but_excludes_forks_and_roll(self):
        frame = np.full((2772, 1272, 3), [255, 239, 240], dtype=np.uint8)

        def read(_, box, threshold=180):
            if box == (0, 378, 46, 403) and threshold < 220:
                return ""
            return labels.get(box, "")

        labels = {(0, 378, 46, 403): "26/30"}
        with (
            patch.object(ocr, "read", side_effect=read),
            patch.object(combat, "dice_state", return_value=None) as die,
        ):
            self.assertTrue(combat.moving_on_board(frame))
            die.return_value = "roll"
            self.assertFalse(combat.moving_on_board(frame))
            die.return_value = None
            labels[57, 606, 142, 631] = "Path A"
            self.assertFalse(combat.moving_on_board(frame))
            labels.clear()
            self.assertFalse(combat.moving_on_board(frame))

    def test_two_digit_board_number_does_not_hide_the_die(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        frame[146 * 4 : 191 * 4, 137 * 4 : 181 * 4] = [255, 238, 239]
        frame[156 * 4 : 181 * 4, 166 * 4 : 176 * 4] = 0
        with patch.object(ocr, "read", side_effect=["17/30", "", ""]):
            self.assertTrue(combat.moving_on_board(frame))
            frame[146 * 4 : 191 * 4, 166 * 4 : 181 * 4] = 0
            self.assertFalse(combat.moving_on_board(frame))

    def test_board_counter_readable_only_at_recording_scale(self):
        frame = np.full((2772, 1272, 3), [255, 238, 239], dtype=np.uint8)
        replay = pixels.resample(frame)
        labels = {}

        def read(image, box, threshold=180):
            if box == (0, 378, 46, 403) and threshold == 230 and image is replay:
                return "19/30"
            return labels.get(box, "")

        with (
            patch.object(ocr, "read", side_effect=read),
            patch.object(pixels, "resample", return_value=replay),
            patch.object(combat, "dice_state", return_value=None) as die,
        ):
            self.assertTrue(combat.moving_on_board(frame))
            die.return_value = "roll"
            self.assertFalse(combat.moving_on_board(frame))
            die.return_value = None
            labels[176, 606, 262, 631] = "Path B"
            self.assertFalse(combat.moving_on_board(frame))

    def test_long_board_movement_uses_elapsed_time_before_fallback(self):
        run = make_session(self)
        run.clock = Mock(side_effect=[0, 0.05, 2.86, 3.99, 4, 5])
        moving = {"screen": "retry", "reason": "moving"}
        for _ in range(4):
            self.assertEqual(run.recheck(moving)["screen"], "wait")
        self.assertIsNone(run.recheck(moving))
        self.assertEqual(run.recheck({"screen": "roll"}), {"screen": "roll"})
        self.assertEqual(run.recheck(moving)["screen"], "wait")


class ReviveTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.frame[220 * 4 : 250 * 4, 30 * 4 : 285 * 4] = (119, 58, 74)
        self.frame[388 * 4 : 434 * 4, 106 * 4 : 210 * 4] = (59, 223, 192)

    def test_free_revive_precedes_dark_loading_check(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local
        from rogue_bot.application.session import plan

        for mode, left in [("elite", 2), ("adventure", 1)]:
            with patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=[
                    "Revive Now!",
                    f"Free Revives left today: {left}/2",
                    "Revive",
                ],
            ):
                view = local(self.frame)
            self.assertEqual(view, {"screen": "revive", "free_left": left})
            series = Series(1, phase="playing", mode=mode)
            self.assertEqual(plan(view, series, set(), self.frame), ("revive", (159, 413)))
            series.apply("revive")
            self.assertEqual((series.completed, series.phase), (0, "playing"))
            self.assertEqual(plan(view, Series(1), set(), self.frame), (None, None))

    def test_video_free_requires_title_icon_color_and_label_on_both_frames(self):
        from unittest.mock import Mock, patch

        from rogue_bot.adapters.vision.screens import local
        from rogue_bot.application.session import plan

        self.frame[390 * 4 : 430 * 4, 165 * 4 : 269 * 4] = (0, 184, 242)
        self.frame[399 * 4 : 421 * 4, 179 * 4 : 201 * 4] = (222, 68, 155)
        run = make_session(self)
        run.phone = Mock()
        run.phone.frame.return_value = self.frame
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["Revive Now!", "Free"]):
            view = local(self.frame)
        self.assertEqual(view, {"screen": "revive", "video_free": True})
        for mode in ("adventure", "elite"):
            series = Series(1, phase="playing", mode=mode)
            self.assertEqual(
                plan(view, series, set(), self.frame), ("revive_video", (226, 413))
            )
        self.assertEqual(plan(view, Series(1), set(), self.frame), (None, None))
        for title, label, stale in [
            ("Revive Now!", "Free", False),
            ("Revive Now!", "300", True),
            ("Revive Now!", "Free 300", True),
            ("Revive Now!", "", True),
            ("Other", "Free", True),
        ]:
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=[title, label, ""]):
                self.assertEqual(run.stale(view, (226, 413)), stale)
        for start, end in [(179, 201), (201, 263)]:
            changed_frame = self.frame.copy()
            changed_frame[:, start * 4 : end * 4] = 0
            run.phone.frame.return_value = changed_frame
            with patch(
                "rogue_bot.adapters.vision.ocr.read", side_effect=["Revive Now!", "Free"]
            ):
                self.assertTrue(run.stale(view, (226, 413)))

    def test_paid_expired_or_unclear_offers_are_ignored(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local

        for balance, button in [
            ("Free Revives left today: 0/2", "Revive"),
            ("Free Revives left today: 3/2", "Revive"),
            ("Free Revives left today: ?/2", "Revive"),
            ("Revive for 100", "Revive"),
            ("", "Revive"),
            ("Free Revives left today: 1/2", "Revive 50"),
            ("Free Revives left today: 1/2", "Watch ad"),
        ]:
            with (
                self.subTest(balance=balance, button=button),
                patch(
                    "rogue_bot.adapters.vision.ocr.read",
                    side_effect=["Revive Now!", balance, button],
                ),
            ):
                self.assertEqual(local(self.frame)["screen"], "wait")
        for value in (0, -1, None, True, "1"):
            self.assertIsNone(decide({"screen": "revive", "free_left": value}, set()))

    def test_disabled_button_cannot_revive(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local

        self.frame[388 * 4 : 434 * 4, 106 * 4 : 210 * 4] = (90, 90, 90)
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["Revive Now!"]):
            self.assertEqual(local(self.frame)["screen"], "wait")

    def test_free_offer_must_still_be_present_before_tap(self):
        from unittest.mock import Mock, patch

        run = make_session(self)
        run.phone = Mock()
        view = {"screen": "revive", "free_left": 2}
        with patch(
            "rogue_bot.adapters.vision.combat.revive_offer",
            side_effect=[view, {"screen": "wait"}, None, dict(view, free_left=1)],
        ):
            self.assertFalse(run.stale(view, (159, 413)))
            for _ in range(3):
                self.assertTrue(run.stale(view, (159, 413)))

    def test_no_second_tap_on_same_offer(self):
        from unittest.mock import Mock, patch

        run = make_session(self)

        run.phone = Mock()
        run.series = Series(1, phase="playing")
        run.record = Mock()
        view = {"screen": "revive", "free_left": 2}
        run.previous = ("revive", None, view)
        run.recognize = Mock(return_value=view)
        with (
            patch("rogue_bot.application.session.preview"),
            patch("cv2.imwrite", return_value=True),
        ):
            run.step()
        run.phone.tap.assert_not_called()
        self.assertEqual(run.record.call_args.args[0]["screen"], "wait")


class BattleResultTest(unittest.TestCase):
    def test_defeat_and_victory_require_their_own_labels(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.combat import battle_result

        for labels, expected in [
            (["9 Rolls", "~ DEFEAT _.", "You Survived"], {"screen": "defeat"}),
            (["9 Rolls", "DEFEAT", ""], None),
            (["9 Rolls", "VICTORY!"], None),
            (["30 Rolls", "VICTORY!"], {"screen": "victory"}),
            (["9 Rolls", "Revive Now!"], None),
        ]:
            with (
                patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels),
                patch(
                    "rogue_bot.adapters.vision.combat.continue_point", return_value=(159, 602)
                ),
            ):
                self.assertEqual(battle_result(None), expected)
