import unittest
from collections import defaultdict
from unittest.mock import patch

import numpy as np

from rogue_bot.domain.time_attack import MOVES, Motion
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, Projectile
from tools.calibrate_wukong import boss_hp, burst_gaps, collect, phase, summary, synthetic
from tools.crossfire_wukong import edge_case, episode


class CrossfireTest(unittest.TestCase):
    def test_terminal_hit_on_missing_frame_is_counted_in_its_phase(self):
        trial = episode("validation", 0, wave=12, ticks=21)
        sim = trial.sim
        sim.hp = 24
        sim.next_fire = 22
        original_step = trial.step

        def step(command):
            if sim.tick in (0, 20):
                sim.shots = [Projectile(*sim.hero, 0, 0, 5)]
            original_step(command)
            if sim.tick == 20:
                boss = sim.encounter
                assert boss
                boss.hp = boss.maximum // 4

        with (
            patch("tools.calibrate_wukong.episode", return_value=trial),
            patch.object(trial, "step", step),
        ):
            run = synthetic((0, 12, None, 1000))
        self.assertTrue(run["died"])
        self.assertEqual(sum(r["loss"] for r in run["rows"]), run["damage"])
        self.assertEqual(run["rows"][-1]["loss_at"], 1.05)
        groups = defaultdict(lambda: defaultdict(list))
        collect(groups, "owl", run["rows"])
        report = summary(groups)["owl"]
        self.assertEqual(report["all"]["seconds"], 1.05)
        self.assertEqual(report["all"]["next_hit_s"]["p50"], 1.0)
        self.assertEqual(report["late"]["damage"], 12)
        self.assertEqual(report["all"]["density"]["n"], 21 - run["missed"])

    def test_blink_releases_input_but_prior_commands_arrive(self):
        for index in range(3):
            trial = episode("train", index)
            sim = trial.sim
            sim._damage("contact", 12)
            x, y = sim.hero
            for tick in range(6):
                obs = trial.read()
                if tick in (2, 3):
                    self.assertIsNone(obs)
                trial.step((24, 0) if tick < 2 else None)
            self.assertEqual(sim.hero, (x + 24, y))
            self.assertLess(sim.tick, sim.invulnerable_until)

    def test_flash_and_incomplete_observation_do_not_reveal_timer(self):
        logs = []
        for ms in (450, 1000):
            trial = episode("train", 0, protection_ms=ms)
            sim = trial.sim
            sim._damage("contact", 12)
            obs = []
            for _ in range(20):
                frame = trial.read()
                obs.append(frame)
                trial.step(None)
            self.assertTrue(obs[0][0].damage_flash)
            self.assertFalse(obs[4][0].damage_flash)
            self.assertEqual(obs.count(None), 10)
            logs.append(obs)
        self.assertEqual(*logs)

    def test_protection_boundary_all_damage_sources(self):
        for ms in (450, 1000):
            sim = episode("train", 0, protection_ms=ms).sim
            sim._damage("contact", 12)
            for _ in range(ms // 50 - 1):
                sim.step((0, 0))
                sim._damage("blast_hit", 17)
            self.assertEqual(sim.hp, sim.maximum - 12)
            sim.step((0, 0))
            sim._damage("shot_hit", 10)
            self.assertEqual(sim.hp, sim.maximum - 22)
        with self.assertRaises(ValueError):
            episode("train", 0, protection_ms=425)

    def test_profiles_and_rng_streams(self):
        profile = {
            "groups": {
                "Thunder Owl King": {"warning_s": {"p50": 0.8}, "shots_speed": {"p50": 149}}
            }
        }
        a, b = [episode("train", 0, wave=12, profile=profile, jitter=True) for _ in range(2)]
        boss = a.sim.encounter
        assert boss
        self.assertEqual(boss.spec.warning, 16)
        a.actions.random()
        a.sim.upgrades.random()
        for _ in range(70):
            self.assertEqual(a.read(), b.read())
            a.step((0, 0))
            b.step((0, 0))
        self.assertEqual(a.sim.shots, b.sim.shots)

    def test_mixed_scenes(self):
        for wave, expected in [
            (6, {"bat_fan", "charge"}),
            (12, {"owl_spread", "owl_lanes", "owl_shot"}),
            (13, {"crossing", "spawn_golem"}),
            (18, {"shelter_warning", "spawn_golem", "blast"}),
            (24, {"dragon_arc", "dragon_ring", "dragon_row", "charge"}),
        ]:
            sim = episode("validation", 1, wave=wave).sim
            sim.next_fire = 130
            for _ in range(110):
                sim.step((0, 0))
            events = {e.name for e in sim.events}
            self.assertTrue(expected <= events, (wave, expected - events))
            if wave != 6:
                self.assertIn(sim.spec.family, events)

    def test_shelter_is_hidden_before_blast(self):
        sim = episode("train", 1, wave=18).sim
        self.assertIsNotNone(sim.observe()[0].shelter)
        for _ in range(30):
            sim.step((0, 0))
        self.assertIsNone(sim.observe()[0].shelter)
        boss = sim.encounter
        assert boss
        self.assertIsNotNone(boss.shelter)

    def test_legacy_planner_trapped_by_descending_wall(self):
        for override in (None, (24, 0)):
            sim = edge_case(rescue=False)
            motion = Motion()
            bottom = 0
            while not sim.done:
                arena, shots = sim.observe()
                plan = motion.plan(arena, shots, (), sim.now, sim.now + FRAME_AGE)
                move = plan.path[0]
                if not sim.tick:
                    self.assertEqual(move, (0, 36))
                    move = override or move
                motion.sent(sim.hero, move, sim.now + SEND_TIME)
                sim.step(move)
                bottom = max(bottom, sim.hero[1])
            if override:
                self.assertEqual(sim.hp, sim.maximum)
            else:
                self.assertEqual(bottom, 608)
                self.assertEqual(sim.last_hit, 4)

    def test_must_go_down_to_escape(self):
        for move in MOVES:
            if move[1] <= 0:
                sim = edge_case(rescue=True)
                sim.step(move)
                sim.step((0, 0))
                self.assertLess(sim.hp, sim.maximum, move)
        sim = edge_case(rescue=True)
        for d in [(24, 18)] * 4 + [(0, -36)] * 4 + [(0, 0)] * 3:
            sim.step(d)
        self.assertEqual(sim.hp, sim.maximum)
        self.assertTrue(sim.truncated)

    def test_boss_bar_and_burst_timing(self):
        image = np.zeros((693, 318, 3), dtype=np.uint8)
        for width, label in [(240, "early"), (132, "middle"), (4, "late")]:
            image.fill(0)
            image[77:81, 38 : 38 + width, 2] = 255
            self.assertEqual(phase(boss_hp(image)), label)
        rows = [
            dict(capture=i / 10, shots=[(j, 0, 300) for j in range(3 * i, 3 * i + 3)])
            for i in range(5)
        ]
        self.assertAlmostEqual(burst_gaps(rows)[0], 0.3)
