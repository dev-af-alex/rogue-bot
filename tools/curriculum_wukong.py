"""Private E3/E4 curriculum for Wukong. Training never consumes validation actions."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack_sim import BOSSES
from rogue_bot.domain.time_attack_survival import Survival
from tools.boss_wukong import DRILLS
from tools.crossfire_wukong import Crossfire, Episode
from tools.mixed_ppo_wukong import Student, experience, rollout
from tools.split_wukong import scenario

SEEDS = (801, 802, 803)
VARIANTS = ("E3", "E4", "no-exit", "no-damage", "short")
BOSSES_BY_WAVE = {6 * (i + 1): name for i, name in enumerate(BOSSES)}
# Exact ticks including recovery. Last batch reserves up to 480 s from wave one.
BUDGET = ((1500, 2100, 1200, 1200), (1500, 2100, 1200, 1200), (1200, 1800, 1200, 9600))


class Isolated(Crossfire):
    observe = Survival.observe
    _attacks = Survival._attacks
    _boss_step = Survival._boss_step
    _add = Survival._add


def starts(fold, runs, wave):
    scene = BOSSES_BY_WAVE.get(wave, "13–17")
    return [
        (name, w["frame"], tuple(w["hero"]))
        for name in fold["train"]
        for w in runs[name]["windows"]
        if w["scene"] == scene
        and w["label"] == "loss"
        and w.get("fraction")
        and w["hero"]
        and 50 <= w["hero"][0] <= 270
        and 414 <= w["hero"][1] <= 608
    ]


def make_trial(index, fold, runs, kind, wave, ticks, drill=None):
    spec = scenario("train", index)
    options = starts(fold, runs, wave) if kind != "long" else []
    source = Random(spec.world).choice(options) if options else None
    start = source[2] if source else (159, 545)
    if drill:
        sim = Isolated(
            spec,
            wave,
            ticks,
            1000,
            fold["profile"],
            skills="current",
            start=start,
            start_at_warning=drill != "dragon_barrage",
        )
    else:
        sim = Crossfire(spec, wave, ticks, 1000, fold["profile"], skills="current", start=start)
    return Episode(sim, "e1", False), source


def train(job):
    seed, variant, initial, split, damage, out = job
    directory = out / f"{variant}-{seed}"
    directory.mkdir()
    actor = Student(seed, DodgePolicy.load(initial), version=5)
    folds = split["folds"]
    runs = damage["runs"]
    rows = []
    metrics = []
    batch = []
    labels = []
    difficulty = {}

    def sample(index, kind, wave, ticks, mode="ppo", drill=None):
        # Independent curriculum RNG keyed by position. Repeat difficult waves more often.
        serial = len(rows)
        trial, source = make_trial(
            index, folds[index % len(folds)], runs, kind, wave, ticks, drill
        )
        trace = rollout(trial, actor.policy, mode=mode, long=kind == "long", penalty=variant)
        sim = trial.sim
        if mode == "ppo" and trace.actions:
            gamma = 0.9995 if kind == "long" and variant != "short" else 0.99
            batch.append(experience(trace, actor.critic, gamma))
            np.savez(
                directory / f"sample-{serial:03d}.npz",
                tick=trace.ticks,
                mask=trace.masks,
                action=trace.actions,
                command=trace.commands,
                old=trace.old,
                reward=trace.rewards,
            )
        labels.extend(trace.labels)
        rows.append(
            dict(
                index=index,
                kind=kind,
                wave=wave,
                mode=mode,
                drill=drill,
                source=source,
                ticks=sim.tick,
                actions=len(trace.actions),
                damage=trace.damage,
                labels=len(trace.labels),
                interventions=trace.interventions,
                died=sim.terminated,
                reached_480=sim.now >= 480 if kind == "long" else None,
            )
        )
        return sim.tick

    # Spend the same 2400 ticks on boss states in each arm.
    for mode in ("teacher", "dagger"):
        for wave in BOSSES_BY_WAVE:
            sample(
                seed * 10000 + len(rows), "warm", wave, 300, mode if variant == "E4" else "ppo"
            )
        if variant == "E4":
            metrics.append(
                dict(mode=mode, labels=len(labels), cross_entropy=actor.imitate(labels))
            )
    if batch:
        metrics.append(actor.update(batch))
        batch.clear()
    actor.save(directory / "warm.npz")
    scenes = {
        "isolated": list(DRILLS),
        "mixed": [12, 18, 24],
        "wave": [13, 14, 15, 16, 17],
        "long": [1],
    }
    for stage, budget in enumerate(BUDGET):
        for budget_index, (kind, count) in enumerate(zip(scenes, budget, strict=True)):
            ordinal = 0
            choices = scenes[kind]
            while count > 0:
                if ordinal < len(choices):
                    key = choices[ordinal]
                else:
                    key = Random(f"{seed}:{stage}:{kind}:{ordinal}").choices(
                        choices, weights=[1 + difficulty.get((kind, k), 0) for k in choices]
                    )[0]
                if isinstance(key, str):
                    wave, cap = DRILLS[key]
                else:
                    wave = key
                    cap = {"mixed": 300, "wave": 180, "long": count}[kind]
                index = seed * 10000 + 1000 * (stage + 1) + 100 * budget_index + ordinal
                elapsed = sample(
                    index,
                    kind,
                    wave,
                    min(count, cap),
                    drill=key if kind == "isolated" else None,
                )
                difficulty[kind, key] = rows[-1]["damage"] * 10 / elapsed
                count -= elapsed
                ordinal += 1
        metrics.append(actor.update(batch))
        actor.save(directory / f"stage-{stage + 1}.npz")
        batch.clear()
    actor.policy.save(directory / "actor.npz")
    report = dict(
        seed=seed,
        variant=variant,
        split_id=split["split_id"],
        initial=hashlib.sha256(initial.read_bytes()).hexdigest(),
        budget=BUDGET,
        metrics=metrics,
        episodes=rows,
    )
    (directory / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    return variant, seed, metrics[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("damage", type=Path)
    parser.add_argument("initial", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=VARIANTS)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    damage = json.loads(args.damage.read_text())
    if split["split_id"] != damage["split_id"] or DodgePolicy.load(args.initial).version != 5:
        parser.error("Expected step 4 windows from the same split and an initial v5 actor")
    if "E4" in args.variants:
        teacher = json.loads((args.out / "teacher.json").read_text())
        if teacher["split_id"] != split["split_id"] or not teacher["imitate"]:
            parser.error("E4 requires evidence for the teacher on this split")
    args.out.mkdir(exist_ok=True, parents=True)
    jobs = [
        (seed, v, args.initial, split, damage, args.out)
        for v in args.variants
        for seed in SEEDS
    ]
    with ProcessPoolExecutor(args.workers) as pool:
        for result in pool.map(train, jobs):
            print(result, flush=True)


if __name__ == "__main__":
    main()
