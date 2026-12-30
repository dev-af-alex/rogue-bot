"""Report a complete paired Wukong comparison and diagnostics on whole recordings."""

import argparse
import ast
import hashlib
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from pathlib import Path
from statistics import mean, median

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.adapters.storage.volleys import volleys
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.time_attack import Motion
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, TICK, Battle
from tools.boss_wukong import DAMAGE
from tools.confirm_wukong import PAIRS, PILOTS, TICKS, protocol
from tools.control_wukong import Pilot
from tools.crossfire_wukong import episode
from tools.score_wukong import TARGET, Outcome, summarize
from tools.split_wukong import check_sources, scenario


def interval(changes):
    values = np.asarray(changes, dtype=float)
    draws = np.random.default_rng(4800).choice(values, (10000, len(values))).mean(axis=1)
    return dict(
        n=len(values),
        delta=float(values.mean()),
        ci95=np.quantile(draws, [0.025, 0.975]).tolist(),
    )


def differences(pairs):
    times = np.array([[a["ticks"], b["ticks"]] for a, b in pairs]) * TICK
    outcomes = (times >= TARGET).astype(int)
    delta = outcomes[:, 1] - outcomes[:, 0]
    limited = np.minimum(times, TARGET)
    return dict(
        successes=outcomes.sum(0).tolist(),
        wins=int(sum(delta > 0)),
        losses=int(sum(delta < 0)),
        success=interval(delta),
        capped_seconds=interval(limited[:, 1] - limited[:, 0]),
        use_fallback=not outcomes.any(),
    )


def performance(rows):
    scenes = {}
    for key in sorted({k for r in rows for k in r["scenes"]}):
        section = [r["scenes"][key] for r in rows if key in r["scenes"]]
        counts = Counter()
        for item in section:
            counts.update(item)
        scenes[key] = dict(
            starts=len(section),
            deaths=counts["deaths"],
            mean_seconds=counts["ticks"] * TICK / len(section),
            entry_hp=counts["entry_hp"] / len(section),
            exit_hp=counts["exit_hp"] / len(section),
            hp_per_minute=1200 * counts["damage"] / counts["ticks"],
            traps=counts["traps"],
            fatal_traps=counts["fatal_traps"],
            edge_hits=counts["edge_hits"],
        )
    guards = Counter()
    for r in rows:
        guards.update(r["guards"])
    return dict(
        score=summarize(Outcome(r["ticks"] * TICK, truncated=not r["died"]) for r in rows),
        hp_per_minute=1200 * sum(r["damage"] for r in rows) / sum(r["ticks"] for r in rows),
        trapped_runs=sum(any(c.get("traps") for c in r["scenes"].values()) for r in rows),
        scenes=scenes,
        guards=guards,
        guard_rate=1 - guards["none"] / guards.total(),
        median_p95_ms=median(r["p95"] for r in rows),
        median_p99_ms=median(r["p99"] for r in rows),
        worst_p99_ms=max(r["p99"] for r in rows),
    )


def compare(rows, part):
    count = 30 if part == "validation" else PAIRS
    if len(rows) != 2 * count:
        raise ValueError("Incomplete paired comparison")
    pairs = list(zip(rows[::2], rows[1::2], strict=True))
    for index, pair in enumerate(pairs):
        spec = vars(scenario(part, index))
        for name, row in zip(PILOTS, pair, strict=True):
            if (
                row["index"] != index
                or row["name"] != name
                or row["spec"] != {**spec, "composition": list(spec["composition"])}
                or (not row["died"] and row["ticks"] != TICKS)
            ):
                raise ValueError("Mismatched or truncated pair")
    subsets = {}
    for field in ("density", "delay", "family"):
        levels = sorted({r["spec"][field] for r in rows})
        subsets[field] = {
            str(v): differences([p for p in pairs if p[0]["spec"][field] == v]) for v in levels
        }
    return dict(
        current=performance(rows[::2]),
        waves=performance(rows[1::2]),
        paired=differences(pairs),
        by_difficulty=subsets,
    )


def replay(window, policy, controls, delay):
    sim = Battle(window[0].arena.boss, 0, replay=window, delay=delay, hp=3)
    motion = Motion(policy=policy, neural_boss=True, controls=controls)
    commands = []
    while not sim.done:
        arena, shots = sim.observe()
        plan = motion.plan(arena, shots, sim.enemies, sim.now, sim.now + FRAME_AGE)
        command = plan.path[0]
        commands.append(command)
        motion.sent(arena.hero, command, sim.now + SEND_TIME)
        sim.step(command)
    return 3 - sim.hp, commands


