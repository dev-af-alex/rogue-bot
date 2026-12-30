import unittest

from rogue_bot.domain.time_attack import Arena, Motion, Obstacle, Track
from rogue_bot.domain.time_attack_sim import Battle, Projectile


class SimulationTest(unittest.TestCase):
    def test_boss_override_is_scoped_to_named_fight(self):
        from unittest.mock import Mock

        default = Mock(return_value={(12, 0): 0.0})
        owl = Mock(return_value={(-12, 0): 0.0})
        pilot = Motion(
            policy=default, neural_boss=True, boss_policies={"Thunder Owl King": owl}
        )
        for boss, dx in (("Bat Queen", 12), ("Thunder Owl King", -12), ("Frost Dragon", 12)):
            field = Arena((159, 525), boss=boss, hp_width=12)
            self.assertEqual(pilot.plan(field, (), (), 0, 0).path[0], (dx, 0))
        owl.assert_called_once()

    def test_dragon_fires_three_speeds_and_a_ring(self):
        sim = Battle("Frost Dragon", 8)
        speeds = {round((s.vx**2 + s.vy**2) ** 0.5) for s in sim.shots if s.vy > 90}
        self.assertGreaterEqual(len(speeds), 3)
        self.assertTrue(any(s.vy < 0 for s in sim.shots))

    def test_neural_boss_stalls_only_while_safe(self):
        from unittest.mock import Mock

        for boss in ("Bat Queen", "Thunder Owl King", "Lantern Demon"):
            policy = Mock(return_value={(0, 0): 10.0, (-24, 0): 0.0})
            motion = Motion(policy=policy, neural_boss=True)
            field = Arena((159, 545), hp_width=33, boss=boss, boss_center=(159, 230))
            choice = motion.plan(field, (), (), 0, 0.02)
            self.assertEqual(choice.tactic, "stall")
            self.assertNotEqual(choice.path[0][0], 0)
            shot = Track(1, (159, 501), 0, 190, 0.1, 2)
            choice = motion.plan(field, (shot,), (), 0.1, 0.12)
            self.assertEqual(choice.tactic, "evade")
            self.assertNotEqual(choice.path[0], (0, 0))
            policy.assert_called()

    def test_neural_mode_aims_at_early_boss_when_low_and_safe(self):
        from unittest.mock import Mock

        policy = Mock(return_value={(0, 0): 0.0})
        motion = Motion(policy=policy, neural_boss=True)
        field = Arena((239, 545), hp_width=14, boss="Bat Queen", boss_center=(159, 230))
        decision = motion.plan(field, (), (), 0, 0.02)
        self.assertEqual(decision.tactic, "finish")
        self.assertLess(decision.path[0][0], 0)
        policy.assert_not_called()
        shot = Track(1, (239, 505), 0, 190, 0.1, 2)
        self.assertEqual(motion.plan(field, (shot,), (), 0.1, 0.12).tactic, "evade")
        policy.assert_called_once()

    def test_dragon_avoids_crossing_a_shot_despite_policy(self):
        from unittest.mock import Mock

        policy = Mock(return_value={(36, 0): 0.0, (0, 0): -1.0, (-24, 0): -2.0})
        motion = Motion(policy=policy, neural_boss=True)
        field = Arena((159, 545), hp_width=33, boss="Frost Dragon")
        shot = Track(1, (179, 545), 0, 0, 0, 2)
        choice = motion.plan(field, (shot,), (), 0, 0.02)
        self.assertLessEqual(choice.path[0][0], 0)

    def test_shorter_dragon_forecast_only_for_neural_dodging(self):
        from unittest.mock import Mock

        for boss, expected_y in (("Frost Dragon", 415), ("Thunder Owl King", 420)):
            policy = Mock(return_value={(0, 0): 0.0})
            field = Arena((159, 545), boss=boss)
            shot = Track(1, (159, 400), 0, 200, 1, 2)
            motion = Motion(policy=policy, neural_boss=True)
            motion.plan(field, (shot,), (), 1, 1.025)
            self.assertAlmostEqual(policy.call_args.args[1][0][1], expected_y)

    def test_pending_target_is_absolute_and_expires(self):
        motion = Motion()
        hero = (159, 525)
        motion.sent(hero, (24, 0), 1.0)
        self.assertEqual(motion.project(hero, 1.02), (175, 525))
        self.assertEqual(motion.project(hero, 1.02), (175, 525))
        self.assertEqual(motion.project((183, 525), 1.03), (183, 525))
        self.assertEqual(motion.project(hero, 1.15), hero)
        motion.reset()
        self.assertEqual(motion.project(hero, 1.03), hero)

    def test_delay_and_repeated_absolute_target(self):
        sim = Battle("Bat Queen", 8, delay=2)
        x, y = sim.hero
        for _ in range(2):
            sim.step((24, 0))
            self.assertEqual(sim.hero, (x, y))
        sim.step((24, 0))
        self.assertEqual(sim.hero, (x + 24, y))
        sim.step((0, 0))
        self.assertEqual(sim.hero, (x + 24, y))

    def test_crossing_counts_once_and_death_ends_episode(self):
        sim = Battle("Bat Queen", 12, delay=0, hp=1)
        x, y = sim.hero
        sim.shots = [Projectile(x + 18, y, 0, 0, 5)] * 2
        sim.step((36, 0))
        self.assertEqual(sim.hp, 0)
        self.assertTrue(sim.done)
        with self.assertRaises(RuntimeError):
            sim.step((0, 0))

    def test_seeded_replay_and_bounds(self):
        first, second = (Battle("Thunder Owl King", 42) for _ in range(2))
        for _ in range(50):
            for sim in (first, second):
                sim.step((36, 0))
            self.assertEqual(first.observe(), second.observe())
        self.assertLessEqual(first.hero[0], 270)
        self.assertTrue(first.shots)

    def test_delay_rebases_path_on_observed_hero(self):
        motion = Motion()
        motion.sent((159, 525), (24, 0), 1.0)
        arena = Arena((159, 525))
        route = motion.plan(arena, (), (), 1.01, 1.05)
        self.assertEqual(route.origin, (175, 525))
        self.assertEqual(route.path[0][0], 16)

    def test_bad_preference_cannot_override_immediate_dodge(self):
        from unittest.mock import Mock

        policy = Mock(return_value={(0, 0): 1000000.0})
        motion = Motion(policy=policy)
        field = Arena((159, 545), boss="Bat Queen", hp_width=33)
        shots = (Track(1, (159, 496), 0, 240, 0, 2),)
        plan = motion.plan(field, shots, (), 0, 0.025)
        self.assertEqual(plan.tactic, "evade")
        self.assertNotEqual(plan.path[0], (0, 0))
        policy.assert_called_once()
        motion.plan(Arena((159, 525)), (), (), 0, 0.025)
        policy.assert_called_once()

    def test_cancel_during_inference_releases_without_move(self):
        from unittest.mock import Mock, patch

        from rogue_bot.application.time_attack import play, vision

        field = Arena((159, 525), boss="Thunder Owl King", warnings=((159, 525),))
        phone, drag, policy = Mock(), Mock(), Mock(return_value={})
        phone.last.timestamp = 1.0
        with (
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", return_value=field),
        ):
            self.assertEqual(play(phone, lambda: policy.called, drag=drag, policy=policy), 0)
        policy.assert_called_once()
        drag.move.assert_not_called()
        drag.release.assert_called()
        phone.tap.assert_not_called()

    def test_standalone_neural_choice_only_applies_during_boss(self):
        from unittest.mock import Mock

        with self.assertRaises(ValueError):
            Motion(neural_boss=True)
        policy = Mock(return_value={(12, 0): 1.0, (-12, 0): 2.0})
        motion = Motion(policy=policy, neural_boss=True)
        boss = Arena((159, 545), boss="Bat Queen", hp_width=33)
        self.assertEqual(motion.plan(boss, (), (), 1, 1.02).path, ((-12, 0),))
        wave = motion.plan(Arena((159, 525)), (), (), 1.1, 1.12)
        self.assertEqual(len(wave.path), 4)
        policy.assert_called_once()
        policy.return_value = {}
        self.assertEqual(len(motion.plan(boss, (), (), 2, 2.02).path), 4)


