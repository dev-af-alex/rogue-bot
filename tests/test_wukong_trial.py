import hashlib
import json
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import VideoFrame
from rogue_bot.adapters.device.drag import Drag
from rogue_bot.adapters.storage.time_attack import TrainingLog
from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.application.time_attack import play
from rogue_bot.domain.time_attack import Arena, Controls, Decision, Motion, Track
from rogue_bot.domain.time_attack_sim import VolleyFrame
from tools.audit_wukong import Telemetry, clock_origin, forecast, intersects, replay
from tools.confirm_wukong import PILOTS
from tools.swipe_wukong import Review
from tools.trial_wukong import audit, protocol, series

VARIANTS = {name: asdict(options) for name, options in PILOTS.items()}


class TrialTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_sweep_pause_partial_blink_and_bodies(self):
        origin = (160, 530)
        move = (36, 0)
        shot = (178, 530, 0, 0, 12)
        self.assertTrue(intersects(origin, move, [shot], 0))
        self.assertTrue(intersects(origin, move, [shot], 0.06))
        self.assertFalse(intersects(origin, move, [shot], 0.13))
        body = (*shot[:4], 23)
        self.assertTrue(intersects(origin, move, [body], 0.7))
        paused = (196, 530, 0, 0, 12)
        self.assertTrue(intersects(origin, move, [paused], 0.20))
        self.assertFalse(intersects(origin, move, [paused], 0.30))

    def test_identical_exposure_and_clock_for_both_pilots(self):
        hero = (160, 530)
        arena = Arena(hero)
        shot = Track(1, hero, 0, 0, 0, 2)
        frame = VolleyFrame(0, arena, (shot,), ())
        still = Decision(hero, "wave", ((0, 0),))
        blink = replace(still, protected_until=0.70, path=((36, 0),))
        pairs = {(delay, ms): pair for delay, ms, pair in forecast(frame, 0.2, still, blink)}
        self.assertEqual(len(pairs), 9)
        self.assertEqual(pairs[50, 700], [False, False])
        self.assertEqual(pairs[50, 450], [True, False])
        self.assertEqual(pairs[50, 0], [True, True])
        self.assertEqual(pairs[150, 0], [True, True])

    def test_wave_exits_can_turn_a_safe_climb_into_a_crossing(self):
        frame = VolleyFrame(
            0.0,
            Arena((159, 525)),
            (
                Track(0, (109, 465), 180, 300, 0.0, 3),
                Track(1, (159, 465), 120, 240, 0.0, 3),
            ),
            (),
        )
        plans = [
            Motion(controls=PILOTS[name]).plan(frame.arena, frame.shots, (), 0.0, 0.025)
            for name in ("current", "waves")
        ]
        self.assertEqual(plans[1].guard, "exits")
        self.assertEqual([p.path[0] for p in plans], [(0, -36), (0, 36)])
        pairs = [pair for _, ms, pair in forecast(frame, 0.025, *plans) if ms == 700]
        self.assertEqual(pairs, [[False, True]] * 3)
        guarded = Motion(controls=replace(PILOTS["waves"], swipe_guard=True)).plan(
            frame.arena, frame.shots, (), 0.0, 0.025
        )
        self.assertEqual(guarded.path, plans[0].path)
        self.assertEqual(guarded.guard, "exit_veto")

    def test_swipe_guard_sees_the_pause_and_corrects_the_command_once(self):
        hero = (146, 525)
        arena = Arena(hero, boss="Bat Queen")
        shots = (Track(1, (159, 460), 0, 200, 0, 5),)
        frame = VolleyFrame(0.0, arena, shots, ())
        scores = {(0, 0): 1.0, (36, 0): 0.0}

        def step(guard, scene=arena, enemies=()):
            pilot = Motion(
                neural_boss=True, policy=lambda *_: scores, controls=Controls(swipe_guard=guard)
            )
            pilot.sent(hero, (20, 0), -0.05)
            return pilot.plan(scene, shots, enemies, 0, 0.025)

        old, new = step(False), step(True)
        self.assertEqual(old.origin, (159, 525))
        self.assertEqual(old.path, ((13, 0),))
        self.assertEqual(new.proposed, new.nominal)
        self.assertEqual(new.nominal, (0, 0))
        self.assertEqual(new.path, ((49, 0),))
        self.assertEqual(new.guard, "swipe")
        pairs = [pair for _, ms, pair in forecast(frame, 0.025, old, new) if ms == 700]
        self.assertEqual(pairs, [[True, False]] * 3)
        review = Review()
        review(
            dict(planning=0.025, frame_id=1),
            frame,
            dict(current=old, waves=old, guarded=new),
            False,
        )
        review(dict(frame_id=2), replace(frame, capture=0.2), {}, True)
        self.assertEqual(review.totals["guarded"]["better"], 1)
        self.assertEqual(review.totals["guarded"]["worse"], 0)
        self.assertEqual(review.windows[2][0]["before_ms"], 200)
        self.assertEqual(review.windows[2][0]["guarded"]["move"], (36, 0))
        self.assertEqual(step(True, replace(arena, warnings=((190, 525),))).path, old.path)
        for boss in ("Lantern Demon", "Boss"):
            self.assertEqual(step(True, replace(arena, boss=boss)).path, old.path)
        body = Track(2, (195, 525), 0, 0, 0, 5)
        self.assertEqual(step(True, enemies=(body,)).path, old.path)
        del scores[(36, 0)]
        self.assertEqual(step(True).path, old.path)

    def test_existing_body_overlap_does_not_hide_an_escape_from_projectiles(self):
        hero = (159, 525)
        pilot = Motion(
            neural_boss=True,
            policy=lambda *_: {(0, 0): 1.0, (36, 0): 0.0},
            controls=Controls(swipe_guard=True),
        )
        pilot.sent(hero, (36, 0), -0.05)
        step = pilot.plan(
            Arena(hero, boss="Bat Queen"),
            (Track(1, (182, 460), 0, 200, 0, 5),),
            (Track(2, (149, 525), 0, 0, 0, 5),),
            0,
            0.025,
        )
        self.assertEqual(step.origin, (182, 525))
        self.assertEqual(step.path, ((59, 0),))
        self.assertEqual(step.guard, "swipe")

    def test_stale_and_expired_press_are_separate_from_a_safe_skip(self):
        telemetry = Telemetry()
        row = dict(
            skip_reason="stale_frame",
            contact=None,
            capture=1.0,
            recognized=1.02,
            planning=1.03,
            decided=1.04,
            sent=False,
            responses=[],
        )
        decision = Decision(
            (155, 525), "wave", ((0, 0),), override="blink", protected_until=1.4
        )
        telemetry.flight(row, decision)
        self.assertFalse(telemetry.issues)
        telemetry.event(
            dict(
                event="contact",
                sent_at=1.16,
                finished=1.17,
                error=None,
                pressure=512,
                point=[90, 530],
            )
        )
        telemetry.flight(row, decision)
        self.assertEqual(
            set(telemetry.issues),
            {"stale_press", "expired_press", "failed_release", "contact_state"},
        )

    def test_exact_record_replay_and_corrupted_proposal(self):
        phone = Mock()
        image = np.zeros((693, 318, 3), dtype=np.uint8)

        def frame():
            phone.last = VideoFrame(image, phone.frame.call_count, monotonic(), 1)
            return image

        phone.frame.side_effect = frame
        phone._guard_input_frame.side_effect = lambda: (None, phone.last)
        policy = Mock(return_value={(24, 0): 1.0, (-24, 0): 0.0})
        arena = Arena((159, 525), boss="Bat Queen", hp_width=33)
        with (
            closing(TrainingLog(self.root)) as log,
            patch.object(vision, "ready", return_value=True),
            patch.object(
                vision,
                "observe",
                side_effect=[arena, arena, replace(arena, damage_flash=True, hp_width=31)],
            ),
        ):
            drag = Drag(
                phone, lambda point, pressure: log.contact(point, pressure, monotonic())
            )
            play(
                phone,
                lambda: log.stats["frames"] == 3,
                drag=drag,
                training=log,
                policy=policy,
                neural_boss=True,
                controls=PILOTS["waves"],
            )
        result = replay(log.directory, policy, VARIANTS, "waves")
        self.assertFalse(result["issues"])
        self.assertEqual(result["flashes"], 1)
        self.assertEqual(result["risk"]["protection_ms/700"]["scenarios"], 6)
        self.assertEqual(result["contacts"]["down"], result["contacts"]["up"])
        source = log.directory / "samples.jsonl"
        events = list(map(json.loads, source.read_text().splitlines()))
        first = next(event for event in events if event.get("sent"))
        first["proposed"] = [0, 0]
        source.write_text("".join(json.dumps(e) + "\n" for e in events))
        result = replay(log.directory, policy, VARIANTS, "waves")
        self.assertEqual(result["mismatches"], [dict(frame_id=2, fields=["proposed"])])

    def trial(self):
        source = self.root / "source.json"
        source.write_text(
            json.dumps(
                dict(
                    actor_sha256="v5",
                    split_sha256="dev",
                    pilots=VARIANTS,
                    neural_boss=True,
                    primary="",
                    fallback="",
                    ci="",
                    promotion="",
                    latency="",
                )
            )
        )
        plan = protocol(source, 104800)
        self.assertEqual(plan, protocol(source, 104800))
        rows = []
        for i, name in enumerate(["current", *(p for block in plan["blocks"] for p in block)]):
            metadata = dict(
                controller="neural_boss",
                weights={"default": {"version": 5, "sha256": "v5"}},
                config=dict(
                    capture="grpc", deadline_seconds=900, compensate=True, **VARIANTS[name]
                ),
                game_version="game",
                event_version="event",
                emulator_profile="avd",
                talents=None,
                source_sha256="code",
            )
            result = "8:00.0" if not i else ("5:00.0" if name == "waves" else "4:00.0")
            catalog = dict(
                id=str(i), samples_sha256=str(i), issues={}, result=result, metadata=metadata
            )
            rows.append(
                dict(
                    catalog=catalog,
                    pilot=name,
                    started=True,
                    issues={},
                    risk={"protection_ms/700": {"current": 3, "waves": 2}},
                )
            )
        return plan, rows

    def test_exclude_check_and_only_compare_after_five_pairs(self):
        plan, rows = self.trial()
        self.assertNotIn("paired_success", series(plan, rows[:-1]))
        result = series(plan, rows)
        self.assertEqual(result["check"]["observed_max"], 480)
        self.assertEqual(result["scores"]["current"]["starts"], 5)
        self.assertEqual(result["paired_success"]["delta"], 0)
        self.assertEqual(result["paired_capped_seconds"]["ci95"], [60, 60])
        rows[1]["catalog"]["result"] = None
        result = series(plan, rows)
        self.assertEqual(result["scores"]["current"]["missing"], 1)
        self.assertEqual(result["paired_success"]["n"], 5)
        self.assertEqual(result["paired_capped_seconds"]["n"], 4)
        rows[1]["started"] = False
        result = series(plan, rows)
        self.assertEqual(result["scores"]["current"]["launch_errors"], 1)
        self.assertNotIn("paired_success", result)

    def test_order_duplicate_conditions_and_risk(self):
        plan, rows = self.trial()
        for group in ([rows[0], rows[2]], [rows[0], rows[0]], rows + [rows[1]]):
            with self.assertRaises(ValueError):
                series(plan, group)
        rows[0]["risk"]["protection_ms/700"]["waves"] = 4
        self.assertTrue(series(plan, rows)["issues"]["0"]["independent_risk"])
        rows[1]["catalog"]["metadata"]["talents"] = ["second"]
        with self.assertRaises(ValueError):
            series(plan, rows)

    def test_split_hash_matches_step_nine_canonical_json(self):
        split = self.root / "split.json"
        split.write_text('{"z": true, "a": []}\n')
        expected = hashlib.sha256(b'{"a": [], "z": true}').hexdigest()
        plan = dict(split_sha256=expected, actor_sha256="changed")
        with self.assertRaisesRegex(ValueError, "Changed weights"):
            audit(plan, split, split, self.root)

    def test_restore_monotonic_precision_from_first_warmup(self):
        start = 107900.0
        row = dict(capture=0.125, recognized=0.125 + 2**-36, elapsed=0.25)
        base = clock_origin(row)
        self.assertEqual(base, 65536)
        self.assertEqual((start + 0.075) - start, (base + 0.075) - base)
        self.assertNotEqual((start + 0.075) - start, 0.075)

    def test_linked_result_counts_once_and_preserves_the_original_failure(self):
        plan, rows = self.trial()
        check, tail = rows[:2]
        check["catalog"]["result"] = None
        check["issues"] = {"incomplete": 1}
        tail["catalog"].update(previous="0", result="0:00.0")
        tail["catalog"]["metadata"]["source_sha256"] = "fix"
        check["continuation"] = tail
        result = series(plan, [check])
        self.assertEqual(result["check"]["starts"], 1)
        self.assertEqual(result["check"]["observed_max"], 0)
        self.assertEqual(result["issues"]["0"], {"incomplete": 1, "changed_continuation": True})
        self.assertEqual(result["scores"]["current"]["starts"], 0)
        with self.assertRaises(ValueError):
            series(plan, [check, tail])
        tail["catalog"]["previous"] = "unrelated"
        with self.assertRaises(ValueError):
            series(plan, [check])
