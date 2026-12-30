"""One-step, paired Wukong forecasts on one newly recorded attempt, without input."""

import json
from collections import Counter, defaultdict
from math import isclose
from time import perf_counter

import numpy as np

from rogue_bot.adapters.storage.volleys import frame_from_sample, segments
from rogue_bot.domain.time_attack import (
    BLINK_WINDOW,
    STEP,
    Controls,
    Motion,
    _forecast,
    _interval,
    _risk,
)

QUEUES = (50, 100, 150)
PROTECTIONS = (700, 450, 0)


def timings(values):
    if not values:
        return None
    return dict(
        n=len(values), **{f"p{p}": float(np.percentile(values, p)) for p in (50, 95, 99, 100)}
    )


def clock_origin(warmup):
    # Subtracting the start preserves the original float grid, but subsequent
    # additions on a small relative clock lose its rounding. Infer the narrowest
    # observed grid before the first decision. This is an estimate, not uptime.
    denominator = max(
        warmup[k].as_integer_ratio()[1] for k in ("elapsed", "capture", "recognized")
    )
    return 2**52 / denominator


def intersects(origin, move, hazards, protected):
    """Sweep to the destination and hold there. A blink never excuses a body hit."""
    x, y = origin
    dx, dy = move
    for hazard in hazards:
        start = 0 if hazard[4] >= 20 else max(0, protected)
        if start < STEP:
            phase = start / STEP
            if _risk(
                x + phase * dx,
                y + phase * dy,
                dx * (1 - phase),
                dy * (1 - phase),
                _interval([hazard], start, STEP - start),
            )[0]:
                return True
        start = max(start, STEP)
        if (
            start < STEP + 0.15
            and _risk(x + dx, y + dy, 0, 0, _interval([hazard], start, STEP + 0.15 - start))[0]
        ):
            return True
    return False


def chosen(frame, decision):
    if not decision.path:
        return (0, 0)
    return tuple(
        h + d - o
        for h, d, o in zip(frame.arena.hero, decision.path[0], decision.origin, strict=True)
    )


def forecast(frame, planning, current, waves):
    """Use only the two proposals and tracks available at the time of this decision."""
    if current.origin != waves.origin:
        raise ValueError("Mismatched command history")
    moves = [chosen(frame, d) for d in (current, waves)]
    for delay in QUEUES:
        onset = planning + delay / 1000
        hazards = _forecast(frame.arena, frame.shots, frame.enemies, onset)
        cache = {}
        for ms in PROTECTIONS:
            protected = 0
            if waves.protected_until is not None and ms:
                protected = max(0, waves.protected_until - BLINK_WINDOW + ms / 1000 - onset)
            pair = []
            for move in moves:
                key = (move, protected)
                if key not in cache:
                    cache[key] = intersects(current.origin, move, hazards, protected)
                pair.append(cache[key])
            yield delay, ms, pair


class Risk:
    def __init__(self):
        self.by = defaultdict(Counter)
        self.changes = []

    def add(self, frame_id, frame, planning, current, waves):
        scene = frame.arena.boss or "wave"
        guard = waves.guard or "none"
        for delay, ms, (a, b) in forecast(frame, planning, current, waves):
            keys = [f"protection_ms/{ms}"]
            if ms == 700:
                keys.extend([f"scene/{scene}", f"queue_ms/{delay}", f"guard/{guard}"])
                if a != b:
                    self.changes.append(
                        dict(
                            frame_id=frame_id,
                            delay=delay,
                            scene=scene,
                            guard=guard,
                            current=a,
                            waves=b,
                        )
                    )
            for key in keys:
                counts = self.by[key]
                counts["scenarios"] += 1
                counts["current"] += a
                counts["waves"] += b
                counts["avoided"] += a and not b
                counts["added"] += b and not a


def differences(row, frame, decision):
    def point(p):
        return list(p) if p is not None else None

    fields = dict(
        plan_origin=point(decision.origin),
        proposed=point(decision.proposed),
        nominal=point(decision.nominal),
        chosen=point(chosen(frame, decision)) if decision.path else None,
        path=[list(p) for p in decision.path],
        delta=point(decision.path[0]) if decision.path else None,
        source=decision.source,
        tactic=decision.tactic,
        effective_shelter=point(decision.effective_shelter),
        mask=list(decision.mask),
        guard=decision.guard,
    )
    mismatches = [k for k, v in fields.items() if row[k] != v]
    actual, replay = row["protected_until"], decision.protected_until
    if actual != replay and (
        actual is None or replay is None or not isclose(actual, replay, rel_tol=0, abs_tol=1e-8)
    ):
        mismatches.append("protected_until")
    return mismatches


class Telemetry:
    def __init__(self):
        self.held = None
        self.presses = []
        self.issues = Counter()
        self.skips = Counter()
        self.ms = defaultdict(list)
        self.offers = []
        self.started = False
        self.contacts = Counter()

    def event(self, row):
        if row["event"] in ("skill", "supplies"):
            self.offers.append(row)
        if row["event"] != "contact":
            return
        self.ms["rpc"].append(1000 * (row["finished"] - row["sent_at"]))
        if row["error"]:
            self.issues["failed_rpc"] += 1
        elif row["pressure"]:
            self.contacts["down" if self.held is None else "move"] += 1
            self.held = row["point"]
            self.presses.append(row)
            self.started = True
        else:
            self.contacts["up"] += 1
            if self.held != row["point"]:
                self.issues["unexpected_release"] += 1
            self.held = None

    def flight(self, row, decision):
        skip = row["skip_reason"]
        if skip:
            self.skips[skip] += 1
        if row["contact"] != self.held:
            self.issues["contact_state"] += 1
        if (
            skip in ("stale_frame", "blink_expired", "cancelled", "warmup")
            and self.held is not None
        ):
            self.issues["failed_release"] += 1
        capture = row["capture"]
        self.ms["recognize"].append(1000 * (row["recognized"] - capture))
        if decision:
            self.ms["plan"].append(1000 * (row["decided"] - row["planning"]))
        for press in self.presses:
            sent = press["sent_at"]
            age = sent - capture
            self.ms["capture_to_press"].append(1000 * age)
            if not decision or sent < row["decided"]:
                self.issues["unplanned_press"] += 1
            if age > 0.14:
                self.issues["stale_press"] += 1
            if decision and decision.send_by is not None and sent >= decision.send_by:
                self.issues["expired_press"] += 1
        self.presses.clear()
        if row["sent"]:
            self.ms["capture_to_motion"].append(1000 * (row["motion_at"] - capture))
        for response in row["responses"]:
            self.ms["visible"].append(response["delay_ms"])
            if not response["overlapping"]:
                self.ms["visible_single"].append(response["delay_ms"])


