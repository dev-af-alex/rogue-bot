"""Offline targeted boss PPO and paired tests of the complete movement controller."""

import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import MOVES, Motion, Tracker
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, TICK
from rogue_bot.domain.time_attack_survival import Survival
from tools.train_wukong import Trainer, observation, probabilities, sense

# Start on the warning, except for the Dragon's continuous opening barrage.
DRILLS = {
    "bat_charge": (6, 40),
    "owl_fans": (12, 96),
    "lantern_blast": (18, 38),
    "dragon_charge": (24, 48),
    "dragon_barrage": (24, 76),
}
DAMAGE = ("charge_hit", "blast_hit", "shot_hit", "contact", "boss_contact")


def exercise(name: str, seed: int, delay: int):
    rng = Random(seed + 500000)
    wave, ticks = DRILLS[name]
    return Survival(
        seed,
        wave=wave,
        ticks=ticks,
        delay=delay,
        start=(rng.randint(55, 265), rng.randint(435, 600)),
        start_at_warning=name != "dragon_barrage",
    )


def drill(
    policy: DodgePolicy, name: str, seed: int, delay: int, trainer: Trainer | None = None
):
    """Sample for PPO, use greedy unassisted actions for evaluation."""
    sim = exercise(name, seed, delay)
    motion = Motion()
    tracker = Tracker()
    noise = Random(seed + 1000000)
    samples = []
    while not sim.done:
        arena, shots = sense(sim, tracker, noise)
        origin, obs, valid = observation(
            motion, arena, shots, sim.enemies, sim.now, policy.version
        )
        logits = policy.logits(obs, valid)
        if trainer:
            probs = probabilities(logits)
            action = int(trainer.rng.choice(len(MOVES), p=probs))
        else:
            action = int(logits.argmax())
        dx, dy = MOVES[action]
        command = origin[0] + dx - sim.hero[0], origin[1] + dy - sim.hero[1]
        motion.sent(arena.hero, command, sim.now + SEND_TIME)
        hp = sim.hp
        reward = sim.step(command)
        if trainer:
            # Dense shaping is confined to the drills. Long runs score elapsed time.
            row = obs[action]
            reward -= (hp - sim.hp) / 5
            if arena.shelter:
                reward += 0.32 * row[34] + 0.1 * row[24] - 0.12 * row[23]
            if arena.warnings:
                reward -= 0.12 * row[33] + 0.08 * (1 - row[32])
            reward -= 0.07 * row[19] + 0.04 * row[20] + 0.02 * (1 - row[17])
            samples.append((obs, valid, action, probs[action], reward))
    if trainer:
        return trainer.advantages(*map(np.asarray, zip(*samples)))
    return sum(e.value for e in sim.events if e.name in DAMAGE)


def train(initial: Path, out: Path, seed: int, updates: int):
    trainer = Trainer(seed, DodgePolicy.load(initial), version=5)
    trainer.policy.save(out / "initial.npz")
    steps = 0
    for i in range(updates):
        batch = []
        for j, name in enumerate(DRILLS):
            for delay in (1, 2, 3):
                key = seed + (i * len(DRILLS) + j) * 3 + delay - 1
                episode = drill(trainer.policy, name, key, delay, trainer)
                steps += len(episode[0])
                batch.append(episode)
        trainer.learn(batch)
        if (i + 1) % 25 == 0 or i + 1 == updates:
            trainer.policy.save(out / f"actor-{i + 1:04d}.npz")
            print(i + 1, "updates,", steps, "steps", flush=True)
    return dict(seed=seed, updates=updates, episodes=updates * len(DRILLS) * 3, steps=steps)


def long_run(policy: DodgePolicy | None, seed: int, delay: int, seconds: int):
    sim = Survival(seed, delay=delay, ticks=round(seconds / TICK))
    motion = Motion(policy=policy, neural_boss=policy is not None)
    tracker = Tracker()
    noise = Random(seed + 1000000)
    tactics = Counter()
    while not sim.done:
        arena, shots = sense(sim, tracker, noise)
        decision = motion.plan(arena, shots, sim.enemies, sim.now, sim.now + FRAME_AGE)
        tactics[decision.tactic] += 1
        command = decision.path[0]
        motion.sent(arena.hero, command, sim.now + SEND_TIME)
        sim.step(command)
    return dict(
        seed=seed,
        delay=delay,
        seconds=round(sim.now, 2),
        wave=sim.wave,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        events=Counter(e.name for e in sim.events),
        tactics=tactics,
        died=sim.terminated,
    )


def paired(job):
    before, after, seed, delay, seconds, count = job
    results = []
    for path in (before, after):
        policy = DodgePolicy.load(path)
        scores = {
            name: [drill(policy, name, seed * count + 100000 + i, delay) for i in range(count)]
            for name in DRILLS
        }
        run = long_run(policy, seed, delay, seconds)
        results.append(dict(run=run, drills=scores))
    return results


def compare(
    initial: Path,
    candidate: Path,
    seed: int,
    trials: int,
    seconds: int,
    count: int,
    workers: int,
):
    jobs = [(initial, candidate, seed + i, 1 + i % 3, seconds, count) for i in range(trials)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        pairs = list(pool.map(paired, jobs))
    report = {}
    for idx, path in enumerate((initial, candidate)):
        runs = [pair[idx]["run"] for pair in pairs]
        scores = {}
        for name in DRILLS:
            losses = [d for pair in pairs for d in pair[idx]["drills"][name]]
            scores[name] = dict(clean=losses.count(0), trials=len(losses), damage=sum(losses))
        summary = dict(
            mean=round(sum(r["seconds"] for r in runs) / trials, 2),
            survived=sum(not r["died"] for r in runs),
            drills=scores,
        )
        print(path, summary, flush=True)
        report[("before", "after")[idx]] = dict(actor=str(path), runs=runs, summary=summary)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--initial", type=Path, required=True)
    parser.add_argument(
        "--candidate", type=Path, help="Compare two policies instead of training"
    )
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--updates", type=int, default=150)
    parser.add_argument("--trials", type=int, default=12)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--drills", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if (
        min(args.updates, args.trials, args.seconds, args.workers, args.drills) < 1
        or args.seed < 0
    ):
        parser.error("Use positive counts and a nonnegative seed")
    args.out.mkdir(parents=True, exist_ok=False)
    if args.candidate:
        result = compare(
            args.initial,
            args.candidate,
            args.seed,
            args.trials,
            args.seconds,
            args.drills,
            args.workers,
        )
    else:
        result = train(args.initial, args.out, args.seed, args.updates)
    (args.out / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
