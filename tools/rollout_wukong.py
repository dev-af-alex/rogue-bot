"""Generate private numerical survival episodes and optionally train PPO on fresh batches."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import MOVES, Motion
from rogue_bot.domain.time_attack_patterns import ENEMIES
from rogue_bot.domain.time_attack_sim import BOSSES, SEND_TIME, TICK
from rogue_bot.domain.time_attack_survival import BUILD, Survival
from tools.train_wukong import Sensors, Trainer, observation, probabilities


def rollout(sim: Survival, trainer: Trainer, *, seed: int, tracked: bool, e1: bool = False):
    """Use one behavior policy throughout. State i+1 follows transition i."""
    rng = np.random.default_rng(seed)
    sensors = Sensors("e1" if e1 else "e0" if tracked else "ideal", seed + 1)
    motion = Motion()
    states = []
    masks = []
    metadata = []
    objects = []
    offsets = [0]
    units = []
    unit_offsets = [0]
    actions = []
    commands = []
    rewards = []
    likelihoods = []
    while True:
        arena, shots, enemies = sensors.read(sim)
        now = sim.now
        origin, obs, mask = observation(
            motion, arena, shots, enemies, now, trainer.policy.version
        )
        states.append(obs)
        masks.append(mask)
        metadata.append(
            (
                sim.tick,
                sim.wave,
                *sim.hero,
                *origin,
                sim.hp,
                sim.maximum,
                sim.encounter.hp if sim.encounter else 0,
                sim.level,
                sim.xp,
                *(arena.boss_center or (-1, -1)),
                *(arena.shelter or (-1, -1)),
                *(sim.skills[s] for s in BUILD),
            )
        )
        large = set(arena.large_shots)
        for group, kind in ((shots, 0), (enemies, 2)):
            for tr in group:
                label = 1 if kind == 0 and tr.position in large else kind
                objects.append((label, tr.id, *tr.position, tr.vx, tr.vy, now - tr.seen))
        for kind, points in ((3, arena.warnings), (4, arena.gems)):
            objects.extend((kind, 0, x, y, 0, 0, 0) for x, y in points)
        offsets.append(len(objects))
        # Simulator labels for diagnostics only. Never pass exact HP to the actor.
        units.extend(
            (u.ident, tuple(ENEMIES).index(u.kind), u.hp, int(u.armed)) for u in sim.units
        )
        unit_offsets.append(len(units))
        if sim.done:
            break
        if not mask.any():
            raise ValueError("No valid actions")
        probs = probabilities(trainer.policy.logits(obs, mask))
        action = int(rng.choice(len(MOVES), p=probs))
        dx, dy = MOVES[action]
        command = (origin[0] + dx - sim.hero[0], origin[1] + dy - sim.hero[1])
        motion.sent(arena.hero, command, now + SEND_TIME)
        actions.append(action)
        likelihoods.append(probs[action])
        commands.append(command)
        rewards.append(sim.step(command))
    terminated = np.zeros(len(actions), dtype=bool)
    truncated = np.zeros_like(terminated)
    terminated[-1] = sim.terminated
    truncated[-1] = sim.truncated
    return dict(
        state=np.asarray(states, np.float32),
        mask=np.asarray(masks, bool),
        action=np.asarray(actions, np.int16),
        command=np.asarray(commands, np.int16),
        reward=np.asarray(rewards, np.float32),
        probability=np.asarray(likelihoods, np.float32),
        terminated=terminated,
        truncated=truncated,
        telemetry=np.asarray(metadata, np.int32),
        objects=np.asarray(objects, np.float32).reshape(-1, 7),
        offsets=np.asarray(offsets, np.int32),
        units=np.asarray(units, np.int32).reshape(-1, 4),
        unit_offsets=np.asarray(unit_offsets, np.int32),
        event_name=np.asarray([e.name for e in sim.events]),
        event_tick=np.asarray([e.tick for e in sim.events], np.int32),
        event_value=np.asarray([e.value for e in sim.events], np.int32),
    )


def experience(trainer, episode):
    states = episode["state"]
    return trainer.advantages(
        states[:-1],
        episode["mask"][:-1],
        episode["action"],
        episode["probability"],
        episode["reward"],
        bootstrap=states[-1] if episode["truncated"][-1] else None,
    )


def generate(
    out: Path,
    *,
    episodes: int,
    seed: int,
    waves: list[int],
    ticks: int,
    tracked: bool,
    e1: bool = False,
    initial: Path | None = None,
    batch_size: int = 0,
):
    if min(episodes, ticks) < 1 or not waves or min(waves) < 1 or min(seed, batch_size) < 0:
        raise ValueError("Invalid collection settings")
    trainer = Trainer(seed, DodgePolicy.load(initial) if initial else None, version=4)
    out.mkdir(parents=True, exist_ok=False)
    trainer.policy.save(out / "actor-0000.npz")
    summary = []
    pending = []
    events = Counter()
    update = 0
    transitions = 0
    for i in range(episodes):
        wave = waves[i % len(waves)]
        delay = 1 + (i // len(waves) + i % len(waves)) % 3
        sim = Survival(seed + i, wave=wave, ticks=ticks, delay=delay)
        episode = rollout(sim, trainer, seed=seed + i + 1000000, tracked=tracked, e1=e1)
        name = f"episode-{i:05d}.npz"
        np.savez_compressed(out / name, **episode)
        events.update(e.name for e in sim.events)
        transitions += sim.tick
        summary.append(
            dict(
                file=name,
                seed=seed + i,
                action_seed=seed + i + 1000000,
                delay=delay,
                start_wave=wave,
                end_wave=sim.wave,
                steps=sim.tick,
                terminated=sim.terminated,
                actor=f"actor-{update:04d}.npz",
            )
        )
        if batch_size:
            pending.append(experience(trainer, episode))
            if len(pending) == batch_size or i + 1 == episodes:
                trainer.learn(pending)
                pending.clear()
                update += 1
                trainer.policy.save(out / f"actor-{update:04d}.npz")
    manifest = dict(
        schema=1,
        policy_version=trainer.policy.version,
        seed=seed,
        tracked=tracked or e1,
        e1=e1,
        tick_seconds=TICK,
        horizon=ticks,
        moves=MOVES,
        bosses=BOSSES,
        episodes=summary,
        transitions=transitions,
        events=events,
        updates=update,
        final_actor=f"actor-{update:04d}.npz",
        telemetry="tick wave x y projected_x projected_y hp max_hp boss_hp level xp boss_x boss_y shelter_x shelter_y".split()
        + list(BUILD),
        object_columns="kind id x y vx vy age".split(),
        object_kinds=["shot", "large_shot", "enemy", "warning", "gem"],
        unit_columns=["id", "kind", "hp", "armed"],
        unit_kinds=list(ENEMIES),
    )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--initial", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--episodes", type=int, default=12)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--waves", type=int, nargs="+", default=[1, 3, 6, 12, 18, 24])
    sensor = parser.add_mutually_exclusive_group()
    sensor.add_argument(
        "--tracked", action="store_true", help="Drop and jitter shot detections before tracking"
    )
    sensor.add_argument("--e1", action="store_true", help="Track both noisy shots and enemies")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Update PPO after this many fresh episodes. Zero freezes the actor.",
    )
    args = parser.parse_args()
    result = generate(
        args.out,
        seed=args.seed,
        initial=args.initial,
        episodes=args.episodes,
        ticks=round(args.seconds / TICK),
        waves=args.waves,
        tracked=args.tracked,
        e1=args.e1,
        batch_size=args.batch_size,
    )
    print(result["transitions"], "steps,", result["updates"], "updates,", result["final_actor"])


if __name__ == "__main__":
    main()
