"""Fresh masked PPO, supervised warm start and rollout diagnostics for the v5 actor."""

import json
from dataclasses import dataclass, field

import numpy as np

from rogue_bot.adapters.dodge import HIDDEN, DodgePolicy
from rogue_bot.domain.time_attack import MOVES, Motion
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, TICK
from tools.boss_wukong import DAMAGE
from tools.control_wukong import VARIANTS
from tools.teacher_wukong import Teacher
from tools.train_wukong import Trainer, observation, probabilities


@dataclass
class Trace:
    states: list = field(default_factory=list)
    masks: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    old: list = field(default_factory=list)
    ticks: list = field(default_factory=list)
    rewards: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    interventions: list = field(default_factory=list)
    bootstrap: np.ndarray | None = None
    damage: int = 0


def rollout(trial, policy, *, mode="ppo", long=False, penalty="both"):
    """Never use teacher commands or missing-frame releases as PPO actions."""
    sim = trial.sim
    teacher = Teacher(controls=VARIANTS["both"]) if mode in ("teacher", "dagger") else None
    motion = teacher or Motion()
    trace = Trace()
    warmup = True
    while not sim.done:
        sample = trial.read()
        command = None
        loss = 0.0
        if sample is None:
            motion.reset(gap=True)
            warmup = True
        elif warmup:
            motion.warmup(sample[0], sim.now)
            warmup = False
        else:
            arena, shots, enemies = sample
            origin, state, mask = observation(motion, *sample, sim.now, policy.version)
            if not mask.any():
                raise ValueError("No legal action")
            if teacher:
                decision = teacher.plan(*sample, sim.now, sim.now + FRAME_AGE)
                if decision.override == "teacher":
                    trace.labels.append((state, mask, teacher.target))
                if mode == "teacher" and decision.path:
                    command = decision.path[0]
                    if decision.guard:
                        trace.interventions.append(
                            (sim.tick, decision.proposed, command, decision.guard)
                        )
            if mode != "teacher":
                p = probabilities(policy.logits(state, mask))
                action = (
                    trial.actions.choices(range(len(MOVES)), weights=p.tolist())[0]
                    if mode == "ppo"
                    else int(p.argmax())
                )
                if not mask[action] or not p[action] > 0:
                    raise ValueError("Invalid sampled action")
                dx, dy = MOVES[action]
                command = origin[0] + dx - arena.hero[0], origin[1] + dy - arena.hero[1]
                if mode == "ppo":
                    trace.ticks.append(sim.tick)
                    trace.states.append(state)
                    trace.masks.append(mask)
                    trace.actions.append(action)
                    trace.old.append(p[action])
                    trace.commands.append(command)
                    if (
                        not long
                        and penalty != "no-exit"
                        and state[0, 17] > 0
                        and state[action, 17] == 0
                    ):
                        loss = 0.08
            if command is not None:
                motion.sent(arena.hero, command, sim.now + SEND_TIME)
            else:
                motion.reset()
        event = len(sim.events)
        trial.step(command)
        damage = sum(e.value for e in sim.events[event:] if e.name in DAMAGE)
        trace.damage += damage
        if not long and penalty != "no-damage":
            loss += damage / 10
        trace.rewards.append(TICK - loss)
    if mode == "ppo" and trace.states and sim.truncated:
        frame = trial.read()
        trace.bootstrap = (
            observation(motion, *frame, sim.now, policy.version)[1]
            if frame
            else trace.states[-1]
        )
    return trace


def pool(states):
    return np.concatenate((states.mean(axis=-2), states.max(axis=-2)), axis=-1)


def experience(trace, critic, gamma):
    """Semi-Markov GAE. Keep the time and reward of intervening UP and warmup ticks."""
    states = np.asarray(trace.states)
    pooled = pool(states)
    values = pooled @ critic
    next_value = 0 if trace.bootstrap is None else pool(trace.bootstrap) @ critic
    gae = 0.0
    advantages = np.empty_like(values)
    stop = len(trace.rewards)
    for i in reversed(range(len(trace.ticks))):
        start = trace.ticks[i]
        elapsed = stop - start
        reward = sum(gamma**k * r for k, r in enumerate(trace.rewards[start:stop]))
        gae = reward + gamma**elapsed * next_value - values[i] + (gamma * 0.95) ** elapsed * gae
        advantages[i] = gae
        next_value = values[i]
        stop = start
    return (
        states,
        np.asarray(trace.masks),
        np.asarray(trace.actions),
        np.asarray(trace.old),
        pooled,
        advantages,
        advantages + values,
    )


class Student(Trainer):
    def imitate(self, labels):
        states, mask, targets = map(np.asarray, zip(*labels, strict=True))
        if np.any(targets[~mask]) or not np.allclose(targets.sum(axis=1), 1):
            raise ValueError("Invalid teacher distribution")
        for _ in range(4):
            h = np.tanh(states @ self.policy.hidden)
            p = probabilities(np.where(mask, h @ self.policy.output, -1e9))
            dz = (p - targets) / len(states)
            dw = dz[:, :, None] * self.policy.output * (1 - h * h)
            self._adam(
                [
                    states.reshape(-1, self.width).T @ dw.reshape(-1, HIDDEN),
                    h.reshape(-1, HIDDEN).T @ dz.ravel(),
                    np.zeros_like(self.critic),
                ]
            )
        return float(-np.sum(targets * np.log(p.clip(1e-30))) / len(states))

    def update(self, episodes):
        states, mask, actions, old, pooled, _, returns = [
            np.concatenate(part) for part in zip(*episodes, strict=True)
        ]
        chosen = np.arange(len(states)), actions
        if not mask[chosen].all() or not (old > 0).all():
            raise ValueError("Illegal action or missing probability")

        def distribution():
            return probabilities(self.policy.logits(states, mask))

        if not np.allclose(distribution()[chosen], old, rtol=1e-4, atol=1e-10):
            raise ValueError("Stale PPO batch")
        self.learn(episodes)
        p = distribution()
        ratio = p[chosen].astype(float) / old
        if (
            not all(
                np.isfinite(a).all() for a in [*self.parameters, *self.m, *self.v, p, returns]
            )
            or not (ratio > 0).all()
        ):
            raise ValueError("Invalid PPO update")
        return dict(
            actions=len(actions),
            entropy=float(-(p * np.log(p.clip(1e-30))).sum(axis=1).mean()),
            kl=float(np.mean(ratio - 1 - np.log(ratio))),
            clip_fraction=float(np.mean(abs(ratio - 1) > 0.2)),
            critic_mse=float(np.mean((pooled @ self.critic - returns) ** 2)),
        )

    def save(self, path):
        with path.open("xb") as file:
            np.savez(
                file,
                version=self.policy.version,
                hidden=self.policy.hidden,
                output=self.policy.output,
                critic=self.critic,
                updates=self.updates,
                rng=json.dumps(self.rng.bit_generator.state),
                m0=self.m[0],
                m1=self.m[1],
                m2=self.m[2],
                v0=self.v[0],
                v1=self.v[1],
                v2=self.v[2],
            )

    @classmethod
    def load(cls, path):
        actor = cls(0, DodgePolicy.load(path))
        with np.load(path, allow_pickle=False) as data:
            actor.critic[:] = data["critic"]
            actor.updates = int(data["updates"].item())
            actor.rng.bit_generator.state = json.loads(data["rng"].item())
            for name, arrays in (("m", actor.m), ("v", actor.v)):
                for i, array in enumerate(arrays):
                    array[:] = data[f"{name}{i}"]
        return actor
