import json
import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy, features
from rogue_bot.domain.time_attack import HERO_RADIUS, MOVES, Motion
from rogue_bot.domain.time_attack_patterns import ENEMIES, Encounter, Enemy
from rogue_bot.domain.time_attack_sim import TICK, Projectile
from rogue_bot.domain.time_attack_survival import (
    HIT_COOLDOWN,
    SHELTER_RADIUS,
    WAVE_TICKS,
    Bolt,
    Survival,
)
from tools.profile_wukong import profile
from tools.rollout_wukong import experience, generate, rollout
from tools.train_wukong import Trainer, probabilities


class SurvivalTest(unittest.TestCase):
    def test_wave_clock_elite_and_boss_do_not_advance_on_kill_count(self):
        sim = Survival(7, ticks=WAVE_TICKS * 7)
        sim.invulnerable_until = sim.limit
        sim.next_fire = sim.limit
        for _ in range(5 * WAVE_TICKS - 1):
            sim.step((0, 0))
        self.assertEqual(sim.wave, 5)
        self.assertEqual([e.tick for e in sim.events if e.name == "elite"], [360])
        self.assertEqual(sim.step((0, 0)), TICK)
        self.assertEqual(sim.boss, "Bat Queen")
        for _ in range(WAVE_TICKS + 1):
            sim.step((0, 0))
        self.assertEqual(sim.wave, 6)
        boss = sim.encounter
        assert boss
        sim.units.clear()
        sim.bolts = [Bolt(*boss.center, boss.hp, 0)]
        sim.hp = 50
        self.assertEqual(sim.step((0, 0)), TICK)
        self.assertEqual(sim.wave, 7)
        self.assertIsNone(sim.boss)
        self.assertEqual(sim.hp, 80)
        self.assertEqual(sum(e.name == "supplies" for e in sim.events), 1)

    def test_delay_absolute_commands_and_horizon(self):
        sim = Survival(1, delay=2, ticks=3)
        for _ in range(2):
            sim.step((36, 0))
            self.assertEqual(sim.hero, (159, 545))
        sim.step((-12, 0))
        self.assertEqual(sim.hero, (195, 545))
        self.assertTrue(sim.truncated)
        self.assertFalse(sim.terminated)
        with self.assertRaises(RuntimeError):
            sim.step((0, 0))

    def test_sweep_cooldown_and_death_beats_truncation(self):
        sim = Survival(1, delay=0, ticks=HIT_COOLDOWN + 1)
        sim.hp = 20
        sim.shots = [Projectile(177, 545, 0, 0, 5)]
        sim.step((36, 0))
        self.assertEqual(sim.hp, 10)
        for _ in range(HIT_COOLDOWN - 1):
            sim.shots = [Projectile(*sim.hero, 0, 0, 5)]
            sim.step((0, 0))
            self.assertEqual(sim.hp, 10)
        sim.shots = [Projectile(*sim.hero, 0, 0, 5)]
        sim.step((0, 0))
        self.assertTrue(sim.terminated)
        self.assertFalse(sim.truncated)
        self.assertEqual(sim.events[-1].name, "death")

    def test_hero_stats_gems_and_heal_cap(self):
        sim = Survival(1)
        self.assertEqual(sim.hp, 120)
        sim.skills.update({"Attack": 3, "Staff Shot": 2, "Fire Rate": 3, "XP Boost": 3})
        sim.rng.seed(1)  # Pick Max HP for the fourth boost.
        sim.next_fire = 2
        sim.gems = [sim.hero] * 3
        sim.step((0, 0))
        self.assertEqual(sim.maximum, 180)
        self.assertEqual(sim.hp, 180)
        self.assertEqual(sim.level, 2)
        self.assertEqual(sim.xp, 115)

    def test_late_starts_and_level_ups_respect_four_boost_slots(self):
        for seed in range(10):
            sim = Survival(seed, wave=24)
            for _ in range(10):
                sim._upgrade()
            self.assertEqual(len([s for s in sim.skills if s != "Staff Shot"]), 4)
            self.assertEqual(sim.level, 15)
            self.assertEqual(set(sim.skills.values()), {3})

    def test_paths_stay_inside_and_velocities_are_stable(self):
        for kind, spec in ENEMIES.items():
            unit = Enemy(1, kind, 30, 84, 0, 2, 1, spec.hp)
            for i in range(250):
                x, y = unit.position(i)
                self.assertTrue(18 <= x <= 300)
                self.assertAlmostEqual(y, 84 + i * TICK * spec.speed, delta=0.51)
        sim = Survival(8, wave=24)
        before = {s.id: s for s in sim.observe()[1]}
        self.assertEqual(len(before), 61)
        sim.step((0, 0))
        for shot in sim.observe()[1]:
            x, y = before[shot.id].predict(sim.now)
            self.assertAlmostEqual(x, shot.position[0], delta=1)
            self.assertAlmostEqual(y, shot.position[1], delta=1)

    def test_charge_aim_is_locked_and_released(self):
        for number in (1, 4):
            boss = Encounter(number, Random(9))
            start = boss.spec.first
            boss.update(start, (55, 485))
            self.assertTrue(boss.warnings)
            for i in range(1, boss.spec.warning + 7):
                boss.update(start + i, (240, 485))
            self.assertTrue(boss.charge)
            self.assertEqual(boss.center, (55, 485))
            boss.update(start + boss.spec.warning + 18, (240, 485))
            self.assertFalse(boss.charge)
            self.assertNotEqual(boss.center, (55, 485))

    def test_owl_warns_then_fires_two_aimed_fans(self):
        boss = Encounter(2, Random(14))
        boss.update(0, (55, 525))
        self.assertTrue(boss.warnings)
        self.assertFalse(boss.shots)
        boss.update(20, (265, 525))
        self.assertEqual(len(boss.shots), 5)
        self.assertLess(boss.shots[2].vx, 0)
        boss.update(28, (265, 525))
        self.assertTrue(boss.warnings)
        boss.update(48, (55, 525))
        self.assertGreater(boss.shots[2].vx, 0)

    def test_lantern_blast_requires_hitbox_inside_at_deadline(self):
        for gap, lost in [
            (0, 0),
            (SHELTER_RADIUS - HERO_RADIUS, 0),
            (SHELTER_RADIUS - HERO_RADIUS + 1, 17),
        ]:
            sim = Survival(0, wave=18, delay=0)
            boss = sim.encounter
            assert boss
            boss.shelter = (159, 545)
            for _ in range(boss.spec.warning - 1):
                sim.step((0, 0))
            self.assertEqual(sim.hp, sim.maximum)
            sim.step((gap, 0))
            self.assertEqual(sim.hp, sim.maximum - lost)
            self.assertIsNone(sim.observe()[0].shelter)
            sim.step((0, 0))
            self.assertEqual(sim.hp, sim.maximum - lost)

    def test_lethal_blast_still_records_cause_before_death(self):
        sim = Survival(51, wave=18)
        assert sim.encounter
        sim.encounter.shelter = (58, 450)
        sim.hp = 1
        while not sim.done:
            sim.step((0, 0))
        self.assertEqual([e.name for e in sim.events[-3:]], ["blast", "blast_hit", "death"])

    def test_reproducibility_and_shooting_hero_changes_aim(self):
        a, b = [Survival(43, delay=0, wave=6) for _ in range(2)]
        for _ in range(48):
            a.step((12, 0))
            b.step((12, 0))
            self.assertEqual(a.observe(), b.observe())
        self.assertEqual(a.events, b.events)
        c = Survival(43, delay=0, wave=6)
        for _ in range(48):
            c.step((-12, 0))
        self.assertNotEqual(a.shots[-1].vx, c.shots[-1].vx)


