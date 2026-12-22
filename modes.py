"""Navigation before the first roll. Never accept a model-suggested Elite start."""

import re
from dataclasses import dataclass
from itertools import groupby

import numpy as np

from vision import crop, home_title, read


@dataclass(frozen=True)
class Mode:
    title: str
    energy: int
    default_level: int | None = None


MODES = {"adventure": Mode("Adventure", 5), "elite": Mode("Elite", 15, 82)}
ENTRY_SCREENS = {"home", "challenge", "elite", "notice"}
SCROLL = {"earlier", "later"}


def energy_balance(frame):
    rect = (138, 49, 187, 69)
    label = read(frame, rect)
    # Compression can turn the capacity "44" into "b4". Keep the
    # original balance and require a complete numeric reading on retry.
    balance, separator, capacity = (part.strip() for part in label.partition("/"))
    if not separator or not balance.isdecimal():
        return None
    if not capacity.isdecimal():
        retry = re.fullmatch(r"(\d+)\s*/\s*\d+", read(frame, rect, 0))
        if not retry or retry[1] != balance:
            return None
    return int(balance)


def button_color(frame, x, y):
    b, g, r = np.median(crop(frame, (x - 1, y - 1, x + 2, y + 2)), axis=(0, 1))
    if r > 220 and g > 160 and b < 55:
        return "yellow"
    if b > 195 and 155 < r < 225 and abs(g - r) < 15:
        return "grey"
    return "unknown"


def elite_dialog(frame):
    start = read(frame, (115, 406, 202, 427))
    price = read(frame, (158, 426, 181, 443)).upper()
    label = read(frame, (120, 461, 201, 489), 0).lower()
    view = {"screen": "elite"}
    if start != "START" or button_color(frame, 112, 415) != "yellow":
        return view
    plus = button_color(frame, 213, 466)
    for count in (1, 2, 3):
        if (
            price == f"X{count*5}"
            and label == f"{count}x reward"
            and plus == ("grey" if count == 3 else "yellow")
        ):
            view["cost"] = count * 5
    return view


def header_rows(frame):
    # Left border of every unlocked chapter title stays clear of the text.
    stripe = frame[::4, 44, :].astype(int)
    dark = np.max(abs(stripe - [91, 55, 50]), axis=1) < 9
    for visible, rows in groupby(range(111, 635), key=dark.__getitem__):
        band = list(rows)
        if visible and 17 <= len(band) <= 24:
            yield band[0] - 1


def challenge_move(levels, target):
    if not levels:
        return None
    if target < min(levels):
        return "earlier"
    if target > max(levels):
        return "later"
    return None


def map_name_from_title(title):
    # Adventure: "2-100. Atlantis XXV". Elite: "81. Elysium (Elite) XXI".
    name = re.sub(r"^\d+(?:\s*-\s*\d+)?[.)]?\s*", "", title.strip())
    name = re.split(r"\s*\(Elite\)", name, maxsplit=1, flags=re.I)[0]
    return re.sub(r"\s+(?:[IVXLCDM]+|\d+)$", "", name.strip(), flags=re.I)


def challenge_screen(frame, level):
    view = {"screen": "challenge"}
    levels = []
    for y in header_rows(frame):
        label = read(frame, (9, y, 249, y + 22))
        match = re.match(r"^(\d+)\.\s+.+\(Elite\)", label)
        if not match:
            continue
        number = int(match[1])
        levels.append(number)
        if number != level:
            continue
        if y + 135 >= 635:
            return dict(view, move="later", levels=levels)
        if (
            read(frame, (121, y + 110, 198, y + 132)) == "READY"
            and button_color(frame, 126, y + 116) == "yellow"
        ):
            return dict(
                view,
                level=number,
                map_name=map_name_from_title(label),
                ready_y=y + 120,
                energy=energy_balance(frame),
            )
        return view
    return dict(view, levels=levels, move=challenge_move(levels, level))


