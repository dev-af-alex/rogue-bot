import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from rogue_bot.domain.time_attack import MOVES
from rogue_bot.domain.time_attack_sim import FRAME_AGE, Projectile
from tools.control_wukong import VARIANTS
from tools.crossfire_wukong import edge_case, episode
from tools.curriculum_wukong import BUDGET, make_trial
from tools.evaluate_mixed_wukong import identity, paired_delta, remaining
from tools.horizon_wukong import fit
from tools.mixed_ppo_wukong import Student, Trace, experience, rollout
from tools.teacher_wukong import WAVES, Teacher, compare, routes


class CurriculumTest(unittest.TestCase):
    def test_seeded_update_and_checkpoint(self):
        def update(student):
            trace = rollout(episode("train", 4, wave=24, ticks=85), student.policy)
            self.assertTrue(trace.actions)
            self.assertTrue(all(m[a] for a, m in zip(trace.actions, trace.masks, strict=True)))
            batch = experience(trace, student.critic, 0.99)
            metrics = student.update([batch])
            self.assertTrue(all(np.isfinite(v) for v in metrics.values()))
            return trace.commands, metrics

        a, b = Student(5, version=5), Student(5, version=5)
        self.assertEqual(update(a), update(b))
        with TemporaryDirectory() as root:
            path = Path(root) / "state.npz"
            a.save(path)
            restored = Student.load(path)
        self.assertEqual(update(a), update(restored))
        for first, second in zip(a.parameters, restored.parameters, strict=True):
            np.testing.assert_array_equal(first, second)

    def test_only_on_policy_legal_steps(self):
        actor = Student(3, version=5)
        trace = rollout(episode("train", 5, ticks=12), actor.policy)
        trace.old[0] *= 0.5
        with self.assertRaisesRegex(ValueError, "Stale"):
            actor.update([experience(trace, actor.critic, 0.99)])
        trace.masks[0][trace.actions[0]] = False
        with self.assertRaisesRegex(ValueError, "Illegal"):
            actor.update([experience(trace, actor.critic, 0.99)])

    def test_disappearance_releases_then_warms_up(self):
        trial = episode("train", 0, ticks=7)
        trial.sim._damage("contact", 12)
        with patch.object(trial, "step", wraps=trial.step) as step:
            trace = rollout(trial, Student(2, version=5).policy)
        self.assertEqual(trace.ticks, [1, 5])
        self.assertEqual(
            [call.args[0] for call in step.call_args_list],
            [None, trace.commands[0], None, None, None, trace.commands[1], None],
        )
        self.assertIsNotNone(trace.bootstrap)

    def test_duration_aware_bootstrap_and_no_value_after_death(self):
        state = np.ones((len(MOVES), 1))
        trace = Trace(states=[state], ticks=[1], rewards=[0.05, 0.05, -1], bootstrap=state)
        critic = np.array([1.0, 1.0])
        self.assertAlmostEqual(experience(trace, critic, 0.5)[-1][0], 0.05 - 0.5 + 0.5)
        trace.bootstrap = None
        self.assertAlmostEqual(experience(trace, critic, 0.5)[-1][0], 0.05 - 0.5)
        trial = episode("train", 5, ticks=6)
        trial.sim.hp = 1
        trial.sim.shots.append(Projectile(159, 525, 0, 180, 5))
        death = rollout(trial, Student(2, version=5).policy)
        self.assertTrue(trial.sim.terminated)
        self.assertIsNone(death.bootstrap)
        self.assertEqual(death.damage, 1)

    def test_teacher_cannot_forbid_the_only_descent(self):
        sim = edge_case(rescue=True)
        arena, shots = sim.observe()
        decision = Teacher(controls=VARIANTS["both"]).plan(arena, shots, (), 0, FRAME_AGE)
        self.assertGreater(decision.path[0][1], 0)
        counts = routes((50, 608), [(110, 580, -20, 0, 13)])
        self.assertIsNotNone(counts)
        assert counts is not None
        self.assertGreater(counts.sum(), 0)
        for move, count in zip(MOVES, counts, strict=True):
            if move[0] < 0 or move[1] > 0:
                self.assertEqual(count, 0)

    def test_teacher_and_dagger_labels_never_become_ppo_actions(self):
        actor = Student(9, version=5)
        for mode in ("teacher", "dagger"):
            trace = rollout(episode("train", 4, wave=24, ticks=170), actor.policy, mode=mode)
            self.assertFalse(trace.actions or trace.old)
            self.assertTrue(trace.labels)
            self.assertTrue(np.isfinite(actor.imitate(trace.labels)))
        rows = [dict(wave=w, index=0, damage=20, died=False, edits=1, ticks=10) for w in WAVES]
        control = [dict(**r, name="both", protection_ms=1000) for r in rows]
        self.assertFalse(compare(rows, control, 1)["imitate"])
        rows[0]["damage"] = 10
        self.assertTrue(compare(rows, control, 1)["imitate"])
        rows[0]["died"] = True
        self.assertFalse(compare(rows, control, 1)["imitate"])

    def test_only_training_loss_positions_and_rare_drills(self):
        fold = dict(train=["a"], validation=["b"], profile={})
        window = dict(scene="Bat Queen", frame=4, label="loss", fraction=0.1, hero=[87, 583])
        runs = {"a": dict(windows=[window]), "b": dict(windows=[dict(window, hero=[200, 500])])}
        trial, source = make_trial(0, fold, runs, "isolated", 6, 40, "bat_charge")
        self.assertEqual(source, ("a", 4, (87, 583)))
        self.assertEqual(trial.sim.hero, (87, 583))
        self.assertTrue(trial.read()[0].warnings)
        trial, source = make_trial(0, fold, runs, "long", 1, 100)
        self.assertIsNone(source)
        self.assertEqual(trial.sim.hero, (159, 545))
        self.assertEqual(sum(sum(row) for row in BUDGET) + 2400, 28200)

    def test_health_and_clock_forecast(self):
        weights = fit(
            [
                dict(success=False, inputs=[[1, 0.1, 0.1]]),
                dict(success=True, inputs=[[1, 0.9, 0.9]]),
            ]
        )
        self.assertGreater(weights[1], 0)
        self.assertGreater(weights[2], 0)

    def test_paired_resampling_keeps_equal_scenarios_together(self):
        result = paired_delta([[1, 0, 0], [1, 0, 0]], [[1, 0, 0]])
        self.assertEqual(result["ci95"], [0, 0])
        result = paired_delta([[1, 1, 1], [0, 0, 0]], [[0, 0, 0]])
        self.assertEqual(result["delta"], 0.5)
        self.assertEqual(result["ci95"], [0, 1])

    def test_isolated_lantern_displays_the_entire_shelter_warning(self):
        trial, _ = make_trial(
            0, dict(train=[], profile={}), {}, "isolated", 18, 38, "lantern_blast"
        )
        expected, observed = [], []
        while not trial.sim.done:
            encounter = trial.sim.encounter
            assert encounter is not None
            expected.append(encounter.shelter)
            sample = trial.read()
            observed.append(sample[0].shelter if sample else None)
            trial.step((0, 0))
        self.assertEqual(sum(p is not None for p in expected), 33)
        self.assertEqual(observed, expected)

    def test_validation_resume_requires_matching_weights_and_order(self):
        jobs = [("E3-801", b"original", i, {}, 1, False) for i in range(2)]
        with TemporaryDirectory() as root:
            results = Path(root) / "rows.jsonl"
            results.write_text(json.dumps(identity(jobs[0], "split")))
            self.assertEqual(remaining(results, jobs, "split"), jobs[1:])
            changed = [("E3-801", b"replacement", 0, {}, 1, False)]
            with self.assertRaisesRegex(ValueError, "weights"):
                remaining(results, changed, "split")
            with self.assertRaises(ValueError):
                remaining(results, jobs[::-1], "split")
            with self.assertRaises(ValueError):
                remaining(results, jobs, "updated")
