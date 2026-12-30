"""Local Daily Routine detectors. Check nested dialogs before the home screen."""

import re

import cv2

from rogue_bot.adapters.vision import daily_ads, daily_modes
from rogue_bot.adapters.vision import daily_rewards as rewards
from rogue_bot.adapters.vision.entry import (
    energy_balance,
    entry_screen,
    event_notice,
    footer_cross,
)
from rogue_bot.adapters.vision.ocr import crop, read
from rogue_bot.adapters.vision.pixels import near
from rogue_bot.domain.daily import PATROL_CAP, PATROL_INTERVAL, Patrol
from rogue_bot.domain.daily_modes import DailyModes
from rogue_bot.domain.daily_rewards import Energy, Quests, Store, VipCards


def patrol_seconds(text):
    match = re.fullmatch(r"Patrol time:\s*(?:(\d{2}):)?([0-5]\d):([0-5]\d)", text, re.I)
    if match:
        hours, minutes, seconds = map(int, match.groups("0"))
        total = hours * 3600 + minutes * 60 + seconds
        if total <= PATROL_CAP:
            return total


def red_dot(frame):
    region = crop(frame, (135, 448, 169, 480))
    mask = cv2.inRange(region, (0, 0, 185), (115, 110, 255))
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        _, _, w, h = cv2.boundingRect(contour)
        if 20 <= w <= 80 and 0.75 < w / h < 1.3 and cv2.contourArea(contour) > w * h * 0.5:
            return True
    return False


def patrol(frame):
    if not (
        footer_cross(frame, 544, 551) == 547
        and near(frame, 51, 481, [0, 193, 249])
        and near(frame, 263, 481, [59, 224, 192])
        and read(frame, (110, 107, 208, 135)) == "Patrol"
        and read(frame, (40, 467, 155, 494)) == "Quick Patrol"
        and read(frame, (172, 468, 267, 494)) == "Claim"
    ):
        return None
    timer = (104, 273, 250, 297)
    seconds = patrol_seconds(read(frame, timer, 120))
    if seconds is None:
        seconds = patrol_seconds(read(frame, (115, 273, 240, 296), 120))
    if seconds is None:
        seconds = patrol_seconds(read(frame, timer, 0))
    return dict(screen="patrol", seconds=seconds, dot=red_dot(frame))


def remaining(frame, x):
    for threshold in (120, 100, 180):
        label = read(frame, (x - 42, 424, x + 42, 442), threshold)
        if match := re.fullmatch(r"Remaining:\s*(\d{1,2})", label):
            return int(match[1])
    return None


def video_icon(frame):
    b, g, r = map(int, frame[396 * 4, 75 * 4])
    return b - g > 40 and r - g > 40 and bool(frame[399 * 4, 71 * 4].min() > 165)


def energy_icon(frame):
    # The turquoise lightning bolt is separate from the numeric multiplier.
    for x, y in ((203, 395), (208, 395), (205, 401), (203, 405)):
        b, g, r = map(int, frame[y * 4, x * 4])
        if not (b > 155 and g > 180 and min(b, g) - r > 55):
            return False
    return True


def quick_balance(frame):
    balance = energy_balance(frame)
    if balance is not None:
        return balance
    # The notification badge can overlap the left margin of the energy bar.
    retry = re.fullmatch(r"(\d+)/\d+", read(frame, (140, 51, 185, 66)))
    return int(retry[1]) if retry else None


def quick_patrol(frame):
    if (
        footer_cross(frame, 486, 493) != 489
        or read(frame, (69, 188, 249, 221)) != "Quick Patrol"
    ):
        return None
    ads, uses = remaining(frame, 98), remaining(frame, 219)
    free = video_icon(frame) and read(frame, (90, 387, 145, 414)) == "Free"
    price = read(frame, (214, 387, 255, 414))
    cost = (
        int(price[1:]) if energy_icon(frame) and re.fullmatch(r"[xX]\d{1,2}", price) else None
    )
    return dict(
        screen="quick_patrol",
        ads=ads,
        energy_uses=uses,
        free=free,
        cost=cost,
        energy=quick_balance(frame) if uses else None,
    )


def detect(frame, activity):
    state = activity.tasks.get(activity.phase)
    if state is not None:
        if notice := event_notice(frame):
            return notice
        if activity.awaiting_ad and (close := daily_ads.close_button(frame)):
            return close
        return task_screen(frame, state)
    view = entry_screen(frame, activity.level, include_energy=False)
    if view and view["screen"] == "home":
        view["bag"] = read(frame, (168, 510, 206, 530)) == "Patrol"
        view.update(rewards.home_controls(frame))
    return view


def task_screen(frame, state):
    if isinstance(state, Patrol):
        panel = patrol_screen(frame, state)
    elif isinstance(state, Store):
        panel = rewards.store(frame)
        if not panel and state.pending and rewards.chest_reward(frame):
            return {"screen": "chest_reward"}
    elif isinstance(state, Energy):
        panel = rewards.energy(frame)
    elif isinstance(state, DailyModes):
        panel = daily_modes.detect(frame, state)
    elif isinstance(state, Quests):
        panel = rewards.quests(frame)
        if not panel and state.chest is not None:
            panel = rewards.quest_reward(frame)
    elif isinstance(state, VipCards):
        panel = rewards.vip(frame)
    else:
        panel = None
    if panel:
        return panel
    if rewards.reward_prompt(frame):
        return {"screen": "daily_reward"}
    return None


def patrol_screen(frame, state):
    if (state.claiming or state.pending) and rewards.reward_prompt(frame):
        return {"screen": "patrol_reward"}
    return quick_patrol(frame) if state.quick_open else patrol(frame)


def stale(frame, view, activity):
    current = detect(frame, activity)
    if not current:
        return True
    if view["screen"] == current["screen"] == "patrol":
        # The clock may tick during OCR. Do not cross the claim boundary.
        before, after = view["seconds"], current["seconds"]
        if before is None or after is None or not 0 <= after - before <= 3:
            return True
        if (before > PATROL_INTERVAL) != (after > PATROL_INTERVAL):
            return True
        return activity.plan(view) != activity.plan(current) or view["dot"] != current["dot"]
    return current != {k: v for k, v in view.items() if k not in {"task", "reason"}}
