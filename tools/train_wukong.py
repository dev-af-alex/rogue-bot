"""Offline clipped PPO and paired Wukong dodge benchmarks. No device access."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from random import Random

import numpy as np

from rogue_bot.adapters.dodge import HIDDEN, WIDTHS, DodgePolicy, features
from rogue_bot.adapters.storage.volleys import volleys
from rogue_bot.domain.time_attack import (
    DRAGON_FORECAST,
    MOVEMENT_ONSET,
    MOVES,
    Motion,
    Tracker,
    _forecast,
)
from rogue_bot.domain.time_attack_sim import BOSSES, FRAME_AGE, SEND_TIME, TICK, Battle
from rogue_bot.domain.time_attack_survival import Survival


def observation(motion, arena, shots, enemies, now, version=3):
    origin = motion.project(arena.hero, now)
    forecast = (
        DRAGON_FORECAST if arena.boss == "Frost Dragon" and version >= 4 else MOVEMENT_ONSET
    )
    obs, valid = features(
        origin,
        _forecast(arena, shots, enemies, now + FRAME_AGE + forecast),
        arena.warnings,
        version=version,
        arena=arena,
    )
    return origin, obs, valid


def sense(sim: Battle | Survival, tracker: Tracker, rng: Random | None):
    arena, shots = sim.observe()
    now = sim.now
    if rng is not None:
        # Stress test only. Keep the physics and the perception RNG separate.
        large = set(arena.large_shots)
        detections = []
        big = []
        for x, y in arena.shots:
            if rng.random() < 0.08:
                continue
            point = x + rng.randint(-1, 1), y + rng.randint(-1, 1)
            detections.append(point)
            if (x, y) in large:
                big.append(point)
        arena = replace(arena, shots=tuple(detections), large_shots=tuple(big))
        shots = tracker.update(arena.shots, now)
    return arena, shots


class Sensors:
    """One sensor stream per episode. Preserve E0's shot noise sequence in E1."""

    def __init__(self, mode: str, seed: int):
        if mode not in ("ideal", "tracked", "e0", "e1"):
            raise ValueError(f"Unknown sensor mode {mode}")
        self.mode = mode
        self.shots = Tracker()
        self.enemies = Tracker(90)
        self.noise = Random(seed) if mode in ("e0", "e1") else None
        self.enemy_noise = Random(f"enemies:{seed}")

    def read(self, sim: Battle | Survival):
        arena, shots = sense(sim, self.shots, self.noise)
        if self.mode in ("ideal", "e0"):
            return arena, shots, sim.enemies
        if self.mode == "tracked":
            shots = self.shots.update(arena.shots, sim.now)
        else:
            rng = self.enemy_noise
            arena = replace(
                arena,
                enemies=tuple(
                    (x + rng.randint(-1, 1), y + rng.randint(-1, 1))
                    for x, y in arena.enemies
                    if rng.random() >= 0.08
                ),
            )
        return arena, shots, self.enemies.update(arena.enemies, sim.now)


def probabilities(logits):
    exp = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return exp / exp.sum(axis=-1, keepdims=True)


