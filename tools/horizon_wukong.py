"""Estimate P(T >= 480 | visible health, game clock) for a fixed E2 policy."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from rogue_bot.domain.time_attack import Motion
from tools.control_wukong import VARIANTS, Pilot
from tools.crossfire_wukong import episode
from tools.score_wukong import TARGET


def run(job):
    part, index, profile = job
    trial = episode(part, index, ticks=12000, profile=profile, skills="current")
    sim = trial.sim
    pilot = Pilot(Motion(controls=VARIANTS["both"]))
    inputs = []
    while not sim.done and sim.now < TARGET:
        pilot.step(trial)
        if sim.tick % 20 == 0 and not sim.done and sim.now < TARGET:
            # Use only the previous visible bar, never the simulator's health.
            widths = pilot.motion.blink.widths
            if widths and widths[-1] and not pilot.warmup:
                inputs.append([1.0, sim.now / TARGET, widths[-1] / 33])
    return dict(index=index, success=sim.now >= TARGET, inputs=inputs)


def fit(runs):
    # L2-regularized logistic regression on 1 Hz snapshots, grouped by run for splitting.
    x = np.asarray([s for r in runs for s in r["inputs"]])
    y = np.asarray([r["success"] for r in runs for _ in r["inputs"]])
    weights = np.zeros(3)
    for _ in range(20):
        p = 1 / (1 + np.exp(-x @ weights))
        grad = x.T @ (p - y) + weights
        hessian = (x.T * (p * (1 - p))) @ x + np.eye(len(weights))
        weights -= np.linalg.solve(hessian, grad)
    return weights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    folds = split["folds"]
    with ProcessPoolExecutor(args.workers) as pool:
        train, validation = [
            list(
                pool.map(run, [(part, i, folds[i % len(folds)]["profile"]) for i in range(30)])
            )
            for part in ("train", "validation")
        ]
    weights = fit(train)
    base = np.mean([r["success"] for r in train])
    results = []
    for r in validation:
        p = 1 / (1 + np.exp(-np.asarray(r["inputs"]) @ weights))
        results.append(
            dict(
                index=r["index"],
                success=r["success"],
                brier=float(np.mean((p - r["success"]) ** 2)),
                base=float((base - r["success"]) ** 2),
            )
        )
    print(
        json.dumps(
            dict(
                split_id=split["split_id"],
                train_success=sum(r["success"] for r in train),
                weights=weights.tolist(),
                validation=results,
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