def label(frame, box, threshold=0):
    return re.sub("[^A-Z0-9]", "", read(frame, box, threshold).upper())


def footer_cross(frame):
    """Find a cream X on a purple button below a seasonal offer."""
    if not isinstance(frame, np.ndarray) or frame.shape[:2] != (2772, 1272):
        return None
    centers = np.arange(600, 670)
    matches = np.ones(len(centers), dtype=bool)
    for offsets, color, tolerance in (
        ([(0, 0), (-8, -8), (8, -8), (-8, 8), (8, 8)], [195, 228, 255], 30),
        ([(0, -10), (0, 10), (-10, 0), (10, 0), (-15, -15), (15, 14)], [69, 38, 50], 18),
    ):
        for dx, dy in offsets:
            pixels = frame[4 * (centers + dy), 4 * (159 + dx)]
            matches &= np.max(abs(pixels.astype(int) - color), axis=1) <= tolerance
    hits = centers[matches]
    if hits.size and hits[-1] - hits[0] <= 5:
        return int(np.median(hits))
    return None


def event_notice(frame):
    if y := footer_cross(frame):
        return {"screen": "notice", "footer_y": y}
    # The dim footer fades in after the promotion. Never tap the Go Now button.
    if (
        label(frame, (95, 655, 223, 674), 25) == "TAPANYWHERETOCLOSE"
        or label(frame, (125, 655, 194, 673), 25) == "TAPTOCLOSE"
    ):
        return {"screen": "notice"}
    if read(frame, (44, 149, 274, 179)) == "Album Ending Soon!":
        return {"screen": "wait", "reason": "notice opening"}
    return None


def entry_screen(frame, level):
    notice = event_notice(frame)
    if notice:
        return notice
    if read(frame, (97, 138, 220, 165)) == "Elite Mode":
        return elite_dialog(frame)
    if "star challenge" in read(frame, (89, 77, 229, 107), 160, True).lower():
        return challenge_screen(frame, level)
    if read(frame, (208, 510, 265, 530)) != "Challenge":
        return None
    top = np.median(crop(frame, (226, 559, 229, 564)), axis=(0, 1))
    bottom = np.median(crop(frame, (226, 586, 229, 590)), axis=(0, 1))
    is_on = top[0] > 215 and top[2] > 175 and bottom[0] < 90
    is_off = top[0] < 90 and 100 < bottom[0] < 145
    if is_on and read(frame, (90, 551, 191, 583)) == "READY":
        return {"screen": "home", "mode": "elite"}
    chapter = home_title(frame)
    if chapter and is_off and label(frame, (143, 578, 165, 594), 180) == "X5":
        return {
            "screen": "home",
            "mode": "adventure",
            "chapter": chapter,
            "map_name": map_name_from_title(chapter),
        }
    return None


def entry_action(view, series):
    screen = view["screen"]
    next_home = series.next_home()
    if next_home is None:
        return None, None
    if screen == "notice":
        return "close_notice", (159, view.get("footer_y", 665))
    finished = next_home == "done"
    if screen == "home":
        if finished:
            return "done", None
        current = view.get("mode")
        if current not in MODES:
            return None, None
        if current != series.mode:
            return "toggle", (217, 581)
        if current == "elite":
            return "challenge", (237, 505)
        return "home", (141, 573)
    if screen == "challenge":
        if finished or series.mode != "elite":
            return "back", (32, 662)
        if view.get("move") in SCROLL:
            return view["move"], None
        if (
            view.get("level") == series.level
            and view.get("ready_y")
            and (view.get("energy") or 0) >= MODES["elite"].energy
        ):
            return "ready", (159, view["ready_y"])
        return None, None
    if screen == "elite":
        if not series.selected or finished or series.mode != "elite":
            return "cancel", (159, 549)
        if view.get("cost") in (5, 10):
            return "increase", (224, 474)
        if view.get("cost") == MODES["elite"].energy:
            return "home", (159, 424)
    return None, None