class Trainer:
    """Shared action scorer with a separate value head on pooled features."""

    def __init__(self, seed: int, initial: DodgePolicy | None = None, *, version=3):
        self.rng = np.random.default_rng(seed)
        version = max(version, initial.version) if initial else version
        self.width = WIDTHS[version]
        self.policy = DodgePolicy(
            self.rng.normal(0, 0.25, (self.width, HIDDEN)).astype(np.float32),
            self.rng.normal(0, 0.1, HIDDEN).astype(np.float32),
            version=version,
        )
        if initial:
            self.policy.hidden.fill(0)
            self.policy.hidden[: len(initial.hidden)] = initial.hidden
            self.policy.output[:] = initial.output
        self.critic = np.zeros(self.width * 2, dtype=np.float32)
        self.parameters = [self.policy.hidden, self.policy.output, self.critic]
        self.m = [np.zeros_like(w) for w in self.parameters]
        self.v = [np.zeros_like(w) for w in self.parameters]
        self.updates = 0

    def episode(self, sim: Battle, *, sensor_seed: int | None = None):
        tracker = Tracker()
        rng = Random(sensor_seed) if sensor_seed is not None else None
        motion = Motion()
        samples = []
        while not sim.done:
            arena, shots = sense(sim, tracker, rng)
            now = sim.now
            origin, obs, valid = observation(
                motion, arena, shots, sim.enemies, now, self.policy.version
            )
            probs = probabilities(self.policy.logits(obs, valid))
            action = int(self.rng.choice(len(MOVES), p=probs))
            dx, dy = MOVES[action]
            command = (origin[0] + dx - arena.hero[0], origin[1] + dy - arena.hero[1])
            motion.sent(arena.hero, command, now + SEND_TIME)
            reward = sim.step(command)
            # Favor leaving the telegraph before impact and retaining escape routes.
            reward -= 0.06 * obs[action, 14] + 0.012 * (1 - obs[action, 17])
            reward -= 0.025 * obs[action, 19] + 0.035 * obs[action, 20]
            samples.append((obs, valid, action, probs[action], reward))
        return self.advantages(*map(np.asarray, zip(*samples)))

    def advantages(self, states, mask, actions, old, rewards, *, bootstrap=None):
        pooled = np.concatenate((states.mean(axis=1), states.max(axis=1)), axis=1)
        values = pooled @ self.critic
        advantages = np.empty_like(values)
        gae, next_value = 0.0, 0.0
        if bootstrap is not None:
            next_value = (
                np.concatenate((bootstrap.mean(axis=0), bootstrap.max(axis=0))) @ self.critic
            )
        for i in reversed(range(len(rewards))):
            residual = rewards[i] + 0.99 * next_value - values[i]
            gae = residual + 0.99 * 0.95 * gae
            advantages[i] = gae
            next_value = values[i]
        return states, mask, actions, old, pooled, advantages, advantages + values

    def learn(self, episodes):
        batch = [np.concatenate(part) for part in zip(*episodes)]
        adv = batch[-2]
        adv -= adv.mean()
        adv /= adv.std() + 1e-6
        for _ in range(4):
            order = self.rng.permutation(len(adv))
            for start in range(0, len(order), 256):
                idx = order[start : start + 256]
                obs, valid, act, old, pooled, a, returns = (part[idx] for part in batch)
                h = np.tanh(obs @ self.policy.hidden)
                p = probabilities(np.where(valid, h @ self.policy.output, -1e9))
                chosen = np.arange(len(idx)), act
                ratio = p[chosen] / old
                # Zero gradient where the clipped surrogate is active.
                active = np.where(a > 0, ratio < 1.2, ratio > 0.8)
                p[chosen] -= 1
                dz = (p * (active * ratio * a)[:, None]) / len(idx)
                dw = dz[:, :, None] * self.policy.output * (1 - h * h)
                self._adam(
                    [
                        obs.reshape(-1, self.width).T @ dw.reshape(-1, HIDDEN),
                        h.reshape(-1, HIDDEN).T @ dz.ravel(),
                        pooled.T @ (pooled @ self.critic - returns) / len(idx),
                    ]
                )

    def _adam(self, gradients):
        self.updates += 1
        for w, g, m, v in zip(self.parameters, gradients, self.m, self.v):
            m *= 0.9
            m += 0.1 * g
            v *= 0.999
            v += 0.001 * g * g
            w -= (
                0.003
                * (m / (1 - 0.9**self.updates))
                / (np.sqrt(v / (1 - 0.999**self.updates)) + 1e-8)
            )


def trial(sim: Battle, mode: str, policy: DodgePolicy, *, sensor_seed: int | None = None):
    motion = Motion(
        compensate=mode != "baseline",
        policy=policy if mode in ("hybrid", "network") else None,
        neural_boss=mode == "network",
    )
    tracker = Tracker()
    rng = Random(sensor_seed) if sensor_seed is not None else None
    edge = 0
    while not sim.done:
        arena, shots = sense(sim, tracker, rng)
        now = sim.now
        edge += int(sim.hero[1] >= 575)
        command = motion.plan(arena, shots, sim.enemies, now, now + FRAME_AGE).path[0]
        motion.sent(arena.hero, command, now + SEND_TIME)
        sim.step(command)
    return (sim.initial_hp - sim.hp, sim.elapsed, int(sim.hp > 0), edge / sim.tick)


def benchmark(
    policy: DodgePolicy, count: int, seed: int, *, tracked: bool = False, seconds: int = 8
):
    result = {}
    for mode in ("baseline", "compensated", "network", "hybrid"):
        scores = []
        per_boss = {}
        for boss in BOSSES:
            rows = [
                trial(
                    Battle(boss, seed + i, delay=1 + i % 3, ticks=round(seconds / TICK)),
                    mode,
                    policy,
                    sensor_seed=(seed + i) * 17 if tracked else None,
                )
                for i in range(count)
            ]
            scores.extend(rows)
            per_boss[boss] = np.mean(rows, axis=0).round(3).tolist()
        result[mode] = {
            "overall": np.mean(scores, axis=0).round(3).tolist(),
            "bosses": per_boss,
        }
        print(mode, result[mode], flush=True)
    return result


