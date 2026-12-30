import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy, features
from rogue_bot.domain.time_attack import MOVES, Arena
from tools.boss_wukong import DRILLS, drill, exercise, long_run, train
from tools.train_wukong import Trainer


class BossTrainingTest(unittest.TestCase):
    def test_isolated_attacks_reach_their_deadlines_and_stop(self):
        for name, event in zip(
            DRILLS, ("charge", "owl_lanes", "blast", "charge", "dragon_ring"), strict=True
        ):
            with self.subTest(name=name):
                sim = exercise(name, 19, 3)
                boss = sim.encounter
                assert boss
                if name.endswith("charge"):
                    self.assertEqual(boss.target, sim.hero)
                    self.assertTrue(boss.warnings)
                    self.assertFalse(sim.shots)
                start = sim.hero
                for _ in range(3):
                    sim.step((0, 0))
                    self.assertEqual(sim.hero, start)
                while not sim.done:
                    sim.step((0, 0))
                self.assertIn(event, [e.name for e in sim.events])
                self.assertEqual(sim.tick, DRILLS[name][1])
                with self.assertRaises(RuntimeError):
                    sim.step((0, 0))

    def test_context_is_observable_and_clears_after_warning(self):
        arena = Arena((159, 545), shelter=(240, 545))
        obs, valid = features(arena.hero, [], ((120, 545),), version=5, arena=arena)
        left, right = MOVES.index((-36, 0)), MOVES.index((36, 0))
        self.assertTrue(valid[left] and valid[right])
        self.assertLess(obs[left, 32], obs[right, 32])
        self.assertGreater(obs[left, 33], obs[right, 33])
        self.assertLess(obs[left, 34], obs[right, 34])
        clear, _ = features(arena.hero, [], version=5, arena=Arena(arena.hero))
        self.assertFalse(clear[:, 32:].any())

    def test_warm_start_and_ppo_update(self):
        old = Trainer(7, version=4).policy
        with TemporaryDirectory() as root:
            out = Path(root)
            old.save(out / "old.npz")
            result = train(out / "old.npz", out, 99, 1)
            self.assertEqual(result["episodes"], 15)
            before = DodgePolicy.load(out / "initial.npz")
            after = DodgePolicy.load(out / "actor-0001.npz")
            np.testing.assert_array_equal(before.hidden[:32], old.hidden)
            self.assertFalse(before.hidden[32:].any())
            self.assertTrue(after.hidden[32:].any())
            for name in DRILLS:
                self.assertEqual(drill(old, name, 421, 1), drill(before, name, 421, 1))

    def test_planner_control_needs_no_policy(self):
        run = long_run(None, 7, 1, 2)
        self.assertEqual(run["tactics"]["wave"], 40)
        self.assertFalse(run["died"])

    def test_long_horizon_runs_use_pilot_and_are_reproducible(self):
        actor = Trainer(73, version=5).policy
        a = long_run(actor, 7, 1, 2)
        self.assertEqual(a, long_run(actor, 7, 1, 2))
        self.assertEqual(a["tactics"]["wave"], 40)
        self.assertFalse(a["died"])
