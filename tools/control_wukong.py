"""Paired validation of movement, pacing and upgrade rules. No device or final split."""

import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter

from rogue_bot.domain.time_attack import Controls, Decision, Motion
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, TICK
from tools.boss_wukong import DAMAGE
from tools.crossfire_wukong import Episode, edge_case, episode
from tools.score_wukong import TARGET, Outcome, summarize

VARIANTS = {
    "current": Controls(),
    "exits": Controls(exits=True),
    "blink": Controls(blink=True),
    "both": Controls(exits=True, blink=True),
    "fast": Controls(tempo="fast"),
    "adaptive": Controls(tempo="adaptive"),
    "attack": Controls(skills="attack"),
}


class Pilot:
    """Match live warmup after gaps. Only the observation and capture clock enter Motion."""

    def __init__(self, motion: Motion):
        self.motion = motion
        self.warmup = True
        self.planning_ms = 0.0

    def step(self, trial: Episode) -> Decision | None:
        observation = trial.read()
        now = trial.sim.now
        command = None
        decision = None
        if observation is None:
            self.motion.reset(gap=True)
            self.warmup = True
        elif self.warmup:
            self.motion.warmup(observation[0], now)
            self.warmup = False
        else:
            arena, shots, enemies = observation
            start = perf_counter()
            decision = self.motion.plan(arena, shots, enemies, now, now + FRAME_AGE)
            self.planning_ms = (perf_counter() - start) * 1000
            limit = decision.send_by
            if decision.path and (limit is None or now + SEND_TIME < limit):
                command = decision.path[0]
                self.motion.sent(arena.hero, command, now + SEND_TIME)
            else:
                self.motion.reset()
        trial.step(command)
        return decision


def edge(controls, rescue):
    sim = edge_case(rescue=rescue)
    motion = Motion(controls=controls)
    commands = []
    while not sim.done:
        arena, shots = sim.observe()
        plan = motion.plan(arena, shots, (), sim.now, sim.now + FRAME_AGE)
        command = plan.path[0]
        motion.sent(arena.hero, command, sim.now + SEND_TIME)
        commands.append(command)
        sim.step(command)
    return dict(commands=commands, damage=sim.maximum - sim.hp)


def validate(job):
    index, wave, profile, protection, name, ticks = job
    controls = VARIANTS[name]
    trial = episode(
        "validation",
        index,
        wave=wave,
        ticks=ticks,
        profile=profile,
        protection_ms=protection,
        skills=controls.skills,
    )
    sim = trial.sim
    pilot = Pilot(Motion(controls=controls))
    sources, guards, tactics = Counter(), Counter(), Counter()
    timings = []
    edge_hits = 0
    while not sim.done and (wave == 1 or sim.wave == wave or wave == 13 and sim.wave <= 17):
        decision = pilot.step(trial)
        if decision:
            sources[decision.source] += 1
            guards[decision.guard or "none"] += 1
            tactics[decision.tactic] += 1
            timings.append(round(pilot.planning_ms, 4))
        x, y = sim.hero
        if sim.last_hit == sim.tick and min(x - 50, 270 - x, y - 414, 608 - y) < 18:
            edge_hits += 1
    return dict(
        index=index,
        wave=wave,
        name=name,
        protection_ms=protection,
        ticks=sim.tick,
        died=sim.terminated,
        end_wave=sim.wave,
        hp=sim.hp,
        edge_hits=edge_hits,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        offers=sim.offers,
        sources=sources,
        guards=guards,
        tactics=tactics,
        timings=timings,
    )


def long_scores(group, baseline):
    scores = summarize(Outcome(r["ticks"] * TICK, truncated=not r["died"]) for r in group)
    if scores["early_cutoffs"] or any(
        not r["died"] and r["ticks"] * TICK < TARGET for r in baseline.values()
    ):
        return scores
    pair = [
        int(r["ticks"] * TICK >= TARGET) - int(baseline[r["index"]]["ticks"] * TICK >= TARGET)
        for r in group
    ]
    rng = Random(4800)
    draws = sorted(sum(rng.choices(pair, k=len(pair))) / len(pair) for _ in range(10000))
    scores["delta_480"] = dict(rate=mean(pair), ci95=[draws[249], draws[9749]])
    return scores


def compare(rows):
    baseline = {r["index"]: r for r in rows if r["name"] == "current"}
    result = {}
    for name in sorted({r["name"] for r in rows}):
        group = [r for r in rows if r["name"] == name]
        delta = [r["damage"] - baseline[r["index"]]["damage"] for r in group]
        times = sorted(t for r in group for t in r["timings"])
        guards = sum((r["guards"] for r in group), Counter())
        result[name] = dict(
            n=len(group),
            damage=sum(r["damage"] for r in group),
            lower=sum(d < 0 for d in delta),
            higher=sum(d > 0 for d in delta),
            seconds=round(sum(r["ticks"] for r in group) * TICK, 2),
            deaths=sum(r["died"] for r in group),
            edge_hits=sum(r["edge_hits"] for r in group),
            mean_hp=round(mean(r["hp"] for r in group), 2),
            sources=sum((r["sources"] for r in group), Counter()),
            guards=guards,
            intervention_fraction=round(1 - guards["none"] / len(times), 6),
            planning_ms={str(p): times[ceil(len(times) * p / 100) - 1] for p in (50, 95, 99)},
        )
        if group[0]["wave"] == 1:
            result[name]["score"] = long_scores(group, baseline)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--pairs", type=int, default=30)
    parser.add_argument("--ticks", type=int, default=1200)
    parser.add_argument("--waves", type=int, nargs="+", default=[6, 12, 13, 18, 24])
    parser.add_argument("--protection", type=int, nargs="+", default=[1000, 450])
    args = parser.parse_args()
    if args.pairs < 1 or args.ticks < 2:
        parser.error("Expected positive pairs and at least two ticks")
    split = json.loads(args.split.read_text())
    folds = split["folds"]
    results = {}
    runs = []
    with ProcessPoolExecutor(args.workers) as pool:
        for ms in args.protection:
            for wave in args.waves:
                variants = ["current", "exits", "blink", "both"]
                if ms == 1000:
                    if wave in (1, 6, 12, 18):
                        variants.extend(("fast", "adaptive"))
                    variants.append("attack")
                jobs = [
                    (i, wave, folds[i % len(folds)]["profile"], ms, name, args.ticks)
                    for i in range(args.pairs)
                    for name in variants
                ]
                rows = list(pool.map(validate, jobs))
                results[f"{wave}/{ms}"] = compare(rows)
                for row in rows:
                    del row["timings"]
                runs.extend(rows)
    edges = {
        f"{name}/{rescue}": edge(VARIANTS[name], rescue)
        for name in ("current", "exits")
        for rescue in (False, True)
    }
    print(
        json.dumps(
            dict(
                split_id=split["split_id"],
                variants={k: asdict(v) for k, v in VARIANTS.items()},
                ticks=args.ticks,
                edges=edges,
                results=results,
                runs=runs,
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
