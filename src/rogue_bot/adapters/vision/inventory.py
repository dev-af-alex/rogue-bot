"""Lossless ADB images of the Shuriken equipment and rune lists."""

import re
from dataclasses import dataclass

import cv2
import numpy as np

from rogue_bot.adapters.catalog import build_catalog
from rogue_bot.adapters.vision.ocr import crop, read, recognize_mask
from rogue_bot.adapters.vision.stats import equipment, spans
from rogue_bot.domain.inventory import Item, identify_item, rune
from rogue_bot.domain.layout import STANDARD

BADGES = {
    "Common": (147, 116, 117),
    "Great": (32, 132, 102),
    "Mythic": (65, 30, 147),
    "Legendary": (64, 97, 186),
    "Epic": (179, 48, 111),
    "Rare": (157, 107, 42),
}
RUNE_BANNERS = {
    "Common": (170, 134, 135),
    "Mythic": (75, 35, 170),
    "Legendary": (74, 112, 215),
    "Epic": (207, 56, 128),
    "Rare": (181, 124, 49),
    "Great": (37, 152, 118),
}
DIAMONDS = {
    "Epic": (200, 90, 170),
    "Rare": (188, 167, 60),
    "Great": (47, 180, 156),
    "Legendary": (0, 157, 201),
    "locked": (140, 68, 87),
    "empty": (91, 110, 117),
}


def color(pixel, palette, tolerance=25):
    for name, bgr in palette.items():
        if np.max(abs(pixel.astype(int) - bgr)) <= tolerance:
            return name
    raise ValueError(pixel)


def cross(frame, x, y):
    # Diagonals of the ivory X and dark background between the strokes.
    return all(
        frame[4 * (y + i), 4 * (x + j), 1] > 185
        for i, j in [(0, 0), (-4, -4), (4, 4), (-4, 4), (4, -4)]
    ) and all(frame[4 * y, 4 * (x + j), 1] < 110 for j in [-9, 9])


@dataclass(frozen=True)
class Card:
    title: int
    bars: tuple[int, ...]
    tab: str

    @property
    def close(self):
        return 159, 697 - self.title


def card(frame):
    brown = (abs(frame[:, 850].astype(int) - [35, 51, 89]) < 3).all(1)
    bars = tuple(round(i / 4) for i, j in spans(brown) if j - i >= 60)
    if not bars:
        return None
    y = bars[0] - 123
    if not 60 <= y <= 205 or not cross(frame, 159, 697 - y):
        return None
    if (
        np.max(abs(frame[(bars[0] + 8) * 4, 1146].astype(int) - [35, 51, 89])) > 3
        or np.max(abs(frame[(bars[0] + 8) * 4, 1152].astype(int) - [35, 51, 89])) < 4
    ):
        return None
    if "Basic Stat" not in read(frame, (31, bars[0], 120, bars[0] + 18)):
        return None
    if len(bars) > 1 and "Runes" in read(frame, (35, bars[1], 123, bars[1] + 18)):
        return Card(y, bars, "runes")
    return Card(y, bars, "item")


def stat_lines(frame, bars):
    i = bars[0]
    bottom = min(i + 52, bars[1] - 1) if len(bars) > 1 else i + 52
    b, g, _ = cv2.split(crop(frame, (34, i + 18, 268, bottom)))
    mask = (b > 213) | ((g > 214) & (b < 149))
    lines = recognize_mask((~mask * 255).astype("uint8"), True).splitlines()
    return [re.sub('[°"]$', "%", line) for line in lines]


def rank(frame, y):
    region = crop(frame, (151, y + 45, 168, y + 55))
    mask = np.linalg.norm(region.astype(int) - frame[(y + 44) * 4, 555], axis=2) > 53
    if not mask.any():
        return 0
    text = recognize_mask((~mask * 255).astype("uint8"), False)
    if not re.fullmatch(r"[+]?[1-4]", text):
        raise ValueError(text)
    return int(text[-1])


def header(frame, view, position):
    y = view.title
    title = read(frame, (45, y - 10, 273, y + 10))
    key, entry = identify_item(title, position, build_catalog())
    rarity = color(frame[(y + 44) * 4, 555], BADGES, 10)
    level = read(frame, (109, y + 95, 180, y + 114), 145, True)
    match = re.search(r"Level (\d+)/(\d+)", level)
    if not match:
        raise ValueError(level)
    return (
        key,
        entry["name"],
        entry["slot"],
        position,
        rarity,
        rank(frame, y),
        int(match[1]),
        int(match[2]),
    )


def socket_colors(frame, view):
    return [
        color(frame[(view.title + 109) * 4, x], DIAMONDS) for x in (207, 242, 277, 311, 346)
    ]