def recorded(job):
    directory, group, digest, weights = job
    if hashlib.sha256((directory / "samples.jsonl").read_bytes()).hexdigest() != digest:
        raise ValueError("Changed recording")
    policy = DodgePolicy.load(BytesIO(weights))
    rows = []
    for clip_index, clip in enumerate(volleys(directory)):
        for start in range(0, len(clip) - 1, 160):
            window = clip[start : start + 161]
            if len(window) < 21:
                continue
            for delay in (1, 2, 3):
                (a, left), (b, right) = [
                    replay(window, policy, c, delay) for c in PILOTS.values()
                ]
                rows.append(
                    dict(
                        group=group,
                        recording=directory.name,
                        clip=clip_index,
                        start=start,
                        delay=delay,
                        boss=window[0].arena.boss,
                        current=a,
                        waves=b,
                        same_commands=left == right,
                    )
                )
    return rows


def replay_stats(rows):
    # The estimand is the mean within-run difference in hits per trial. All windows
    # and delays of a continuation chain share one bootstrap draw.
    groups = {}
    for row in rows:
        groups.setdefault(row["group"], []).append(row["waves"] - row["current"])
    return dict(
        trials=len(rows),
        current=sum(r["current"] for r in rows),
        waves=sum(r["waves"] for r in rows),
        same_commands=sum(r["same_commands"] for r in rows),
        paired=interval([mean(v) for v in groups.values()]),
    )


def recordings(split, weights, root, workers):
    jobs = []
    for fold in split["folds"]:
        check_sources(fold, validation=fold["validation"])
        for name in fold["validation"]:
            if split["groups"][name] != fold["held_out"]:
                raise ValueError("Mismatched continuation group")
            jobs.append((root / name, fold["held_out"], split["samples_sha256"][name], weights))
    with ProcessPoolExecutor(workers) as pool:
        rows = [row for block in pool.map(recorded, jobs) for row in block]
    return dict(
        total=replay_stats(rows),
        bosses={
            k: replay_stats([r for r in rows if r["boss"] == k])
            for k in sorted({r["boss"] for r in rows})
        },
        windows=rows,
    )


def exercise(job):
    index, wave, ms, profile, weights, name = job
    controls = PILOTS[name]
    trial = episode(
        "validation",
        index,
        wave=wave,
        ticks=1200,
        protection_ms=ms,
        profile=profile,
        skills=controls.skills,
    )
    sim = trial.sim
    actor = DodgePolicy.load(BytesIO(weights))
    pilot = Pilot(Motion(policy=actor, neural_boss=True, controls=controls))
    while not sim.done and (sim.wave == wave or wave == 13 and sim.wave <= 17):
        pilot.step(trial)
    return dict(
        index=index,
        wave=wave,
        protection_ms=ms,
        name=name,
        ticks=sim.tick,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        died=sim.terminated,
    )


def stress(split, weights, workers):
    folds = split["folds"]
    jobs = [
        (i, w, ms, folds[i % len(folds)]["profile"], weights, name)
        for ms in (450, 1000)
        for w in (6, 12, 13, 18, 24)
        for i in range(30)
        for name in PILOTS
    ]
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(exercise, jobs))
    report = {}
    for offset in range(0, len(rows), 60):
        group = rows[offset : offset + 60]
        a, b = group[::2], group[1::2]
        report[f"{a[0]['wave']}/{a[0]['protection_ms']}"] = dict(
            damage=[sum(r["damage"] for r in part) for part in (a, b)],
            deaths=[sum(r["died"] for r in part) for part in (a, b)],
            paired=interval([y["damage"] - x["damage"] for x, y in zip(a, b, strict=True)]),
        )
    return dict(summary=report, runs=rows)


def matches_protocol(out, current):
    # Reporting may follow a formatter run. Require a byte-exact archived original
    # and identical syntax trees for any such file. Execution remains byte-strict.
    frozen = json.loads((out / "protocol.json").read_text())
    for path, digest in current["source"].items():
        if digest == frozen["source"].get(path):
            continue
        archive = out / "source" / path
        if not archive.exists():
            return False
        original = archive.read_bytes()
        if hashlib.sha256(original).hexdigest() != frozen["source"].get(path):
            return False
        if ast.dump(ast.parse(original)) != ast.dump(ast.parse(Path(path).read_bytes())):
            return False
        frozen["source"][path] = digest
    return current == frozen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("validation", "final", "replay", "stress"))
    parser.add_argument("split", type=Path)
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    weights = args.weights.read_bytes()
    if not matches_protocol(args.out, protocol(split, weights)):
        parser.error("Protocol mismatch")
    if args.stage == "replay":
        report = recordings(split, weights, args.root, args.workers)
    elif args.stage == "stress":
        report = stress(split, weights, args.workers)
    else:
        with (args.out / f"{args.stage}.jsonl").open() as file:
            report = compare(list(map(json.loads, file)), args.stage)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