def replay_trials(policy, clips):
    # Identical non-overlapping windows and latency variants for both models.
    scores = []
    by_boss = {boss: [] for boss in BOSSES}
    for clip in clips:
        for i in range(0, len(clip) - 1, 160):
            window = clip[i : i + 161]
            if len(window) < 21:
                continue
            for delay in (1, 2, 3):
                sim = Battle(window[0].arena.boss, 0, replay=window, delay=delay)
                scores.append(trial(sim, "network", policy))
                by_boss[sim.boss].append(scores[-1])
    if not scores:
        raise ValueError("No usable boss clips in holdout")
    return {
        "trials": len(scores),
        "overall": np.mean(scores, axis=0).round(3).tolist(),
        "bosses": {
            boss: {"trials": len(rows), "metrics": np.mean(rows, axis=0).round(3).tolist()}
            for boss, rows in by_boss.items()
            if rows
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--updates", type=int, default=40)
    parser.add_argument("--trials", type=int, default=6, help="held-out scenarios per boss")
    parser.add_argument(
        "--seconds", type=int, default=8, help="length of each benchmark episode"
    )
    parser.add_argument(
        "--tracked",
        action="store_true",
        help="Evaluate with noisy detections and the live tracker",
    )
    parser.add_argument(
        "--evaluate", type=Path, help="load an existing policy instead of training"
    )
    parser.add_argument(
        "--recordings", type=Path, nargs="+", help="Attempt directories for replay training"
    )
    parser.add_argument(
        "--holdout", type=Path, help="Separate recorded attempt for evaluation only"
    )
    parser.add_argument(
        "--compare", type=Path, help="Reference weights for the same held-out volleys"
    )
    parser.add_argument(
        "--initial", type=Path, help="Fine-tune a local actor with a fresh critic"
    )
    args = parser.parse_args()
    if args.initial and args.evaluate:
        parser.error("--initial requires training")
    recordings = args.recordings or []
    if args.holdout and any(
        (p / "samples.jsonl").resolve() == (args.holdout / "samples.jsonl").resolve()
        for p in recordings
    ):
        parser.error("Keep the evaluation attempt out of training")
    if args.compare and not args.holdout:
        parser.error("--compare requires --holdout")
    if recordings and args.evaluate:
        parser.error("Use --recordings only for training")
    clips = [c for path in recordings for c in volleys(path) if len(c) >= 41]
    if recordings and not clips:
        parser.error("No usable boss clips in training recordings")
    if args.updates < 1 or args.trials < 1 or args.seed < 0 or args.seconds < 1:
        parser.error("Use positive counts and a nonnegative seed")
    args.out.mkdir(parents=True, exist_ok=False)
    report = {
        "seed": args.seed,
        "trials_per_boss": args.trials,
        "seconds": args.seconds,
        "tracked": args.tracked,
        "metrics": ["hits", "seconds", "survival_fraction", "bottom_fraction"],
        "training_clips": len(clips),
    }
    if args.evaluate:
        model = args.evaluate
    else:
        trainer = Trainer(args.seed, DodgePolicy.load(args.initial) if args.initial else None)
        schedule = (*BOSSES, "Frost Dragon")
        report["initial"] = str(args.initial) if args.initial else None
        total = 0
        replay_count = 0
        rng = Random(args.seed)
        by_boss = {boss: [c for c in clips if c[0].arena.boss == boss] for boss in BOSSES}
        print("training clips", {b: len(c) for b, c in by_boss.items()}, flush=True)
        for update in range(args.updates):
            episodes = []
            for boss in schedule:
                for delay in (1, 2, 3):
                    seed = args.seed + 3 * len(schedule) * update + len(episodes)
                    sensor = None
                    if by_boss[boss] and delay == 1 + update % 3:
                        choices = by_boss[boss]
                        clip = rng.choices(choices, weights=[len(c) for c in choices])[0]
                        offset = rng.randint(0, max(0, len(clip) - 161))
                        sim = Battle(
                            boss, seed, delay=delay, replay=clip[offset : offset + 161]
                        )
                        replay_count += 1
                    else:
                        sim = Battle(boss, seed, delay=delay)
                        if boss == "Frost Dragon" or (delay + update) % 3 == 2:
                            sensor = seed + 700000
                    episodes.append(trainer.episode(sim, sensor_seed=sensor))
                    total += sim.tick
            trainer.learn(episodes)
            if (update + 1) % 5 == 0:
                print("update", update + 1, "steps", total, flush=True)
        model = args.out / "dodge.npz"
        trainer.policy.save(model)
        report.update(
            episodes=args.updates * 3 * len(schedule), steps=total, replays=replay_count
        )
    report["model"] = model.name
    if args.holdout:
        held = volleys(args.holdout)
        report["replay"] = replay_trials(DodgePolicy.load(model), held)
        if args.compare:
            report["reference"] = replay_trials(DodgePolicy.load(args.compare), held)
        print("held-out", report, flush=True)
    report["scores"] = benchmark(
        DodgePolicy.load(model),
        args.trials,
        args.seed + 10000000,
        tracked=args.tracked,
        seconds=args.seconds,
    )
    (args.out / "results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