def item(frame, view, position):
    info = header(frame, view, position)
    infusion = 0
    bonuses = []
    if len(view.bars) > 1:
        i = view.bars[1]
        heading = read(frame, (35, i, 123, i + 18))
        if "Infusion" in heading:
            infusion = int(heading.split()[-1].replace("&", "4"))
            bonuses = stat_lines(frame, view.bars[1:])
    sockets = []
    if info[4] in build_catalog()["sockets"]["limits"]:
        sockets = socket_colors(frame, view)
    return Item(*info, stat_lines(frame, view.bars), infusion, bonuses, sockets)


def runes_tab(frame, view):
    y = 644 - view.title
    return (
        frame[(y - 2) * 4, 500, 0] > 115
        and read(frame, (134, y - 12, 186, y + 12), 135, True) == "Runes"
    )


def installed(frame, view, gear):
    if (
        header(frame, view, gear.position)[:5]
        != (gear.key, gear.name, gear.slot, gear.position, gear.rarity)
        or socket_colors(frame, view) != gear.sockets
    ):
        raise ValueError("Changed gear")
    result = []
    for index, rarity in enumerate(gear.sockets):
        cy = view.bars[1] + 34 + 32 * index
        if rarity in ("locked", "empty"):
            result.append(rarity)
        else:
            text = read(frame, (74, cy - 13, 251, cy + 13), 175, True, multiline=True)
            result.append(rune(gear.slot, rarity, text, build_catalog()))
    return result


def gear_grid(frame):
    return equipment(frame) == STANDARD and read(frame, (111, 389, 208, 411)) == "Equipment"


def same_grid(before, after):
    a, b = (f[1680:2500:4, 40:1230:4] for f in (before, after))
    return (cv2.absdiff(a, b).max(2) > 45).mean() < 0.035


def displacement(before, after):
    # The same bottom strip must reappear in the new viewport. Native pixels.
    scores = cv2.matchTemplate(
        after[1680:2496, :, 1], before[2244:2496, :, 1], cv2.TM_CCOEFF_NORMED
    )
    _, score, _, (_, offset) = cv2.minMaxLoc(scores)
    shift = 564 - offset
    if score < 0.86 or not 1 <= shift <= 550:
        raise ValueError((score, shift))
    return shift


def occupied(frame, x, y):
    region = crop(frame, (x - 12, y - 10, x + 12, y + 10))
    fraction = (np.max(abs(region.astype(int) - [46, 33, 35]), axis=2) > 15).mean()
    if fraction < 0.02:
        return False
    if fraction < 0.7:
        raise ValueError("Partial cell")
    return True


def thumbnail(frame, point):
    x, y = point
    if not 449 <= y <= 597:
        return None
    if read(frame, (x + 1, y - 25, x + 24, y - 12), 210) != "Lv.1":
        return None
    return crop(frame, (x - 29, y - 29, x + 29, y + 29)).copy()


def same_thumbnail(reference, current):
    if reference is None or current is None:
        return False
    # Align the full icon, including grade, level and badges. A high global
    # score alone could miss a small changed badge, so check both local ranges.
    template = reference[12:-12, 12:-12]
    scores = cv2.matchTemplate(current, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < 0.95:
        return False
    h, w = template.shape[:2]
    aligned = current[y : y + h, x : x + w]
    kernel = np.ones((5, 5), np.uint8)
    for a, b in ((template, aligned), (aligned, template)):
        above = cv2.subtract(a, cv2.dilate(b, kernel))
        below = cv2.subtract(cv2.erode(b, kernel), a)
        if np.max(np.maximum(above, below)[3:-3, 3:-3]) > 36:
            return False
    return True


def rune_grid(frame):
    return (
        frame[362 * 4, 225 * 4, 2] > 175
        and read(frame, (233, 388, 304, 408)) == "Merge"
        and read(frame, (111, 84, 157, 98)) == "Shuriken"
    )


def rune_card(frame):
    return (
        cross(frame, 289, 136)
        and read(frame, (43, 244, 126, 259), 160, True) == "Rune Attribute"
        and read(frame, (233, 388, 304, 408)) == "Merge"
    )


def spare_rune(frame, point):
    slot = read(frame, (101, 195, 154, 211), 205).lower()
    if slot not in ("weapon", "armor", "accessory", "ring"):
        raise ValueError(slot)
    quantity = read(frame, (82, 211, 148, 229), 215)
    match = re.fullmatch(r"Quantity: (\d+)", quantity)
    if not match:
        raise ValueError(quantity)
    rarity = color(frame[700, 240], RUNE_BANNERS)
    text = read(frame, (27, 258, 152, 297), 185, True, multiline=True)
    total = int(match[1])
    if total > 1:
        # Quantity in the popup includes other stacks of the same effect.
        x, y = point
        count = read(frame, (x + 6, y + 11, x + 26, y + 25), 185)
        stack = re.fullmatch(r"[xX×](\d+)", count)
        if not stack or int(stack[1]) > total:
            raise ValueError(count)
        total = int(stack[1])
    return rune(slot, rarity, text, build_catalog(), total)
