"""Local recognition of the equipment tab and the scrolling Stats Details table."""

from functools import cache

import cv2
import numpy as np

from rogue_bot.adapters.catalog import build_catalog
from rogue_bot.adapters.vision.ocr import read, recognize_mask
from rogue_bot.domain.build import reading, stat_names
from rogue_bot.domain.layout import STANDARD


def equipment(frame):
    for layout in STANDARD.candidates():
        # Three dark strokes separated by the light background of the details button.
        stripe = frame[(274 - layout.center) * 4 : (284 - layout.center) * 4, 838, 1]
        if (
            len(spans(stripe < 110)) == 3
            and read(frame, layout.dialog(12, 355, 95, 374)) == "Equipment"
            and read(frame, layout.header(111, 84, 157, 98)) == "Shuriken"
        ):
            return layout
    return None


def details(frame):
    for layout in STANDARD.candidates():
        if read(frame, layout.dialog(100, 140, 218, 162)) == "Stats Details":
            return layout
    return None


# Occupancy of the compact game font. In particular Tesseract reads 44 as 46 or 4L.
GLYPHS = {
    "0": ".###./#####/##.##/##.##/##.##/##.##/.###.",
    "1": "..###/#####/...##/...##/...##/...##/...##",
    "2": "####./#.###/...##/..##./.##../###../#####",
    "3": "####./..###/...##/.###./...##/#.###/####.",
    "4": ".##../.##../.#.../##.##/#####/#####/...##",
    "5": "#####/#####/####./#####/...##/#####/####.",
    "6": ".####/##.../##.../#####/##.##/##.##/.###.",
    "7": "#####/#####/...##/..##./..##./.##../.##..",
    "8": ".###./##.##/##.##/.####/##.##/##.##/.###.",
    "9": ".###./##.##/##.##/#####/...##/...##/####.",
    "b": "##.../##.../####./##.##/##.##/##.##/####.",
}
TEMPLATES = np.array(
    [[ch == "#" for ch in template if ch != "/"] for template in GLYPHS.values()]
)


def spans(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def glyph(mask):
    mask = mask[mask.any(axis=1)]
    h, w = mask.shape
    if h <= 10 and w <= 10:
        return "."
    if h <= 10 and w > 10:
        return "-"
    if 17 <= h <= 23 and 17 <= w <= 21:
        return "+"
    if 24 <= w <= 27 and 30 <= h <= 34:
        return "%"
    if 31 <= w <= 35 and 20 <= h <= 25:
        return "m"
    if not (14 <= w <= 23 and 27 <= h <= 34):
        raise ValueError((w, h))
    cells = cv2.resize(mask.astype("float32"), (5, 7), interpolation=cv2.INTER_AREA)
    distances = np.mean((TEMPLATES - cells.ravel()) ** 2, axis=1)
    first, second = np.argsort(distances)[:2]
    if distances[first] > 0.14 or distances[second] - distances[first] < 0.012:
        raise ValueError("Ambiguous digit")
    return tuple(GLYPHS)[first]


@cache
def known_stats():
    return stat_names(build_catalog())


def stat_label(label):
    label = label.replace(" us ", " vs ").replace("®", "%")
    if label not in known_stats():
        raise ValueError(label)
    return label


def parse_page(frame, layout):
    top = (184 - layout.center) * 4
    mask = frame[top : top + 1436, 136:1136, 1] < 130
    rows = []
    for y, end in spans(mask.any(axis=1)):
        if y < 5 or end > len(mask) - 5 or end - y < 6:
            continue
        text = (~mask[y - 5 : end + 5, :796] * 255).astype("uint8")
        label = recognize_mask(text, False)
        value = mask[y:end, 796:]
        if not value.any() and label.endswith(("Basic Stats", "Advanced Stats", "Final Stats")):
            continue
        try:
            label = stat_label(label)
        except ValueError:
            enlarged = cv2.resize(text, None, fx=1.5, fy=1.5)
            label = stat_label(recognize_mask(enlarged, False))
        number = "".join(glyph(value[:, a:b]) for a, b in spans(value.any(axis=0)))
        rows.append(reading(label, number))
    return rows


def same_table(before, after, layout):
    top = (184 - layout.center) * 4
    region = np.s_[top : top + 1436, 136:1136, 1]
    return np.array_equal(before[region] < 130, after[region] < 130)
