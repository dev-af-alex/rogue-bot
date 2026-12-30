import unittest
from collections import defaultdict
from unittest.mock import Mock

import numpy as np

from rogue_bot.domain.time_attack import Arena, Motion, Tracker
from rogue_bot.domain.time_attack_sim import FRAME_AGE
from rogue_bot.domain.time_attack_survival import Survival
from tools.perception_wukong import forecast, frame_metrics, match, paired, timings
from tools.rollout_wukong import rollout
from tools.train_wukong import Sensors, Trainer, observation


class PerceptionTest(unittest.TestCase):
    def test_matching_excludes_stale_tracks_and_assigns_each_once(self):
        self.assertEqual(match([(2, 0), (7, 0)], [(3, 0), (0, 0)]), {0: 1, 1: 0})
        label = dict(
            image="x",
            hero=[159, 500],
            shots=[[160, 501], [161, 501]],
            warning=True,
            shelter=[100, 430],
        )
        row = dict(
            hero=[162, 504],
            shots=[[1, 160, 501, 0, 0, 0], [2, 161, 501, 0, 0, 0.05]],
            warnings=[],
            shelter=[100, 431],
        )
        counts, hero, shelter = frame_metrics([label], {"x": row}, 60)
        self.assertEqual((counts["visible"], counts["matched"], counts["detected"]), (2, 1, 1))
        self.assertEqual((counts["missed_warning"], hero, shelter), (1, [5], [1]))

    def test_never_predict_across_up_or_past_last_hand_label(self):
        rows = [
            dict(
                hero=[159, 500],
                capture=i * 0.25,
                shots=[[1, 159, 490 + 25 * i, 0, 100, 0]] if i == 0 else [],
            )
            for i in range(3)
        ]
        groups = [dict(frames=[1, 2, 3], points=[[[159, 490], [159, 515], [159, 540]]])]
        result = forecast(rows, [2], groups)
        self.assertEqual(result["errors_px"][100]["p50"], 0)
        self.assertEqual(result["errors_px"][250]["n"], 1)
        self.assertEqual(result["errors_px"][500], dict(n=0, available=0))
        whole = forecast(rows, [], groups)
        self.assertEqual(whole["danger"], dict(visible=2, matched=1))
        self.assertEqual(whole["errors_px"][500]["n"], 1)

    def test_streaks_split_at_contact_reset(self):
        rows = [dict(capture=i, elapsed=i + 0.02, shots=[], sent=False) for i in range(4)]
        stats = defaultdict(lambda: defaultdict(list))
        timings(rows, {1}, stats)
        self.assertEqual(stats["quiet"]["unsent_streak"], [1, 3])

    def test_sensor_uses_only_visible_points_and_live_tracker_defaults(self):
        for mode in ("tracked", "e1"):
            sim = Mock(spec=["observe", "now"])
            sim.now = 0.0
            arena = Arena((159, 520), enemies=((159, 300),), shots=((155, 400),))
            sim.observe.return_value = arena, ()
            current, shots, enemies = Sensors(mode, 42).read(sim)
            self.assertTrue(shots and enemies)
            self.assertEqual(shots, Tracker().update(current.shots, 0))
            self.assertEqual(enemies, Tracker(90).update(current.enemies, 0))

    def test_training_matches_neural_motion_features(self):
        sim = Survival(3, wave=24)
        arena, shots, enemies = Sensors("e1", 42).read(sim)
        policy = Trainer(10, version=5).policy
        seen = []

        def record(hero, hazards, warnings, arena):
            from rogue_bot.adapters.dodge import features

            seen.append(features(hero, hazards, warnings, version=5, arena=arena))
            return policy(hero, hazards, warnings, arena)

        motion = Motion(policy=record, neural_boss=True)
        motion.sent(arena.hero, (12, 0), 0)
        _, state, mask = observation(motion, arena, shots, enemies, sim.now, 5)
        motion.plan(arena, shots, enemies, sim.now, sim.now + FRAME_AGE)
        np.testing.assert_array_equal(state, seen[0][0])
        np.testing.assert_array_equal(mask, seen[0][1])

    def test_e1_rollout_and_pairs_repeat(self):
        trainer = Trainer(7, version=5)

        def run():
            return rollout(
                Survival(8, wave=13, ticks=15), trainer, seed=10, tracked=False, e1=True
            )

        a, b = run(), run()
        np.testing.assert_array_equal(a["objects"], b["objects"])
        self.assertTrue(np.all(np.isfinite(a["state"])))
        self.assertEqual(paired(0, 13, 4), paired(0, 13, 4))
