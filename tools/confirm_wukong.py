"""One fixed paired Wukong comparison. Freeze the protocol before evaluating final."""

import argparse
import hashlib
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from io import BytesIO
from pathlib import Path

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import HERO_RADIUS, MOVES, Controls, Motion
from rogue_bot.domain.time_attack_sim import TICK, crosses
from tools.boss_wukong import DAMAGE
from tools.control_wukong import Pilot
from tools.crossfire_wukong import episode

PILOTS = {"current": Controls(), "waves": Controls(wave_exits=True, blink=True)}
TICKS = 12000
PAIRS = 500


def trapped(hero, advanced):
    """At a shot hit, could any one-tick move avoid all incoming projectile sweeps?"""
    x, y = hero
    for dx, dy in MOVES:
        end = x + dx, y + dy
        if not (50 <= end[0] <= 270 and 414 <= end[1] <= 608):
            continue
        if not any(
            crosses(
                (s.x - TICK * s.vx, s.y - TICK * s.vy),
                (s.x, s.y),
                hero,
                end,
                HERO_RADIUS + s.radius,
            )
            for s in advanced
        ):
            return False
    return True


def simulate(job):
    part, index, weights, profile, name = job
    controls = PILOTS[name]
    trial = episode(part, index, ticks=TICKS, profile=profile, skills=controls.skills)
    sim = trial.sim
    policy = DodgePolicy.load(BytesIO(weights))
    pilot = Pilot(Motion(policy=policy, neural_boss=True, controls=controls))
    guards, sources, tactics = Counter(), Counter(), Counter()
    timings = []
    scenes = {}
    while not sim.done:
        scene = sim.boss or ("13-17" if 13 <= sim.wave <= 17 else "other")
        if sim.wave > 24:
            scene = "late"
        if scene not in scenes:
            scenes[scene] = Counter(entry_hp=sim.hp)
        counts = scenes[scene]
        counts["ticks"] += 1
        # Survival replaces the list on defense. The old shots retain their advanced
        # positions, including shots removed by the collision.
        hero, incoming, offset = sim.hero, sim.shots, len(sim.events)
        decision = pilot.step(trial)
        if decision:
            guards[decision.guard or "none"] += 1
            sources[decision.source] += 1
            tactics[decision.tactic] += 1
            timings.append(pilot.planning_ms)
        if sim.last_hit == sim.tick:
            x, y = sim.hero
            counts["edge_hits"] += int(min(x - 50, 270 - x, y - 414, 608 - y) < 18)
            for event in sim.events[offset:]:
                if event.name in DAMAGE:
                    counts["damage"] += event.value
                    counts["deaths"] += int(sim.terminated)
                    if event.name == "shot_hit" and trapped(hero, incoming):
                        counts["traps"] += 1
                        counts["fatal_traps"] += int(sim.terminated)
        counts["exit_hp"] = sim.hp

    return dict(
        index=index,
        name=name,
        spec=asdict(sim.spec),
        ticks=sim.tick,
        died=sim.terminated,
        end_wave=sim.wave,
        hp=sim.hp,
        edge_hits=sum(c["edge_hits"] for c in scenes.values()),
        damage=sum(c["damage"] for c in scenes.values()),
        scenes=scenes,
        guards=guards,
        sources=sources,
        tactics=tactics,
        p95=float(np.percentile(timings, 95)),
        p99=float(np.percentile(timings, 99)),
    )


def protocol(split, weights):
    files = [
        *sorted(Path("src/rogue_bot/domain").glob("time_attack*.py")),
        Path("src/rogue_bot/adapters/dodge.py"),
        Path("tools/wukong_time_attack.py"),
        *(
            Path(f"tools/{name}_wukong.py")
            for name in ("confirm", "control", "crossfire", "split", "train", "boss", "score")
        ),
    ]
    return dict(
        split_id=split["split_id"],
        split_sha256=hashlib.sha256(json.dumps(split, sort_keys=True).encode()).hexdigest(),
        source={str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
        actor_sha256=hashlib.sha256(weights).hexdigest(),
        neural_boss=True,
        pilots={k: asdict(v) for k, v in PILOTS.items()},
        part="final",
        first_index=0,
        pairs=PAIRS,
        budget="Fixed weights. Validation variance 0.14368, approx. 452 pairs for "
        "5 percentage points at 80% power, two-sided alpha .05. Round to 500 pairs.",
        ticks=TICKS,
        wave=1,
        protection_ms=1000,
        profile="fold[index % len(folds)]",
        sensors="e1",
        jitter=False,
        primary="waves minus current, rate of >=480s, all pairs",
        fallback="only if both have zero successes: mean min(T, 480), inspect next milestone",
        ci="paired percentile bootstrap, 10000 resamples of indices, numpy default_rng(4800)",
        promotion="Step 1: CI lower bound > 0. No repeated boss failure, no increased "
        "independent replay risk, timing within budget, focus/freshness/cancellation pass.",
        latency="Planning p99 per scenario within 15ms (25ms frame age to 40ms send). "
        "Device capture/contacts require separate verification.",
        boss_check="Compare deaths and damage/min by boss, inspect repeated deterioration "
        "on validation starts with identical loadouts at 1000 and 450 ms.",
        breakdown="By density, delay, attack family. Trap: shot hit unavoidable in one "
        "tick among in-bounds moves, ignoring queue. Report guards and fatal traps.",
        replay="Development diagnostics only. Pair whole runs with all windows and "
        "delays. Independent recordings unavailable. No game promotion until verified.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("validation", "freeze", "final"))
    parser.add_argument("split", type=Path)
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    weights = args.weights.read_bytes()
    path = args.out / "protocol.json"
    if args.stage == "freeze":
        with path.open("x") as file:
            print(json.dumps(protocol(split, weights), indent=2), file=file)
        return
    if args.stage == "final" and json.loads(path.read_text()) != protocol(split, weights):
        parser.error("Protocol mismatch")
    folds = split["folds"]
    jobs = [
        (args.stage, i, weights, folds[i % len(folds)]["profile"], name)
        for i in range(PAIRS if args.stage == "final" else 30)
        for name in PILOTS
    ]
    with (
        (args.out / f"{args.stage}.jsonl").open("x") as file,
        ProcessPoolExecutor(args.workers) as pool,
    ):
        for row in pool.map(simulate, jobs):
            print(json.dumps(row, allow_nan=False), file=file, flush=True)


if __name__ == "__main__":
    main()
