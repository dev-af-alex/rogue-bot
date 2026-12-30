"""Offline delayed-path teacher and paired comparison against the step 7 planner."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from rogue_bot.adapters.dodge import ACTIONS
from rogue_bot.domain.time_attack import MOVES, Motion, _forecast, _interval, _risk
from rogue_bot.domain.time_attack_sim import TICK
from tools.boss_wukong import DAMAGE
from tools.control_wukong import VARIANTS, Pilot
from tools.crossfire_wukong import episode

WAVES = (6, 12, 13, 18, 24)
ENDPOINTS = ACTIONS[:, None, :] + ACTIONS[None, :, :]


def clear(start, moves, hazards):
    """Vectorized swept clearance for all paths over one time interval."""
    ox, oy, vx, vy, r = np.asarray(hazards).T
    rx = ox - start[..., 0, None]
    ry = oy - start[..., 1, None]
    ux = vx - moves[..., 0, None]
    uy = vy - moves[..., 1, None]
    t = np.clip(-(rx * ux + ry * uy) / np.maximum(ux**2 + uy**2, 1e-8), 0, 1)
    return (((rx + t * ux) ** 2 + (ry + t * uy) ** 2) >= r**2).all(axis=-1)


def routes(origin, hazards):
    """Count second moves safe for ALL three delays and a 200 ms stop."""
    x, y = origin
    local = [
        h
        for h in hazards
        if abs(x - h[0]) <= 72 + h[4] + 3 * abs(h[2])
        and abs(y - h[1]) <= 72 + h[4] + 3 * abs(h[3])
    ]
    if not local:
        return None
    mid = ACTIONS + origin
    ends = ENDPOINTS + origin
    first = ((mid >= (50, 414)) & (mid <= (270, 608))).all(axis=-1)
    safe = ((ends >= (50, 414)) & (ends <= (270, 608))).all(axis=-1)
    for lag in (0, TICK, 2 * TICK):
        first &= clear(np.asarray(origin), ACTIONS, _interval(local, lag, TICK))
        safe &= clear(mid[:, None, :], ACTIONS, _interval(local, lag + TICK, TICK))
    safe &= clear(ends, np.zeros(2), _interval(local, 2 * TICK, 0.2 + 2 * TICK))
    return safe.sum(axis=1) * first


class Teacher(Motion):
    """Extend E2 only for a threatened path, keeping tactical and blink controls."""

    def plan(self, arena, shots, enemies, capture, decision):
        self.target = None
        base = super().plan(arena, shots, enemies, capture, decision)
        if (
            not base.path
            or base.tactic not in ("wave", "evade")
            or arena.warnings
            or base.override == "blink"
        ):
            return base
        x, y = base.origin
        move = base.path[0][0] + arena.hero[0] - x, base.path[0][1] + arena.hero[1] - y
        hazards = _forecast(arena, shots, enemies, capture + TICK)
        if not _risk(x, y, *move, hazards)[1] and not _risk(x, y, 0, 0, hazards)[1]:
            return base
        counts = routes(base.origin, hazards)
        if counts is None or counts[MOVES.index(move)] >= min(6, counts.max()):
            return base
        self.target = counts / counts.sum()
        dx, dy = MOVES[int(counts.argmax())]
        command = x + dx - arena.hero[0], y + dy - arena.hero[1]
        return replace(base, path=(command,), override="teacher")


def validate(job):
    index, wave, profile = job
    trial = episode(
        "validation", index, wave=wave, ticks=1200, profile=profile, skills="current"
    )
    sim = trial.sim
    pilot = Pilot(Teacher(controls=VARIANTS["both"]))
    edits = 0
    while not sim.done and (sim.wave == wave or wave == 13 and sim.wave <= 17):
        decision = pilot.step(trial)
        edits += int(decision is not None and decision.override == "teacher")
    return dict(
        index=index,
        wave=wave,
        ticks=sim.tick,
        died=sim.terminated,
        edits=edits,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
    )


def compare(rows, reference, pairs):
    # Bootstrap scenario indices, retaining all bosses and both versions per index.
    baseline = {
        (r["index"], r["wave"]): r
        for r in reference
        if r["name"] == "both" and r["protection_ms"] == 1000
    }
    differences = np.zeros(pairs)
    deaths = 0
    summary = {}
    for wave in WAVES:
        group = [r for r in rows if r["wave"] == wave]
        delta = []
        for r in group:
            i = r["index"]
            other = baseline[i, wave]
            delta.append(r["damage"] - other["damage"])
            if wave != 13:
                differences[i] += delta[-1]
                deaths += int(r["died"]) - int(other["died"])
        summary[wave] = dict(
            damage=sum(r["damage"] for r in group),
            delta=sum(delta),
            edits=sum(r["edits"] for r in group),
            deaths=sum(r["died"] for r in group),
            seconds=sum(r["ticks"] for r in group) * TICK,
        )
    draws = np.random.default_rng(4800).choice(differences, size=(10000, pairs)).mean(axis=1)
    ci = np.quantile(draws, [0.025, 0.975]).tolist()
    return dict(
        delta_boss_damage=float(differences.mean()),
        ci95=ci,
        delta_boss_deaths=deaths,
        imitate=ci[1] < 0 and deaths <= 0,
        summary=summary,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    reference = json.loads(args.reference.read_text())
    if split["split_id"] != reference["split_id"] or reference["ticks"] != 1200:
        parser.error("Expected step 7 short validation report for the same split")
    folds = split["folds"]
    pairs = 30
    jobs = [(i, wave, folds[i % len(folds)]["profile"]) for wave in WAVES for i in range(pairs)]
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(validate, jobs))
    print(
        json.dumps(
            dict(
                split_id=split["split_id"], runs=rows, **compare(rows, reference["runs"], pairs)
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
