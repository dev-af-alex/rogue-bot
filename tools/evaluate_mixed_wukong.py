"""Common validation jobs for the complete pilot and unassisted networks."""

import argparse
import hashlib
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from pathlib import Path

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import Motion
from tools.boss_wukong import DAMAGE
from tools.control_wukong import VARIANTS, Pilot
from tools.crossfire_wukong import episode
from tools.curriculum_wukong import SEEDS
from tools.curriculum_wukong import VARIANTS as EXPERIMENTS
from tools.mixed_ppo_wukong import rollout
from tools.teacher_wukong import WAVES


def validate(
    policy, index, profile, wave=1, *, solo=False, protection=1000, controls=VARIANTS["both"]
):
    ticks = 180 if solo else 12000 if wave == 1 else 1200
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
    pilot = Pilot(Motion(policy=policy, neural_boss=True, controls=controls))
    guards, sources = Counter(), Counter()
    timings = []
    changes = []
    if solo:
        rollout(trial, policy, mode="greedy")
    else:
        while not sim.done and (wave == 1 or sim.wave == wave or wave == 13 and sim.wave <= 17):
            hero = sim.hero
            d = pilot.step(trial)
            if d:
                timings.append(pilot.planning_ms)
                guards[d.guard or "none"] += 1
                sources[d.source] += 1
                if d.guard:
                    changes.append(
                        (
                            sim.tick - 1,
                            d.guard,
                            hero,
                            d.origin,
                            d.proposed,
                            d.nominal,
                            d.path[0] if d.path else None,
                        )
                    )
    return dict(
        index=index,
        wave=wave,
        solo=solo,
        protection_ms=protection,
        ticks=sim.tick,
        died=sim.terminated,
        end_wave=sim.wave,
        hp=sim.hp,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        guards=guards,
        sources=sources,
        changes=changes,
        p95=float(np.percentile(timings, 95)) if timings else None,
        p99=float(np.percentile(timings, 99)) if timings else None,
    )


def identity(job, split_id):
    name, weights, index, _, wave, solo = job
    return dict(
        actor=name,
        actor_sha256=hashlib.sha256(weights).hexdigest(),
        index=index,
        wave=wave,
        solo=solo,
        split_id=split_id,
    )


def remaining(results, jobs, split_id):
    completed = 0
    with results.open() as file:
        for line in file:
            if completed >= len(jobs):
                raise ValueError("Too many completed validation jobs")
            row = json.loads(line)
            expected = identity(jobs[completed], split_id)
            if any(row.get(k) != v for k, v in expected.items()):
                raise ValueError("Unexpected validation job, weights or split")
            completed += 1
    return jobs[completed:]


def run(job):
    _, weights, index, profile, wave, solo = job
    return validate(DodgePolicy.load(BytesIO(weights)), index, profile, wave, solo=solo)


def paired_delta(candidate, reference):
    """Resample training seeds and common scenario indices independently."""
    diff = np.asarray(candidate, dtype=float) - np.asarray(reference, dtype=float)
    rng = np.random.default_rng(4800)
    n, m = diff.shape
    seeds = rng.integers(n, size=(10000, n, 1))
    scenarios = rng.integers(m, size=(10000, 1, m))
    draws = diff[seeds, scenarios].mean(axis=(1, 2))
    return dict(delta=float(diff.mean()), ci95=np.quantile(draws, [0.025, 0.975]).tolist())


def summary(path):
    groups = {}
    with path.open() as file:
        for line in file:
            row = json.loads(line)
            row.pop("changes")
            key = row["wave"], row["solo"], row["actor"]
            groups.setdefault(key, []).append(row)
    report = {}
    for wave, solo in sorted({(wave, solo) for wave, solo, _ in groups}):
        section = {}
        scores = {}
        for name in ("v4", "v5", *EXPERIMENTS):
            actors = [name] if name.startswith("v") else [f"{name}-{s}" for s in SEEDS]
            if (wave, solo, actors[0]) not in groups:
                continue
            matrix = [groups[wave, solo, actor] for actor in actors]
            if any([r["index"] for r in run] != list(range(30)) for run in matrix):
                raise ValueError(f"Incomplete comparison for {name}, wave {wave}")
            flat = [r for run in matrix for r in run]
            decisions = sum(sum(r["guards"].values()) for r in flat)
            nominal = sum(r["guards"].get("none", 0) for r in flat)
            ticks = np.array([[r["ticks"] for r in run] for run in matrix])
            damage = np.array([[r["damage"] for r in run] for run in matrix])
            scores[name] = ticks >= 9600 if wave == 1 else damage
            result = dict(
                damage=damage.sum(axis=1).tolist(),
                deaths=sum(r["died"] for r in flat),
                hp_per_minute=float(1200 * damage.sum() / ticks.sum()),
                guarded=1 - nominal / decisions if decisions else None,
            )
            if wave == 1:
                result.update(
                    success=scores[name].sum(axis=1).tolist(),
                    limited_seconds=float(np.minimum(ticks, 9600).mean() / 20),
                )
            if name not in ("v4", "v5"):
                result["versus_v5"] = paired_delta(scores[name], scores["v5"])
            if name not in ("v4", "v5", "E3"):
                result["versus_E3"] = paired_delta(scores[name], scores["E3"])
            section[name] = result
        report[f"{wave}/{'solo' if solo else 'pilot'}"] = section
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("v4", type=Path)
    parser.add_argument("v5", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    folds = split["folds"]
    actors = {
        f"{v}-{s}": args.out / f"{v}-{s}" / "actor.npz" for v in EXPERIMENTS for s in SEEDS
    }
    actors.update(v4=args.v4, v5=args.v5)
    weights = {name: path.read_bytes() for name, path in actors.items()}
    jobs = [
        (name, data, i, folds[i % len(folds)]["profile"], wave, solo)
        for wave in (1, *WAVES)
        for solo in (False, True)
        if wave != 1 or not solo
        for i in range(30)
        for name, data in weights.items()
        if name.startswith(("E", "v")) or not solo
    ]
    results = args.out / "validation.jsonl"
    if args.resume:
        jobs = remaining(results, jobs, split["split_id"])
    with (
        ProcessPoolExecutor(args.workers) as pool,
        results.open("a" if args.resume else "x") as file,
    ):
        for job, row in zip(jobs, pool.map(run, jobs), strict=True):
            row.update(identity(job, split["split_id"]))
            print(
                json.dumps(row, allow_nan=False),
                file=file,
                flush=True,
            )

    (args.out / "summary.json").write_text(
        json.dumps(summary(results), indent=2, allow_nan=False)
    )


if __name__ == "__main__":
    main()
