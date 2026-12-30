import json
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.capture import VideoFrame
from rogue_bot.adapters.device.drag import Drag
from rogue_bot.adapters.storage.time_attack import TrainingLog
from rogue_bot.adapters.storage.volleys import frame_from_sample
from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.application.time_attack import play
from rogue_bot.domain.time_attack import (
    MOVES,
    Arena,
    Blink,
    Controls,
    Motion,
    Pacing,
    Track,
    Tracker,
    choose_skill,
)
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME
from tests.test_time_attack import battlefield
from tools.catalog_wukong import attempt
from tools.control_wukong import Pilot, edge
from tools.crossfire_wukong import edge_case, episode


class ControllerTest(unittest.TestCase):
    def test_swipe_guard_preserves_last_exit_including_forced_descent(self):
        controls = Controls(wave_exits=True, blink=True, swipe_guard=True)
        for rescue in (False, True):
            with self.subTest(rescue=rescue):
                result = edge(controls, rescue)
                self.assertEqual(result["damage"], 0)
                if rescue:
                    self.assertGreater(result["commands"][0][1], 0)

    def test_descending_wall_and_forced_descent(self):
        for rescue in (False, True):
            with self.subTest(rescue=rescue):
                sim = edge_case(rescue=rescue)
                pilot = Motion(controls=Controls(exits=True))
                while not sim.done:
                    arena, shots = sim.observe()
                    plan = pilot.plan(arena, shots, (), sim.now, sim.now + FRAME_AGE)
                    command = plan.path[0]
                    if not sim.tick and rescue:
                        self.assertGreater(command[1], 0)
                    pilot.sent(sim.hero, command, sim.now + SEND_TIME)
                    sim.step(command)
                self.assertEqual(sim.hp, sim.maximum)

    def test_pacing_cadence_and_skill_strategy_are_independent(self):
        queen = Arena((159, 525), boss="Bat Queen", hp_width=33)
        pace = Pacing("adaptive")
        self.assertEqual(pace.update(queen), "stall")
        low = replace(queen, hp_width=20)
        self.assertEqual(pace.update(low, now=0.1), "stall")
        self.assertEqual(pace.update(low, now=0.8), "finish")
        self.assertEqual(Pacing().update(low), "stall")
        self.assertEqual(Pacing("fast").update(queen), "finish")
        self.assertEqual(Pacing("fast").update(replace(queen, warnings=((159, 520),))), "evade")
        offer = ("Max HP", "Attack")
        self.assertEqual(choose_skill(offer, hp_width=33), 0)
        self.assertEqual(choose_skill(offer, hp_width=33, strategy="attack"), 1)
        self.assertEqual(choose_skill(offer, hp_width=20, strategy="attack"), 0)

    def test_first_two_keeps_aim_off_after_damage_but_yields_to_danger(self):
        pilot = Motion(controls=Controls(tempo="first-two"))
        for boss in ("Bat Queen", "Thunder Owl King"):
            field = Arena((159, 545), boss=boss, boss_center=(159, 220), hp_width=33)
            current = Pacing()
            for width in [33] * 10 + [15] * 18:
                hit = replace(field, hp_width=width)
                current.update(hit)
                self.assertEqual(pilot.pacing.update(hit), "stall")
            self.assertEqual(current.update(hit), "finish")
            self.assertNotEqual(pilot.plan(hit, (), (), 0, 0).path[0][0], 0)
            shot = Track(1, (159, 510), 0, 220, 0, 2)
            self.assertEqual(pilot.plan(hit, (shot,), (), 0, 0).tactic, "evade")
            self.assertEqual(pilot.pacing.update(replace(hit, warnings=(hit.hero,))), "evade")
            self.assertEqual(pilot.pacing.update(hit), "stall")

        demon = replace(field, boss="Lantern Demon", boss_center=(90, 220))
        attack = pilot.plan(demon, (), (), 0, 0)
        self.assertEqual(attack.tactic, "finish")
        self.assertLess(attack.path[0][0], 0)
        circle = replace(demon, shelter=(235, 510))
        self.assertEqual(pilot.plan(circle, (), (), 0, 0).tactic, "shelter")
        for boss in ("Frost Dragon", "Boss"):
            self.assertEqual(pilot.pacing.update(replace(field, boss=boss)), "finish")
        self.assertEqual(pilot.pacing.update(Arena(field.hero)), "wave")

    def test_survival_priorities_and_homing_after_two_supplies(self):
        names = ("Fireworks", "Frost Crescent", "Max HP")
        self.assertEqual(choose_skill(names, {"Max HP": 2}, 33, strategy="survival"), 2)
        self.assertEqual(choose_skill(names, {"Max HP": 3}, 15, strategy="survival"), 1)
        self.assertEqual(choose_skill(("Attack", "Fireworks"), strategy="survival"), 1)
        for weapon in ("Lightning Chain", "Peach Missiles"):
            offer = (weapon, "Fire Rate")
            for count in (0, 1, 2):
                pick = choose_skill(
                    offer, hp_width=12, supplies_taken=count, strategy="survival"
                )
                self.assertEqual(pick, int(count < 2))
        self.assertEqual(choose_skill(("Attack", "Second Wind"), strategy="survival"), 1)

    def test_survival_prefers_second_wind_over_weapons_at_half_health(self):
        names = ("Staff Shot", "Second Wind", "Fireworks")
        levels = {"Max HP": 1, "Staff Shot": 1, "Fireworks": 2}
        self.assertEqual(choose_skill(names, levels, 10, strategy="survival"), 1)
        frost = ("Frost Crescent", "Second Wind", "Fireworks")
        self.assertEqual(choose_skill(frost, levels, 16, strategy="survival"), 1)
        for width in (0, 17, 33):
            self.assertEqual(choose_skill(frost, levels, width, strategy="survival"), 0)
        heal = ("Second Wind", "Max HP", "Fireworks")
        self.assertEqual(choose_skill(heal, levels, 10, strategy="survival"), 1)

    def test_seeded_offers_and_legacy_loadouts(self):
        for strategy in ("current", "attack", "survival"):
            a, b = [episode("train", 0, wave=24, skills=strategy).sim for _ in range(2)]
            self.assertTrue(a.offers)
            self.assertEqual(a.offers, b.offers)
            for _, offer, chosen, levels in a.offers:
                self.assertIn(chosen, offer)
                self.assertIn(chosen, levels)
                self.assertLessEqual(max(levels.values()), 3)
                self.assertLessEqual(len(levels), 5)
        self.assertFalse(episode("train", 0, wave=24).sim.offers)

    def test_signed_red_on_both_edges_requires_verified_arena(self):
        image = vision._small(battlefield())
        for left, right, expected in [(40, 40, True), (-50, 90, False), (41, 39, False)]:
            image[130:490, :8] = (80, 0, 80 + left)
            image[130:490, -8:] = (80, 0, 80 + right)
            arena = vision.observe(image)
            assert arena
            self.assertEqual(arena.damage_flash, expected)
        image[59, 271] = 0
        self.assertIsNone(vision.observe(image))

    def test_only_confirmed_hits_and_no_extension_from_repeated_flashes(self):
        flash = Arena((159, 525), hp_width=31, damage_flash=True)
        for kwargs in (
            dict(boss="Boss"),
            dict(boss="Lantern Demon"),
            dict(shelter=(90, 470)),
            {},
        ):
            tracker = Blink()
            observation = replace(flash, **kwargs)
            self.assertIsNone(tracker.observe(observation, 0))
            self.assertIsNone(tracker.observe(replace(observation, hp_width=32), 0.05))
            self.assertIsNone(tracker.observe(replace(observation, hp_width=0), 0.10))
            self.assertIsNone(tracker.observe(replace(observation, damage_flash=False), 0.15))
            until = tracker.observe(observation, 0.2)
            if kwargs:
                self.assertIsNone(until)
            else:
                assert until is not None
                self.assertAlmostEqual(until, 0.9)
                for i in range(1, 10):
                    tracker.observe(replace(observation, hp_width=31 - i), 0.2 + i * 0.1)
                    self.assertEqual(tracker.hit, 0.2)
                next_hit = tracker.observe(replace(observation, hp_width=20), 1.2)
                assert next_hit is not None
                self.assertAlmostEqual(next_hit, 1.9)

    def test_blink_requires_clear_landing_and_respects_shelter_and_deadline(self):
        flash = Arena((159, 525), shots=((159, 525),), hp_width=30, damage_flash=True)

        def plan(arena=flash, decision=0.075, enemies=()):
            pilot = Motion(controls=Controls(blink=True))
            pilot.warmup(replace(arena, hp_width=33), 0)
            return pilot.plan(
                arena, Tracker().update(arena.shots, 0.05), enemies, 0.05, decision
            )

        step = plan()
        self.assertEqual(step.guard, "blink")
        self.assertEqual(step.nominal, (0, 0))
        self.assertEqual(step.path, ((0, -18),))
        self.assertIsNone(plan(decision=0.47).guard)
        self.assertIsNone(plan(replace(flash, warnings=((160, 520),))).guard)
        self.assertIsNone(plan(enemies=(Track(1, flash.hero, 0, 0, 0.05),)).guard)
        blocked = tuple((159 + dx, 525 + dy) for dx, dy in MOVES)
        self.assertIsNone(plan(replace(flash, shots=blocked)).guard)
        shelter = plan(replace(flash, boss="Lantern Demon", shelter=(87, 475)))
        self.assertEqual(shelter.guard, "shelter")
        self.assertIsNone(shelter.protected_until)

    def test_long_gap_cancels_blink_but_cannot_extend_it_with_a_second_flash(self):
        pilot = Motion(controls=Controls(blink=True))
        healthy = Arena((159, 525), hp_width=33, shots=((159, 525),))

        def plan(t, width, flash=False):
            arena = replace(healthy, hp_width=width, damage_flash=flash)
            return pilot.plan(arena, Tracker().update(arena.shots, t), (), t, t + 0.025)

        pilot.warmup(healthy, 0)
        first = plan(0.05, 31, True)
        assert first.send_by is not None
        self.assertAlmostEqual(first.send_by, 0.465)
        pilot.reset(gap=True)
        pilot.warmup(replace(healthy, hp_width=31), 0.70)
        repeated = plan(0.75, 30, True)
        plan(0.90, 31)
        late = plan(1.06, 31)
        for step in (late, repeated):
            self.assertIsNone(step.guard)
            self.assertIsNone(step.protected_until)
            self.assertIsNone(step.send_by)
        self.assertEqual(plan(1.11, 29, True).guard, "blink")

    def test_scene_change_cancels_permission_without_resetting_cooldown(self):
        pilot = Motion(controls=Controls(blink=True))
        healthy = Arena((159, 525), hp_width=33)
        pilot.warmup(healthy, 0)
        pilot.plan(replace(healthy, hp_width=32, damage_flash=True), (), (), 0.05, 0.075)
        queen = replace(healthy, boss="Bat Queen")
        pilot.warmup(queen, 0.1)
        repeat = replace(queen, hp_width=31, damage_flash=True)
        self.assertIsNone(pilot.plan(repeat, (), (), 0.15, 0.175).protected_until)

    def test_blink_preserves_deadline_but_releases_input_during_brief_loss(self):
        arena = Arena((159, 525), hp_width=33)
        flash = replace(arena, hp_width=31, damage_flash=True)
        for gap, at, active in [(True, 0.2, True), (False, 0.2, False), (True, 0.4, False)]:
            m = Motion(controls=Controls(blink=True))
            m.warmup(arena, 0)
            m.plan(flash, (), (), 0.05, 0.075)
            m.sent(arena.hero, (24, 0), 0.09)
            m.reset(gap=gap)
            self.assertIsNone(m.pending)
            m.warmup(arena, at)
            d = m.plan(arena, (), (), at + 0.05, at + 0.075)
            self.assertEqual(d.protected_until is not None, active)

    def test_flash_after_brief_gap_compares_only_recent_verified_widths(self):
        healthy = Arena((159, 525), hp_width=33)
        hit = replace(healthy, damage_flash=True, hp_width=32)
        for gap, at, active in [(True, 0.15, True), (True, 0.25, False), (False, 0.15, False)]:
            m = Motion(controls=Controls(blink=True))
            m.warmup(healthy, 0)
            m.reset(gap=gap)
            m.warmup(hit, at)
            d = m.plan(replace(hit, damage_flash=False), (), (), at + 0.05, at + 0.075)
            self.assertEqual(d.protected_until is not None, active)

    def test_episode_warmup_and_blink(self):
        trial = episode("train", 0, ticks=12)
        pilot = Pilot(Motion(controls=Controls(blink=True)))
        self.assertIsNone(pilot.step(trial))
        self.assertIsNotNone(pilot.step(trial))
        trial.sim._damage("contact", 12)
        for tick in range(6):
            action = pilot.step(trial)
            if tick in (2, 3, 4):
                self.assertIsNone(action)
                self.assertIsNone(pilot.motion.pending)
            else:
                assert action and action.protected_until is not None
                self.assertAlmostEqual(action.protected_until, 0.8)

    def test_live_blink_rechecks_stream_and_deadline_even_after_down(self):
        for changed, expired in [(False, False), (True, False), (False, True)]:
            with self.subTest(changed=changed, expired=expired):
                self.simulate_blink(changed, expired)

    def simulate_blink(self, changed, expired):
        hp = Arena((159, 525), hp_width=33)
        flash = replace(hp, damage_flash=True, hp_width=30, shots=(hp.hero,))
        hit = replace(flash, damage_flash=False)
        observations = [hp, flash, None, None, hit, None, None, replace(hit, shots=()), hit]
        if expired:
            observations.extend((replace(hit, shots=()), replace(flash, hp_width=29)))
        phone = Mock()
        image = vision._small(battlefield())
        now = 0.0
        events = []

        def frame():
            nonlocal now
            seq = phone.frame.call_count
            now = seq * 0.05 + (0.08 if expired and seq > 11 else 0)
            phone.last = VideoFrame(image, seq, now, 2 if changed and seq >= 7 else 1)
            return image

        def focus():
            nonlocal now
            if expired and phone.frame.call_count == 11 and drag.point is not None:
                now += 0.08

        def send(point, pressure):
            events.append((phone.frame.call_count, pressure))
            log.contact(point, pressure, now)

        phone.frame.side_effect = frame
        phone._verify_input_focus.side_effect = focus
        phone._guard_input_frame.side_effect = lambda: (None, phone.last)
        drag = Drag(phone, send)
        with (
            TemporaryDirectory() as root,
            patch("rogue_bot.application.time_attack.monotonic", side_effect=lambda: now),
            patch("rogue_bot.adapters.storage.time_attack.monotonic", side_effect=lambda: now),
            patch("rogue_bot.adapters.device.drag.monotonic", side_effect=lambda: now),
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", side_effect=observations),
            patch.object(vision, "supplies", return_value=False),
            patch.object(vision, "skills", return_value=None),
            patch.object(vision, "result", return_value=None),
        ):
            with closing(TrainingLog(Path(root))) as log:
                play(
                    phone,
                    lambda: log.stats["frames"] == (7 if expired else 5),
                    drag=drag,
                    training=log,
                    controls=Controls(blink=True, swipe_guard=True),
                )
            rows = [
                r
                for r in map(
                    json.loads, (log.directory / "samples.jsonl").read_text().splitlines()
                )
                if r["event"] == "flight"
            ]
            self.assertEqual(attempt(log.directory)["issues"], {})
            self.assertEqual([r["sequence"] for r in rows[:5]], [3, 4, 7, 10, 11])
            self.assertTrue(frame_from_sample(rows[1]).arena.damage_flash)
            self.assertEqual(rows[1]["guard"], "blink")
            self.assertEqual(rows[1]["nominal"], [0, 0])
            self.assertNotEqual(rows[1]["chosen"], rows[1]["nominal"])
            self.assertEqual(rows[4]["protected_until"] is None, changed)
            self.assertEqual([seq for seq, p in events if p and seq < 11], [4, 4])
            self.assertIn((5, 0), events)
            if expired:
                self.assertEqual(rows[4]["skip_reason"], "blink_expired")
                self.assertFalse(rows[4]["sent"])
                self.assertEqual([e for e in events if e[0] == 11], [(11, 512), (11, 0)])
                self.assertTrue(rows[-1]["damage_flash"])
                self.assertIsNone(rows[-1]["protected_until"])
                self.assertIsNone(rows[-1]["guard"])
            self.assertIsNone(drag.point)

    def test_skill_strategies_record_verified_offers_only(self):
        for strategy, names in (
            ("attack", ("Max HP", "Attack", "XP Boost")),
            ("survival", ("Cloud Orbs", "Fireworks", "Peach Missiles")),
        ):
            with self.subTest(strategy=strategy):
                self.check_skill_offer(strategy, names)

    def check_skill_offer(self, strategy, names):
        for verified in (True, False):
            phone, training = Mock(), Mock()
            with (
                patch.object(vision, "ready", return_value=True),
                patch.object(vision, "observe", return_value=None),
                patch.object(vision, "supplies", return_value=False),
                patch.object(
                    vision, "skills", side_effect=[names, names if verified else None]
                ),
            ):
                play(
                    phone,
                    lambda: phone.tap.called or (not verified and phone.frame.call_count >= 4),
                    report=Mock(),
                    drag=Mock(),
                    training=training,
                    controls=Controls(skills=strategy),
                )
            self.assertEqual(phone.tap.called, verified)
            self.assertEqual(training.event.called, verified)
            if verified:
                self.assertEqual(phone.tap.call_args.args, ((159, 250), False))
                training.event.assert_called_once_with(
                    "skill",
                    name=names[1],
                    offer=names,
                    point=(159, 250),
                    levels={names[1]: 1},
                    strategy=strategy,
                )

    def test_long_scores_pair_by_scenario_and_ignore_early_cutoffs(self):
        from tools.control_wukong import long_scores

        rows = [dict(index=1, ticks=9600, died=True), dict(index=0, ticks=9499, died=True)]
        baseline = {0: rows[1], 1: rows[0]}
        self.assertEqual(long_scores(rows, baseline)["delta_480"]["ci95"], [0, 0])
        self.assertNotIn(
            "delta_480", long_scores(rows, {0: dict(rows[1], died=False), 1: rows[0]})
        )
