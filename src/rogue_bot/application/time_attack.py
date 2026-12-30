"""Local pilot for one manually opened Wukong attempt."""

from collections import Counter, deque
from collections.abc import Callable
from dataclasses import replace
from time import monotonic
from typing import Literal

from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.domain.time_attack import Motion, Preference, Tracker, choose_skill, skill_name


def _reward(frame) -> Literal["Battle Supplies"] | tuple[str, ...] | None:
    if vision.supplies(frame):
        return "Battle Supplies"
    return vision.skills(frame)


def play(
    phone,
    cancelled: Callable[[], bool],
    report: Callable[[str], None] = print,
    *,
    drag,
    training=None,
    policy: Preference | None = None,
    neural_boss: bool = False,
    boss_policies: dict[str, Preference] | None = None,
) -> int:
    """Never enter, retry, revive or dismiss the results screen."""
    if cancelled():
        return 0
    if not vision.ready(phone.frame()) or not vision.ready(phone.frame()):
        if training:
            training.event("stop", reason="not_ready")
        report("Open Time Attack and wait for 'Hold and drag below Wukong'.")
        return 0
    try:
        return _fly(
            phone,
            cancelled,
            report,
            drag,
            training,
            Motion(policy=policy, neural_boss=neural_boss, boss_policies=boss_policies),
        )
    finally:
        drag.release()


def _fly(phone, cancelled, report, drag, training, motion: Motion) -> int:
    last_seen = monotonic()
    picked = False
    moves = 0
    levels: Counter[str] = Counter()
    supplies_taken = 0
    health: deque[int] = deque(maxlen=6)
    shots, enemies = Tracker(), Tracker(90)
    generation = None
    last_result_check = 0.0
    last_boss = None
    last_center = None
    last_position_at = 0.0
    # Require consecutive verified gameplay frames before starting any drag.
    # The boss death animation can hide the HUD for six seconds before
    # Battle Supplies opens. Wait without touching the screen.
    while not cancelled():
        if monotonic() - last_seen >= (12 if motion.pacing.boss else 6):
            report("Lost the arena and reward screens.")
            if training:
                training.event("stop", reason="screen_timeout")
            break
        frame = phone.frame()
        if arena := vision.observe(frame):
            health.append(arena.hp_width)
            picked = False
            last_seen = monotonic()
            video = phone.last
            if generation != video.generation:
                drag.release()
                motion.reset()
                last_boss = None
                shots.tracks.clear()
                enemies.tracks.clear()
                generation = video.generation
                shots.update(arena.shots, video.timestamp)
                enemies.update(arena.enemies, video.timestamp)
                continue
            bullets = shots.update(arena.shots, video.timestamp)
            targets = enemies.update(arena.enemies, video.timestamp)
            # Damage flashes can hide the boss for several frames.
            if arena.boss_center:
                last_center = arena.boss_center
                last_position_at = video.timestamp
            elif (
                arena.boss
                and arena.boss == last_boss
                and video.timestamp - last_position_at < 0.18
            ):
                arena = replace(arena, boss_center=last_center)
            else:
                last_center = None
            last_boss = arena.boss
            decision = motion.plan(arena, bullets, targets, video.timestamp, monotonic())
            path = decision.path
            if not path:
                drag.release()
                motion.reset()
                continue
            move = path[0]
            if cancelled():
                break
            sent = drag.move(arena.hero, move, cancelled)
            if sent:
                motion.sent(arena.hero, move, monotonic())
            elif drag.point is None:
                motion.reset()
            moves += int(sent)
            if training:
                training.sample(
                    frame,
                    video.timestamp,
                    arena,
                    bullets,
                    targets,
                    move,
                    sent,
                    path=path,
                    tactic=decision.tactic,
                    plan_origin=decision.origin,
                )
            continue

        drag.release()
        generation = None
        if not picked and (reward := _reward(frame)):
            if _reward(phone.frame()) != reward or cancelled():
                continue
            if reward == "Battle Supplies":
                point, name = (159, 500), reward
            else:
                index = choose_skill(
                    reward, levels, max(health, default=0), supplies_taken=supplies_taken
                )
                point, name = (vision.COLUMNS[index], 250), skill_name(reward[index])
            if phone.tap(point, False, cancelled=cancelled):
                if reward == "Battle Supplies":
                    supplies_taken += 1
                else:
                    levels[name] += 1
                picked = True
                report(f"{name} ({moves} moves)")
                if training:
                    training.event(
                        "supplies" if reward == "Battle Supplies" else "skill",
                        name=name,
                        offer=reward,
                    )
                last_seen = monotonic()
        elif monotonic() - last_result_check > 0.4:
            last_result_check = monotonic()
            if result := vision.result(frame):
                report(f"Time Attack {result}")
                if training:
                    training.event("result", time=result)
                break
    return moves