class LearningTest(unittest.TestCase):
    def test_policy_sees_crossing_and_distant_fan(self):
        from rogue_bot.adapters.dodge import features

        obs, _ = features((159, 545), [(179, 545, 0, 0, 13)])
        self.assertGreater(obs[6, 19], obs[5, 19])
        fan: list[Obstacle] = [(x, 375, 0, 24, 13) for x in range(150, 210, 8)]
        obs, _ = features((159, 545), fan)
        self.assertGreater(obs[6, 20], obs[5, 20])

    def test_update_and_reload(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import numpy as np

        from rogue_bot.adapters.dodge import DodgePolicy
        from tools.train_wukong import Trainer

        trainer = Trainer(7)
        before = trainer.policy.hidden.copy()
        episodes = [trainer.episode(Battle("Bat Queen", i, ticks=20)) for i in range(2)]
        trainer.learn(episodes)
        self.assertFalse(np.array_equal(before, trainer.policy.hidden))
        with TemporaryDirectory() as root:
            path = Path(root) / "model.npz"
            trainer.policy.save(path)
            loaded = DodgePolicy.load(path)
            self.assertEqual(loaded((150, 500), []), trainer.policy((150, 500), []))
            self.assertTrue(all(dx >= 0 for dx, dy in loaded((50, 500), [])))
            with self.assertRaises(FileExistsError):
                trainer.policy.save(path)

    def test_fine_tuning_preserves_v2_scores_before_first_update(self):
        import numpy as np

        from rogue_bot.adapters.dodge import HIDDEN, DodgePolicy
        from tools.train_wukong import Trainer

        old = DodgePolicy(
            np.full((19, HIDDEN), 0.1, np.float32), np.ones(HIDDEN, np.float32), version=2
        )
        new = Trainer(7, old).policy
        self.assertEqual(new.version, 3)
        arena = (159, 545)
        hazards: list[Obstacle] = [(183, 476, 0, 24, 13)]
        np.testing.assert_allclose(
            list(old(arena, hazards).values()), list(new(arena, hazards).values()), atol=1e-5
        )
        self.assertFalse(np.shares_memory(old.output, new.output))

    def test_model_rejects_nonfinite_weights(self):
        import numpy as np

        from rogue_bot.adapters.dodge import HIDDEN, INPUTS, DodgePolicy

        with self.assertRaises(ValueError):
            DodgePolicy(np.full((INPUTS, HIDDEN), np.nan), np.zeros(HIDDEN))

    def test_strong_preferences_preserve_the_best_action(self):
        import numpy as np

        from rogue_bot.adapters.dodge import HIDDEN, INPUTS, DodgePolicy

        weights = np.zeros((INPUTS, HIDDEN))
        weights[12, 0] = 0.1
        weights[13, 0] = 0.5
        policy = DodgePolicy(weights, np.full(HIDDEN, 20.0))
        scores = policy((159, 545), [])
        self.assertGreater(scores[36, 0], scores[12, 0])

    def test_noisy_evaluation_is_reproducible(self):
        from tools.train_wukong import Trainer, trial

        policy = Trainer(4).policy
        for mode in ("baseline", "compensated", "network", "hybrid"):

            def run():
                return trial(
                    Battle("Lantern Demon", 11, ticks=12), mode, policy, sensor_seed=45
                )

            self.assertEqual(run(), run())

    def test_benchmark_horizon_is_independent_of_training(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from tools.train_wukong import Trainer, benchmark

        with redirect_stdout(StringIO()):
            scores = benchmark(Trainer(6).policy, 1, 1, seconds=1)
        self.assertEqual(set(scores), {"baseline", "compensated", "network", "hybrid"})
        for result in scores.values():
            self.assertEqual(result["overall"][1], 1.0)


class RecordedVolleyTest(unittest.TestCase):
    def test_real_timing_crossing_and_no_future_observation(self):
        from rogue_bot.domain.time_attack_sim import VolleyFrame

        frame = Arena((159, 545), boss="Bat Queen", warnings=((150, 520),))
        first = VolleyFrame(10.0, frame, (Track(7, (139, 545), 0, 0, 10.0, 2),), ())
        last = VolleyFrame(10.1, frame, (Track(7, (179, 545), 0, 0, 10.1, 2),), ())
        battle = Battle("Bat Queen", 0, delay=0, replay=(first, last))
        self.assertEqual(battle.observe()[1], first.shots)
        self.assertEqual(battle.observe()[0].warnings, frame.warnings)
        battle.step((0, 0))
        self.assertEqual(battle.hp, 2)
        self.assertTrue(battle.done)
        self.assertAlmostEqual(battle.elapsed, 0.1)

    def test_network_sees_warning_and_exit_space(self):
        from rogue_bot.adapters.dodge import features

        obs, valid = features((159, 545), [], ((195, 545),))
        self.assertGreater(obs[6, 14], obs[5, 14])
        self.assertTrue(valid.all())
        low, _ = features((159, 595), [], ())
        self.assertGreater(obs[0, 16], low[0, 16])

    def test_edge_and_lane_have_a_cost_without_counting_a_hit(self):
        safe = Battle("Bat Queen", 1, delay=0)
        edge = Battle("Bat Queen", 1, delay=0)
        edge.hero = (159, 605)
        self.assertLess(edge.step((0, 0)), safe.step((0, 0)))
        self.assertEqual(edge.hp, safe.hp)

    def test_policy_receives_detected_warning_in_live_mode(self):
        from unittest.mock import Mock

        policy = Mock(return_value={(0, 0): 0.0})
        field = Arena((159, 545), boss="Thunder Owl King", warnings=((135, 535),))
        Motion(policy=policy, neural_boss=True).plan(field, (), (), 1, 1.02)
        self.assertEqual(policy.call_args.args[2], field.warnings)

    def test_log_reader_separates_pauses_and_boss_changes(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from rogue_bot.adapters.storage.volleys import volleys

        with TemporaryDirectory() as root:
            data = []
            for t, boss in [
                (0, "Bat Queen"),
                (0.05, "Bat Queen"),
                (0.8, "Bat Queen"),
                (0.85, "Bat Queen"),
                (0.9, "Lantern Demon"),
                (0.95, "Lantern Demon"),
            ]:
                data.append(
                    json.dumps(
                        dict(
                            event="flight",
                            capture=t,
                            boss=boss,
                            hero=[100, 500],
                            warnings=[[130, 480]],
                            shots=[[3, 100, 420, 1, 140, 0.02]],
                        )
                    )
                )
            (Path(root) / "samples.jsonl").write_text("\n".join(data), encoding="utf-8")
            clips = volleys(Path(root))
            self.assertEqual(list(map(len, clips)), [2, 2, 2])
            self.assertEqual(clips[-1][0].arena.warnings, ((130, 480),))
            self.assertAlmostEqual(clips[1][0].shots[0].seen, 0.78)

    def test_legacy_policy_loads_and_ignores_extra_inputs(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import numpy as np

        from rogue_bot.adapters.dodge import HIDDEN, LEGACY_INPUTS, DodgePolicy

        with TemporaryDirectory() as root:
            path = Path(root) / "old.npz"
            np.savez(
                path, version=1, hidden=np.ones((LEGACY_INPUTS, HIDDEN)), output=np.ones(HIDDEN)
            )
            policy = DodgePolicy.load(path)
            self.assertEqual(policy((159, 545), []), policy((159, 545), [], ((159, 545),)))
