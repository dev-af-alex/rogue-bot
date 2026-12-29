import unittest
from unittest.mock import Mock, patch

from rogue_bot.application.run_budget import MAX_IDLE_SECONDS, RunBudget
from rogue_bot.domain.series import Series
from tests.support import Clock, make_session


class RunBudgetTest(unittest.TestCase):
    def test_campaign_deadline_counts_all_attempts_and_excludes_pause(self):
        budget = RunBudget()
        budget.start(now=10, limit=2)
        budget.exclude_pause(30)
        deadline = 10 + 2 * 20 * 60 + 30
        budget.action_taken(deadline - 1)
        budget.check(deadline - 1)
        with self.assertRaisesRegex(RuntimeError, "Series time limit"):
            budget.check(deadline)

    def test_fishing_timer_restarts_only_after_a_completed_cast(self):
        for result in ("caught", "escaped"):
            with self.subTest(result=result):
                clock = Clock()
                run = make_session(self, clock=clock)
                run.series = Series(None, mode="fishing", phase="playing")
                actions = iter(("reel", result, "done"))

                def step():
                    action = next(actions)
                    clock.advance(10)
                    run.apply({"screen": action}, action)
                    if action == "done":
                        self.assertEqual(run.budget.deadline, 20 + 20 * 60)
                    else:
                        self.assertEqual(run.budget.deadline, 20 * 60)

                run.step = step
                run.play()
                run.phone.tap.assert_not_called()

    def make_run(self):
        run = make_session(self)
        run.series = Series(1, phase="playing", mode="elite")
        return run

    def test_long_elite_chapter_can_finish_past_400_frames(self):
        run = self.make_run()
        frames = iter(range(1, 406))

        def step():
            frame = next(frames)
            if frame == 405:
                run.apply({"screen": "home"}, "done")
            elif frame == 404:
                run.apply({"screen": "victory"}, "victory")
            elif frame % 50 == 0:
                run.apply({"screen": "camp"}, "camp")

        run.step = step
        run.play()
        self.assertEqual(run.series.completed, 1)
        self.assertEqual(run.series.phase, "done")

    def test_stalled_screen_has_a_separate_limit(self):
        run = self.make_run()
        run.clock = Clock()
        times = iter([MAX_IDLE_SECONDS - 0.1, MAX_IDLE_SECONDS])

        def advance():
            run.clock.now = next(times)

        run.step = Mock(side_effect=advance)
        with self.assertRaisesRegex(RuntimeError, "No actions"):
            run.play()
        self.assertEqual(run.step.call_count, 2)

    def test_round_spike_does_not_keep_stalled_combat_alive_across_pause(self):
        clock = Clock()
        run = make_session(self, clock=clock)
        run.series.phase = "playing"
        pause = run.folder / "pause"

        def resume():
            clock.advance(30)
            pause.unlink()

        run.pause_wait = resume
        observations = iter([(0, 1), (20, 9), (40, 2), (60, 3)])

        def step():
            now, number = next(observations)
            clock.now = now
            run.budget.observe_combat((number, None), run.clock())
            if number == 3:
                pause.touch()
                clock.now = 180

        run.step = step
        with self.assertRaisesRegex(RuntimeError, "No actions"):
            run.play()
        self.assertEqual(run.budget.last_action, 30)
        self.assertEqual(run.budget.last_progress, 90)
        self.assertEqual(clock(), 210)
        run.phone.tap.assert_not_called()

    def test_round_jump_needs_two_fresh_samples(self):
        run = self.make_run()
        run.clock = Clock()
        for number, expected, progress in [
            (1, 1, 0),
            (9, 1, 0),
            (2, 2, 12),
            (7, 2, 12),
            (8, 2, 12),
            (8, 8, 24),
            (7, 8, 24),
            (9, 9, 32),
        ]:
            run.clock.advance(4)
            run.budget.observe_combat((number, None), run.clock())
            self.assertEqual(run.budget.combat_position, (expected, None))
            self.assertEqual(run.budget.last_progress, progress)
        run.phone.tap.assert_not_called()

    def play_auto_combat(self, run, banners):
        run.record = Mock()
        run.clock = Mock(return_value=0)
        observations = iter(zip((108, 116, 120, 121), banners, strict=True))

        def step():
            now, banner = next(observations)
            run.clock.return_value = now
            with patch("rogue_bot.adapters.vision.ocr.read", return_value=banner):
                run.process_observation(None, {"screen": "wait"})
            if now == 121:
                (run.folder / "stop").touch()

        run.step = step
        with patch("rogue_bot.adapters.vision.combat.automatic_play", return_value=True):
            run.play()

    def test_auto_combat_progress_extends_idle_time_without_an_input(self):
        run = self.make_run()
        run.series.mode = "adventure"
        self.play_auto_combat(run, ["Round 7/30 Wave 2/3"] + ["Round 8/30 Wave 3/3"] * 3)
        self.assertEqual(run.record.call_count, 4)
        self.assertEqual(run.budget.last_action, 0)
        self.assertEqual(run.budget.last_progress, 116)
        run.phone.tap.assert_not_called()

    def test_round_progress_without_wave_extends_idle_time(self):
        run = self.make_run()
        run.series.mode = "adventure"
        self.play_auto_combat(run, ["Round 2/30"] + ["Round 3/30"] * 3)
        self.assertEqual(run.budget.last_progress, 116)
        run.phone.tap.assert_not_called()

    def test_missing_wave_cannot_create_progress_in_same_round(self):
        for banner in ("Round 3/30 Wave 1/3", "Round 4/30 Wave 7/3", "Round 4/30 | f"):
            with self.subTest(banner=banner):
                run = self.make_run()
                with self.assertRaisesRegex(RuntimeError, "No actions"):
                    self.play_auto_combat(run, ["Round 3/30"] + [banner] * 3)
                run.phone.tap.assert_not_called()

    def test_wave_progress_counts_after_round_only_baseline(self):
        run = self.make_run()
        self.play_auto_combat(
            run,
            ["Round 3/30", "Round 3/30 Wave 1/3", "Round 3/30 Wave 2/3", "Round 3/30"],
        )
        self.assertEqual(run.budget.last_progress, 120)
        run.phone.tap.assert_not_called()

    def test_stalled_combat_ignores_flicker_and_invalid_counters(self):
        current = "Round 8/30 Wave 3/3"
        for banner in (
            current,
            "Round 7/30 Wave 2/3",
            "Round 38/30 Wave 3/3",
            "Boss in 4 rolls",
        ):
            with self.subTest(banner=banner):
                run = self.make_run()
                with self.assertRaisesRegex(RuntimeError, "No actions"):
                    self.play_auto_combat(run, [current, banner, current, current])
                self.assertEqual(run.record.call_count, 3)
                run.phone.tap.assert_not_called()

    def test_combat_progress_requires_automatic_play(self):
        run = self.make_run()
        run.record = Mock()
        with patch("rogue_bot.adapters.vision.combat.automatic_play", return_value=False):
            run.process_observation(None, {"screen": "wait"})
        self.assertIsNone(run.budget.combat_position)
        run.phone.tap.assert_not_called()

    def test_combat_ocr_is_skipped_when_not_due(self):
        run = self.make_run()
        run.record = Mock()
        run.clock = Clock()
        with patch(
            "rogue_bot.application.session.combat_position", return_value=(1, 1)
        ) as read:
            for now in (0, 0.1, 2.9, 3):
                run.clock.now = now
                run.process_observation(None, {"screen": "wait"})
        self.assertEqual(read.call_count, 2)
