"""E5: predict stationary collision risk from visible observations, offline only."""

import argparse
import json
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import HERO_RADIUS, Motion, Tracker
from rogue_bot.domain.time_attack_sim import crosses
from tools.boss_wukong import DAMAGE
from tools.compare_wukong import interval
from tools.confirm_wukong import PILOTS
from tools.control_wukong import Pilot
from tools.crossfire_wukong import Episode, episode
from tools.curriculum_wukong import SEEDS
from tools.train_wukong import observation


def pool_shots(origin, arena, shots, now):
    """Mean and extrema of track descriptors are invariant to input ordering."""
    if not shots:
        return np.zeros(27)
    large = set(arena.large_shots)
    rows = []
    for shot in shots:
        x, y = shot.predict(now)
        x -= origin[0]
        y -= origin[1]
        vx, vy = shot.vx, shot.vy
        radius = HERO_RADIUS + (7 if shot.position in large else 5)
        at = min(0.5, max(0.0, -(x * vx + y * vy) / max(1.0, vx * vx + vy * vy)))
        gap = ((x + vx * at) ** 2 + (y + vy * at) ** 2) ** 0.5 - radius
        rows.append(
            (
                x / 318,
                y / 693,
                vx / 200,
                vy / 200,
                radius / 15,
                at * 2,
                max(0.0, 1 - gap / 30),
                (now - shot.seen) * 10,
                min(shot.hits, 10) / 10,
            )
        )
    tracks = np.array(rows)
    return np.concatenate([tracks.mean(0), tracks.min(0), tracks.max(0)])


def target(origin, shots):
    # Simulator truth only for the label. No future spawns or queued motion.
    return any(
        crosses(
            (s.x, s.y),
            (s.x + 0.5 * s.vx, s.y + 0.5 * s.vy),
            origin,
            origin,
            HERO_RADIUS + s.radius,
        )
        for s in shots
    )


class History:
    def __init__(self):
        self.frames = deque(maxlen=4)
        self.warning = None

    def append(self, motion, arena, shots, now, state):
        if arena.warnings:
            self.warning = now
        pending = motion.pending
        dx, dy, age = (
            (0.0, 0.0, 0.0)
            if not pending
            else (
                (pending[0][0] - arena.hero[0]) / 36,
                (pending[0][1] - arena.hero[1]) / 36,
                (now - pending[1]) * 10,
            )
        )
        stale = sum(now - s.seen for s in shots) / max(len(shots), 1)
        context = (
            dx,
            dy,
            age,
            stale * 10,
            1.0 if self.warning is None else min(1.0, now - self.warning),
        )
        self.frames.appendleft(np.concatenate([state[0], context]))
        return np.concatenate(self.frames)


def collect(job):
    part, index, wave, profile, path, drop = job
    trial = episode(part, index, wave=wave, ticks=180, profile=profile, skills="current")
    sim = trial.sim
    pilot = Pilot(
        Motion(policy=DodgePolicy.load(path), neural_boss=True, controls=PILOTS["current"])
    )
    observer = Episode(sim, "e1", False)
    tracker, bodies = Tracker(), Tracker(90)
    memory = History()
    samples = []
    while not sim.done and sim.wave == wave:
        sample = observer.read()
        if not sample:
            memory = History()
            tracker, bodies = Tracker(), Tracker(90)
        elif not drop or sim.tick % 4 != 0:
            arena = sample[0]
            shots = tracker.update(arena.shots, sim.now)
            enemies = bodies.update(arena.enemies, sim.now)
            t0 = perf_counter()
            origin, state, _ = observation(pilot.motion, arena, shots, enemies, sim.now, 5)
            t1 = perf_counter()
            history = memory.append(pilot.motion, arena, shots, sim.now, state)
            t2 = perf_counter()
            pooled = pool_shots(origin, arena, shots, sim.now)
            t3 = perf_counter()
            if len(memory.frames) == 4:
                samples.append(
                    np.concatenate(
                        [
                            [
                                index,
                                len(shots),
                                target(origin, sim.shots),
                                (t1 - t0) * 1000,
                                (t2 - t1) * 1000,
                                (t3 - t2) * 1000,
                            ],
                            history,
                            pooled,
                        ]
                    )
                )
        pilot.step(trial)
    return np.asarray(samples)


def sigmoid(z):
    return 1 / (1 + np.exp(-np.clip(z, -40, 40)))


def fit(x, y):
    # Same ridge penalty and number of Newton iterations for every ablation.
    weights = np.zeros(x.shape[1])
    for _ in range(15):
        p = sigmoid(x @ weights)
        hessian = (x.T * (p * (1 - p))) @ x + np.eye(len(weights))
        weights -= np.linalg.solve(hessian, x.T @ (p - y) + weights)
    return weights


def designs(rows):
    x = rows[:, 6:]
    return {
        "one": x[:, :35],
        "context": x[:, :40],
        "history": x[:, :160],
        "set": np.column_stack([x[:, :35], x[:, 160:]]),
        "both": x,
    }


