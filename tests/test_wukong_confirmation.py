import hashlib
import json
import sys
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from rogue_bot.domain.time_attack import Arena, Controls, Motion, Track
from rogue_bot.domain.time_attack_sim import FRAME_AGE, Projectile
from tools import confirm_wukong, wukong_time_attack
from tools.compare_wukong import compare, differences, matches_protocol, replay_stats
from tools.confirm_wukong import PILOTS, trapped
from tools.crossfire_wukong import edge_case
from tools.features_wukong import Probe, designs, fit, pool_shots, target


class ConfirmationTest(unittest.TestCase):
    def test_wave_exit_guard_matches_switch_at_every_boss_boundary(self):
        sim = edge_case(rescue=False)
        arena, shots = sim.observe()

        def step(controls, scene):
            return Motion(controls=controls).plan(scene, shots, (), 0, FRAME_AGE)

        candidate = PILOTS["waves"]
        self.assertEqual(step(candidate, arena).guard, "exits")
        boss = replace(arena, boss="Frost Dragon")
        self.assertEqual(step(Controls(exits=True), boss).guard, "exits")
        self.assertEqual(step(candidate, boss), step(PILOTS["current"], boss))
        self.assertEqual(step(candidate, arena), step(Controls(exits=True, blink=True), arena))

    def test_exit_modes_are_exclusive(self):
        with (
            patch.object(sys, "argv", ["test", "--exits", "--wave-exits"]),
            redirect_stderr(StringIO()),
            patch.object(wukong_time_attack, "Phone") as phone,
        ):
            with self.assertRaises(SystemExit):
                wukong_time_attack.main()
            phone.assert_not_called()

    def test_freeze_detects_changed_weights_or_profile_before_final(self):
        with TemporaryDirectory() as root:
            split = Path(root) / "split.json"
            model = Path(root) / "weights"
            split.write_text(json.dumps(dict(split_id="dev", folds=[])))
            model.write_bytes(b"first")

            def invoke(stage):
                with patch.object(sys, "argv", ["test", stage, str(split), str(model), root]):
                    confirm_wukong.main()

            invoke("freeze")
            with self.assertRaises(FileExistsError):
                invoke("freeze")
            with redirect_stderr(StringIO()):
                model.write_bytes(b"changed")
                with self.assertRaises(SystemExit):
                    invoke("final")
                model.write_bytes(b"first")
                split.write_text(json.dumps(dict(split_id="dev", folds=[{"profile": {}}])))
                with self.assertRaises(SystemExit):
                    invoke("final")
            self.assertFalse((Path(root) / "final.jsonl").exists())

    def test_paired_threshold_fallback_and_incomplete_budget(self):
        a, b, c = dict(ticks=9599), dict(ticks=9600), dict(ticks=9000)
        result = differences([(a, b), (b, a), (b, b)])
        self.assertFalse(result["use_fallback"])
        self.assertEqual(result["wins"], 1)
        self.assertEqual(result["losses"], 1)
        self.assertEqual(result["success"]["delta"], 0)
        result = differences([(c, a), (c, a)])
        self.assertTrue(result["use_fallback"])
        self.assertAlmostEqual(result["capped_seconds"]["ci95"][0], 29.95)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            compare([], "final")

    def test_reporting_checks_archived_bytes_and_ast_after_formatting(self):
        source = "tools/confirm_wukong.py"
        original = Path(source).read_bytes()
        current = dict(source={source: hashlib.sha256(original).hexdigest()})
        with TemporaryDirectory() as root:
            out = Path(root)
            archive = out / "source" / source
            archive.parent.mkdir(parents=True)
            for suffix, accepted in [(b"\n", True), (b"\nTICKS = 50\n", False)]:
                data = original + suffix
                digest = hashlib.sha256(data).hexdigest()
                (out / "protocol.json").write_text(json.dumps(dict(source={source: digest})))
                archive.write_bytes(data)
                self.assertEqual(matches_protocol(out, current), accepted)
                archive.write_bytes(original)
                self.assertFalse(matches_protocol(out, current))

    def test_dependent_delays_and_windows_share_one_run(self):
        left = dict(group="first", current=1, waves=2, same_commands=False)
        right = dict(group="second", current=2, waves=1, same_commands=False)
        stats = replay_stats([left] * 9 + [right])
        self.assertEqual(stats["paired"], dict(n=2, delta=0, ci95=[-1.0, 1.0]))

    def test_trap_uses_swept_paths(self):
        self.assertTrue(trapped((150, 500), [Projectile(150, 520, 0, 400, 5)]))
        self.assertFalse(trapped((150, 500), [Projectile(150, 500, 0, 400, 5)]))

    def test_set_is_permutation_invariant_and_truth_is_separate(self):
        arena = Arena((159, 515))
        tracks = (Track(1, (159, 465), 0, 100, 0), Track(2, (90, 300), 10, 20, 0))
        left = pool_shots(arena.hero, arena, tracks, 0)
        np.testing.assert_allclose(left, pool_shots(arena.hero, arena, tracks[::-1], 0))
        self.assertEqual(left.shape, (27,))
        self.assertFalse(pool_shots(arena.hero, arena, (), 0).any())
        self.assertTrue(target(arena.hero, [Projectile(159, 465, 0, 100, 5)]))
        self.assertFalse(target(arena.hero, [Projectile(159, 365, 0, 100, 5)]))
        matrix = np.zeros((4, 193))
        widths = {k: v.shape[1] for k, v in designs(matrix).items()}
        self.assertEqual(widths, dict(one=35, context=40, history=160, set=62, both=187))
        self.assertGreater(fit(np.array([[1.0], [-1.0]]), np.array([1.0, 0.0]))[0], 0)

    def test_risk_demotes_a_stop_after_four_frames_and_clears_on_gap(self):
        def score(*args):
            return {(0, 0): 1.0, (12, 0): 0.0}

        weights = np.zeros(187)
        weights[13] = 1
        pilot = Probe(score, weights)
        arena = Arena((159, 545), boss="Frost Dragon")
        for i in range(4):
            step = pilot.plan(arena, (), (), i * 0.05, i * 0.05 + FRAME_AGE)
            self.assertEqual(step.proposed, (0, 0) if i < 3 else (12, 0))
        pilot.reset(gap=True)
        self.assertEqual(pilot.plan(arena, (), (), 0.3, 0.325).proposed, (0, 0))