class RolloutTest(unittest.TestCase):
    def test_shelter_and_boss_context_visible_to_v4(self):
        sim = Survival(5, wave=18)
        arena, shots = sim.observe()
        obs, _ = features(arena.hero, [], version=4, arena=arena)
        self.assertTrue((obs[:, 22] == 1).all())
        self.assertGreater(np.ptp(obs[:, 23]), 0)
        self.assertTrue((obs[:, 29] == 1).all())
        decision = Motion(policy=Trainer(7, version=4).policy, neural_boss=True).plan(
            arena, shots, (), 0, 0
        )
        self.assertEqual(decision.tactic, "shelter")

    def test_saved_transitions_probabilities_and_seed_replay(self):
        with TemporaryDirectory() as root:
            out = Path(root) / "out"

            def collect():
                return generate(
                    out,
                    seed=42,
                    waves=[6, 18],
                    ticks=36,
                    tracked=True,
                    episodes=2,
                    batch_size=2,
                )

            result = collect()
            self.assertEqual(result["transitions"], 72)
            self.assertEqual(result["updates"], 1)
            actor = DodgePolicy.load(out / "actor-0000.npz")
            learned = DodgePolicy.load(out / "actor-0001.npz")
            self.assertFalse(np.array_equal(learned.hidden, actor.hidden))
            with np.load(out / "episode-00000.npz", allow_pickle=False) as data:
                self.assertEqual(data["state"].shape, (37, 15, 32))
                self.assertEqual(data["mask"].shape, (37, 15))
                valid = data["mask"][:-1]
                index = np.arange(36), data["action"]
                self.assertTrue(valid[index].all())
                p = probabilities(actor.logits(data["state"][:-1], valid))
                np.testing.assert_allclose(p[index], data["probability"], atol=1e-5)
                self.assertEqual(data["offsets"][-1], len(data["objects"]))
                self.assertEqual(len(data["offsets"]), 38)
                self.assertEqual(data["unit_offsets"][-1], len(data["units"]))
                self.assertEqual(len(data["unit_offsets"]), 38)
                self.assertTrue(data["truncated"][-1])
                self.assertFalse(data["terminated"].any())
                self.assertAlmostEqual(float(data["reward"].sum()), 36 * TICK, places=5)
                np.testing.assert_array_equal(
                    data["command"],
                    np.asarray(MOVES)[data["action"]]
                    + data["telemetry"][:-1, 4:6]
                    - data["telemetry"][:-1, 2:4],
                )
                replay = rollout(
                    Survival(42, wave=6, ticks=36, delay=1),
                    Trainer(42, version=4),
                    seed=1000042,
                    tracked=True,
                )
                for key in replay:
                    np.testing.assert_array_equal(data[key], replay[key])
            with self.assertRaises(FileExistsError):
                collect()

    def test_death_zeroes_last_bootstrap(self):
        trainer = Trainer(8, version=4)
        trainer.critic.fill(0.2)
        for death in (True, False):
            sim = Survival(6, ticks=1, delay=1)
            if death:
                sim.hp = 1
                sim.shots = [Projectile(*sim.hero, 0, 0, 5)]
            data = rollout(sim, trainer, seed=8, tracked=False)
            values = experience(trainer, data)[-1]
            if death:
                self.assertAlmostEqual(float(values[-1]), TICK, places=5)
            else:
                self.assertGreater(values[-1], TICK)

    def test_profile_splits_reused_ids_and_ignores_predictions(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            rows: list[dict] = [
                dict(
                    event="flight",
                    boss=None,
                    capture=i * 0.1,
                    shots=[[5, 80, 100 + 10 * i, 0, 100, 0]],
                    enemies=[],
                )
                for i in range(7)
            ]
            rows.append(
                dict(
                    event="flight",
                    boss=None,
                    capture=0.7,
                    shots=[[5, 190, 500, 0, 0, 0.1]],
                    enemies=[],
                )
            )
            rows.extend([dict(r, capture=r["capture"] + 2) for r in rows])
            (path / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            result = profile([path, path])
            self.assertEqual(result["recordings"], 1)
            self.assertEqual(result["groups"]["wave"]["shots_speed"]["n"], 2)
            self.assertEqual(result["groups"]["wave"]["shots_speed"]["p50"], 100)