def evaluate(models, rows):
    result: dict[str, dict] = {}
    for name, x in designs(rows).items():
        predictions = sigmoid(x @ models[name])
        scores = (predictions - rows[:, 2]) ** 2
        timing = rows[:, 3].copy()
        if name in ("context", "history", "both"):
            timing += rows[:, 4]
        if name in ("set", "both"):
            timing += rows[:, 5]
        result[name] = dict(p95_ms=float(np.percentile(timing, 95)))
        for key, mask in (("all", rows[:, 1] >= 0), ("dense", rows[:, 1] >= 20)):
            # Keep all bosses from a common scenario together.
            ids = rows[mask, 0].astype(int)
            per_index = np.bincount(ids, weights=scores[mask]) / np.bincount(ids)
            result[name][key] = dict(
                n=len(ids),
                positive=int(rows[mask, 2].sum()),
                mean=float(per_index.mean()),
                per_index=per_index.tolist(),
            )
    for key in ("all", "dense"):
        for name in result:
            result[name][key]["versus_one"] = interval(
                np.array(result[name][key]["per_index"]) - result["one"][key]["per_index"]
            )
    return result


class Probe(Motion):
    """Validation only. Demote standing still before the usual collision check."""

    def __init__(self, actor, weights):
        self.actor = actor
        self.weights = weights
        self.memory = History()
        self.risky = False
        self.demotions = 0
        super().__init__(policy=self.rank, neural_boss=True)

    def reset(self, *, gap=False):
        super().reset(gap=gap)
        self.memory = History()
        self.risky = False

    def rank(self, origin, hazards, warnings, arena):
        scores = self.actor(origin, hazards, warnings, arena)
        if self.risky and (0, 0) in scores:
            self.demotions += int(scores[(0, 0)] == max(scores.values()))
            scores[(0, 0)] = min(scores.values()) - 1
        return scores

    def plan(self, arena, shots, enemies, capture, decision):
        origin, state, _ = observation(self, arena, shots, enemies, capture, 5)
        history = self.memory.append(self, arena, shots, capture, state)
        if len(self.memory.frames) == 4:
            inputs = (
                state[0]
                if len(self.weights) == 35
                else np.concatenate([history, pool_shots(origin, arena, shots, capture)])
            )
            self.risky = bool(inputs @ self.weights > 0)
        return super().plan(arena, shots, enemies, capture, decision)


def steer(job):
    index, wave, profile, path, name, weights = job
    trial = episode(
        "validation", index, wave=wave, ticks=1200, profile=profile, skills="current"
    )
    sim = trial.sim
    actor = DodgePolicy.load(path)
    motion = (
        Motion(policy=actor, neural_boss=True) if weights is None else Probe(actor, weights)
    )
    pilot = Pilot(motion)
    times = []
    while not sim.done and sim.wave == wave:
        if pilot.step(trial):
            times.append(pilot.planning_ms)
    return dict(
        name=name,
        index=index,
        wave=wave,
        ticks=sim.tick,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        deaths=int(sim.terminated),
        demotions=getattr(motion, "demotions", 0),
        p95=float(np.percentile(times, 95)),
    )


def steering_summary(rows):
    results = {}
    for name in ("current", "one", "both"):
        group = [r for r in rows if r["name"] == name]
        results[name] = dict(
            damage=[sum(r["damage"] for r in group if r["wave"] == w) for w in (6, 12, 18, 24)],
            deaths=sum(r["deaths"] for r in group),
            demotions=sum(r["demotions"] for r in group),
            median_p95_ms=float(np.median([r["p95"] for r in group])),
            paired=interval(
                [
                    sum(r["damage"] for r in group if r["index"] == i)
                    - sum(
                        r["damage"] for r in rows if r["index"] == i and r["name"] == "current"
                    )
                    for i in range(30)
                ]
            ),
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("v5", type=Path)
    parser.add_argument("training", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    split = json.loads(args.split.read_text())
    folds = split["folds"]
    with ProcessPoolExecutor(args.workers) as pool:

        def data(part, path, drop=False):
            jobs = [
                (part, i, w, folds[i % len(folds)]["profile"], path, drop)
                for i in range(30)
                for w in (6, 12, 18, 24)
            ]
            return np.concatenate(list(pool.map(collect, jobs)))

        train = data("train", args.v5)
        models = {k: fit(x, train[:, 2]) for k, x in designs(train).items()}
        results = {}
        paths = {
            "v5": args.v5,
            **{f"E3-{s}": args.training / f"E3-{s}" / "actor.npz" for s in SEEDS},
        }
        for name, path in paths.items():
            results[name] = evaluate(models, data("validation", path))
        results["dropped"] = evaluate(models, data("validation", args.v5, True))
        jobs = [
            (i, w, folds[i % len(folds)]["profile"], args.v5, name, models.get(name))
            for i in range(30)
            for w in (6, 12, 18, 24)
            for name in ("current", "one", "both")
        ]
        runs = list(pool.map(steer, jobs))
        print(
            json.dumps(
                dict(
                    split_id=split["split_id"],
                    train=len(train),
                    results=results,
                    runs=runs,
                    steering=steering_summary(runs),
                ),
                indent=2,
                allow_nan=False,
            )
        )


if __name__ == "__main__":
    main()