def dry_run(directory, policy, variants):
    """Repeat decisions on legacy development observations using their approximate clock."""
    result = {}
    for name, options in variants.items():
        replicas = [
            Motion(policy=policy, neural_boss=True, controls=Controls(**options))
            for _ in range(2)
        ]
        costs = []
        guards = Counter()
        for group in segments(directory):
            for pilot in replicas:
                pilot.reset(gap=True)
            for i, row in enumerate(group):
                frame = frame_from_sample(row)
                capture = frame.capture
                if not i:
                    for pilot in replicas:
                        pilot.warmup(frame.arena, capture)
                    continue
                decisions = []
                for pilot in replicas:
                    start = perf_counter()
                    decision = pilot.plan(
                        frame.arena, frame.shots, frame.enemies, capture, capture + 0.025
                    )
                    costs.append(1000 * (perf_counter() - start))
                    decisions.append(decision)
                    if row["sent"] and row["delta"]:
                        pilot.sent(frame.arena.hero, tuple(row["delta"]), row["elapsed"])
                if decisions[0] != decisions[1]:
                    raise ValueError("Non-reproducible decisions")
                guards[decisions[0].guard or "none"] += 1
        if not costs:
            raise ValueError("No decisions to replay")
        result[name] = dict(decisions=len(costs) // 2, guards=guards, plan_ms=timings(costs))
    return result


def replay(directory, policy, variants, actual):
    """Condition both pilots on executed commands, never on a future flight or response."""
    pilots = {
        name: Motion(policy=policy, neural_boss=True, controls=Controls(**options))
        for name, options in variants.items()
    }
    risk = Risk()
    telemetry = Telemetry()
    errors = telemetry.issues
    mismatches = []
    guards = defaultdict(Counter)
    changes = confirmed = 0
    generation = None
    base = None
    with (directory / "samples.jsonl").open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            if row["event"] == "flight" and base is None:
                base = clock_origin(row)
            if base is not None and row["event"] in ("flight", "contact"):
                for key in (
                    "capture",
                    "recognized",
                    "planning",
                    "decided",
                    "motion_at",
                    "protected_until",
                    "sent_at",
                    "finished",
                ):
                    if row.get(key) is not None:
                        row[key] += base
            if row["event"] != "flight":
                telemetry.event(row)
                if row["event"] in ("skill", "supplies"):
                    for pilot in pilots.values():
                        pilot.reset()
                continue
            frame = frame_from_sample(row)
            arena = frame.arena
            if row["skip_reason"] == "warmup":
                for pilot in pilots.values():
                    pilot.reset(gap=generation == row["generation"])
                    pilot.warmup(arena, frame.capture)
                generation = row["generation"]
                confirmed += pilots["waves"].blink.hit == frame.capture
                telemetry.flight(row, None)
                continue
            if generation != row["generation"]:
                errors["missing_warmup"] += 1
            decisions = {}
            for name, pilot in pilots.items():
                start = perf_counter()
                decision = pilot.plan(
                    arena, frame.shots, frame.enemies, frame.capture, row["planning"]
                )
                telemetry.ms["replay_" + name].append((perf_counter() - start) * 1000)
                decisions[name] = decision
                guards[name][decision.guard or "none"] += 1
            confirmed += pilots["waves"].blink.hit == frame.capture
            current, waves = decisions["current"], decisions["waves"]
            changes += current.path[:1] != waves.path[:1]
            risk.add(row["frame_id"], frame, row["planning"], current, waves)
            recorded = decisions[actual]
            if diff := differences(row, frame, recorded):
                errors["replay_mismatch"] += 1
                mismatches.append(dict(frame_id=row["frame_id"], fields=diff))
            if row["sent"] and row.get("motion_at") is None:
                errors["missing_motion_at"] += 1
                break
            telemetry.flight(row, recorded)
            for pilot in pilots.values():
                if row["sent"]:
                    pilot.sent(arena.hero, tuple(row["delta"]), row["motion_at"])
                elif row["contact"] is None:
                    pilot.reset()
    if telemetry.held is not None:
        errors["unreleased"] += 1
    ms = {k: timings(values) for k, values in telemetry.ms.items()}
    for key in ("plan", "replay_current", "replay_waves"):
        if key in ms and ms[key]["p99"] > 15:
            errors["slow_" + key] += 1
    return dict(
        started=telemetry.started,
        replay_clock_base=base,
        issues=errors,
        timings_ms=ms,
        contacts=telemetry.contacts,
        skips=telemetry.skips,
        offers=telemetry.offers,
        guards=guards,
        flashes=confirmed,
        mismatches=mismatches,
        changed_actions=changes,
        risk=risk.by,
        risk_changes=risk.changes,
    )
