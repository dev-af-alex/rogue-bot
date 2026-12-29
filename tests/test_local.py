import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import (
    combat,
    minigames,
    ocr,
    screens,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.series import Series
from tests.support import make_session


class LocalRecognitionTest(unittest.TestCase):
    def test_loading_over_result_does_not_repeat_continue(self):
        frame = np.full((2772, 1272, 3), 18, dtype=np.uint8)
        ocr.crop(frame, (110, 340, 210, 355))[:] = 255
        with (
            patch("rogue_bot.adapters.vision.ocr.read", return_value="Loading..."),
            patch("rogue_bot.adapters.vision.combat.battle_result") as result,
        ):
            self.assertEqual(screens.local(frame), {"screen": "wait", "reason": "loading"})
            result.assert_not_called()

    def test_combat_retry_never_masks_a_visible_die(self):
        frame = np.full((2772, 1272, 3), 100, dtype=np.uint8)
        for die in (None, "roll"):
            with (
                patch(
                    "rogue_bot.adapters.vision.combat.automatic_play",
                    side_effect=[False, True],
                ) as auto,
                patch("rogue_bot.adapters.vision.combat.dice_state", return_value=die),
                patch("rogue_bot.adapters.vision.ocr.read", return_value=""),
            ):
                view = screens.local(frame)
                if die:
                    self.assertIsNone(view)
                    self.assertEqual(auto.call_count, 1)
                else:
                    self.assertEqual(view, {"screen": "wait", "reason": "auto combat"})

    def test_dark_crown_animation_only_waits(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        ocr.crop(frame, (145, 95, 175, 140))[:] = (125, 242, 255)
        self.assertEqual(
            screens.local(frame), {"screen": "wait", "reason": "victory animation"}
        )
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["", "", "Continue"]):
            self.assertEqual(combat.continue_point(frame), (92, 616))
        with patch("rogue_bot.adapters.vision.ocr.read", return_value="x2 Rewards"):
            self.assertIsNone(combat.continue_point(frame))

    def test_higher_dice_battle_rechecks_title_and_score(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (70, 25, 245, 62): "Dice Battle!",
            (46, 624, 140, 659): "STAND",
            (137, 522, 208, 555): "0/21",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view, {"screen": "dice", "points": 0, "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("throw", (224, 637)))
            self.assertFalse(stale(frame, view, (224, 637), run, None))
            labels[137, 522, 208, 555] = "18/21"
            self.assertTrue(stale(frame, view, (224, 637), run, None))
            self.assertEqual(
                plan(screens.local(frame), run, set(), frame), ("stand", (91, 637))
            )
            labels[46, 624, 140, 659] = "CLAIM"
            self.assertEqual(
                plan(screens.local(frame), run, set(), frame), ("claim", (91, 637))
            )
            del labels[70, 25, 245, 62]
            self.assertTrue(stale(frame, view, (224, 637), run, None))

    def test_higher_anvil_requires_take_before_input(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {(40, 38, 279, 72): "Blacksmith's Anvil", (49, 593, 149, 634): "Take"}
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view, {"screen": "anvil", "shifted": True})
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("anvil", (100, 612)))
            self.assertFalse(stale(frame, view, (100, 612), run, None))
            labels[49, 593, 149, 634] = "Enhance"
            self.assertTrue(stale(frame, view, (100, 612), run, None))

    def test_higher_chest_requires_matching_prompt_on_both_frames(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        labels = {
            (52, 73, 266, 108): "You found a Chest!",
            (60, 557, 255, 590): "Tap anywhere to open!",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(
                view, {"screen": "dismiss", "reason": "open chest", "shifted": True}
            )
            self.assertFalse(stale(frame, view, (157, 406), Series(1), None))
            del labels[60, 557, 255, 590]
            self.assertTrue(stale(frame, view, (157, 406), Series(1), None))

    def test_chest_requires_same_prompt_before_tapping(self):
        run = make_session(self)
        run.phone = Mock()
        view = {"screen": "dismiss", "reason": "open chest"}
        with patch(
            "rogue_bot.adapters.vision.ocr.read",
            side_effect=[
                "You found a Chest!",
                "Tap anywhere to open!",
                "You found a Chest!",
                "",
                "Shop",
            ],
        ):
            self.assertFalse(run.stale(view, (157, 406)))
            self.assertTrue(run.stale(view, (157, 406)))
            self.assertTrue(run.stale(view, (157, 406)))

    def test_treasure_cards_wait_for_counter_and_stop_at_three(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        frame[424, 280] = (0, 168, 217)
        frame[1300:2200] = (120, 55, 13)
        with patch("rogue_bot.adapters.vision.ocr.read", return_value="Dig for Treasure"):
            for i in range(3):
                view = minigames.treasure_cards(frame)
                self.assertEqual((view["x"], view["y"]), (45 + i * 76, 363))
                x = view["x"]
                frame[333 * 4 : 393 * 4, (x - 30) * 4 : (x + 30) * 4] = 170
                self.assertEqual(minigames.treasure_cards(frame)["screen"], "wait")
                cx = 51 + i * 40
                frame[188 * 4 : 210 * 4, (cx - 11) * 4 : (cx + 11) * 4] = 130
            self.assertEqual(minigames.treasure_cards(frame)["screen"], "wait")

    def test_dice_uses_only_player_total(self):
        for score, expected in [("4 / 21", 4), ("18/21", 18), ("h/21", None)]:
            with patch(
                "rogue_bot.adapters.vision.ocr.read", side_effect=["STAND", score]
            ) as read:
                view = minigames.dice_battle(None)
                read.assert_called_with(None, (137, 540, 208, 573))
                self.assertEqual(view and view["points"], expected)

    def fallback_run(self):
        run = make_session(self)
        run.series = Series(1, phase="playing")
        from rogue_bot.adapters.codex import Settings

        run.recognition.codex_settings = Settings()
        run.path = run.folder / "test.png"
        run.snap = np.zeros((100, 100, 3), dtype=np.uint8)
        return run

    def test_limit_repeated_model_calls_even_if_dice_verification_fails(self):
        run = self.fallback_run()
        run.clock = Mock(side_effect=range(20))
        dice = {"screen": "dice", "points": 4}
        with (
            patch("rogue_bot.application.recognition.local", return_value=None),
            patch("rogue_bot.application.recognition.inspect_game", return_value=dice) as model,
        ):
            self.assertEqual(run.recognize(None)["screen"], "wait")
            self.assertEqual(run.recognize(None), dice)
            run.path = run.folder / "second.png"
            run.snap = run.snap.copy()
            run.snap[:2] = 255
            self.assertEqual(run.recognize(None), dice)
            self.assertEqual(run.recognize(None)["screen"], "unknown")
            self.assertEqual(model.call_count, 2)
            run.path = run.folder / "third.png"
            run.snap = np.full_like(run.snap, 255)
            self.assertEqual(run.recognize(None), dice)
            self.assertEqual(model.call_count, 3)

    def test_only_local_reading_authorizes_minigame_or_event(self):
        for suggested in (
            dict(screen="minigame", x=75, y=450),
            dict(screen="event", side="left"),
        ):
            with self.subTest(suggested=suggested):
                run = self.fallback_run()
                run.clock = Mock(side_effect=range(20))
                with (
                    patch(
                        "rogue_bot.application.recognition.local",
                        side_effect=[None, None, suggested],
                    ),
                    patch(
                        "rogue_bot.application.recognition.inspect_game", return_value=suggested
                    ) as model,
                ):
                    self.assertEqual(run.recognize(None)["screen"], "wait")
                    self.assertEqual(run.recognize(None)["screen"], "unknown")
                    self.assertEqual(run.recognize(None), suggested)
                    model.assert_called_once()
                    run.phone.tap.assert_not_called()
                run.close()

    def test_one_retry_before_fallback_and_reset_after_local_recognition(self):
        run = self.fallback_run()
        run.clock = Mock(side_effect=range(20))
        revive = {"screen": "revive", "free_left": 1}
        with (
            patch(
                "rogue_bot.application.recognition.local",
                side_effect=[None, revive, None, None],
            ),
            patch(
                "rogue_bot.application.recognition.inspect_game",
                return_value={"screen": "unknown"},
            ) as model,
        ):
            self.assertEqual(run.recognize(None)["screen"], "wait")
            self.assertEqual(run.recognize(None), revive)
            self.assertEqual(run.recognize(None)["screen"], "wait")
            model.assert_not_called()
            self.assertEqual(run.recognize(None)["screen"], "unknown")
            model.assert_called_once()
