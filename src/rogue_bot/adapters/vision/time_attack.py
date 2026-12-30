"""Wukong Time Attack on the English 1272 × 2772 layout."""

import re

import cv2
import numpy as np

from rogue_bot.adapters.vision import ocr
from rogue_bot.domain.time_attack import Arena, Point

COLUMNS = (65, 159, 253)
# The countdown shrinks onto a fixed 56 px white rim.
_Y, _X = np.ogrid[-58:59, -58:59]
_RIM = (np.abs(np.hypot(_X, _Y) - 56) < 1.5).astype(np.uint8)
_SY, _SX = np.ogrid[-40:41, -40:41]
_SHIELD = (np.abs(np.hypot(_SX, _SY) - 37.5) < 1.5).astype(np.uint8)


def _small(frame):
    return cv2.resize(frame, (318, 693), interpolation=cv2.INTER_AREA)


def _hud(image, dim=False):
    # The skull, EXP badge and timer background remain fixed as the map scrolls.
    # Animated rays behind rewards can brighten the dimmed HUD.
    tolerance = 30 if dim else 14
    factor = 0.3 if dim else 1.0

    def matches(*samples, limit=tolerance):
        return all(
            np.max(np.abs(image[y, x] - np.array(color) * factor)) < limit
            for x, y, color in samples
        )

    # The reward animation can cover the left side of the timer with stars.
    timer = matches((271, 59, (45, 21, 26))) and (dim or matches((177, 60, (45, 21, 26))))
    if not timer:
        return False
    if matches(
        (110, 50, (186, 194, 227)),
        (102, 55, (157, 164, 198)),
        (36, 52, (48, 147, 73)),
        (221, 50, (45, 21, 26)),
    ):
        return True
    # The skull replaces the EXP badge and a boss health bar appears.
    if not matches((35, 50, (186, 194, 227)), (27, 55, (162, 170, 203))):
        return False
    if matches((300, 81, (42, 19, 24))):
        return True
    # At full HP the red fill covers the dark sample, including behind Level Up.
    # Check both sides of the title and use a tighter tolerance on the dimmed HUD.
    red = (77, 47, 255)
    return matches(
        (271, 59, (45, 21, 26)),
        (60, 81, red),
        (60, 90, red),
        (285, 90, red),
        (300, 81, red),
        limit=8 if dim else 14,
    )


def ready(frame) -> bool:
    return (
        _hud(_small(frame))
        and ocr.read(frame, (94, 234, 225, 262)) == "Time Attack"
        and ocr.read(frame, (47, 610, 270, 636)) == "Hold and drag below Wukong"
    )


def supplies(frame) -> bool:
    image = _small(frame)
    return (
        _hud(image, dim=True)
        and all(
            np.max(np.abs(image[500, x].astype(int) - (59, 224, 192))) < 14 for x in (108, 210)
        )
        and ocr.read(frame, (83, 144, 234, 178)) == "Battle Supplies"
        and ocr.read(frame, (98, 484, 220, 518)) == "Take"
    )


def skills(frame) -> tuple[str, ...] | None:
    if not _hud(_small(frame), dim=True):
        return None
    # Opening the synergies row shifts the entire panel up.
    for offset in (0, -15):
        if (
            ocr.read(frame, (111, 151 + offset, 202, 181 + offset)) == "Level Up!"
            and ocr.read(frame, (105, 187 + offset, 215, 205 + offset)) == "Pick one skill"
        ):
            names = tuple(
                ocr.read(frame, (x - 45, 285 + offset, x + 45, 306 + offset)) for x in COLUMNS
            )
            return names if all(sum(c.isalpha() for c in name) >= 3 for name in names) else None
    return None


def _blobs(mask):
    for x, y, w, h, area in cv2.connectedComponentsWithStats(mask)[2][1:]:
        yield int(x), int(y), int(w), int(h), int(area)


def _marker(image, cx: int, cy: int) -> Point:
    # The white contact disc is centered on Wukong. A projectile can
    # obscure the leading part of the HP bar and bias its x coordinate.
    patch = image[cy - 10 : cy + 11, cx - 18 : cx + 13]
    white = cv2.inRange(patch, (175, 175, 175), (255, 255, 255))
    for x, y, w, h, area in _blobs(white):
        if 9 <= w <= 13 and 9 <= h <= 13 and 65 <= area <= 135:
            return cx - 18 + x + w // 2, cy - 10 + y + h // 2
    return cx, cy


def _shielded_hero(image) -> tuple[Point, int] | None:
    # During a hit the cyan shield can outlast the marker and the gold cloud.
    # Require the rim around the expected center of a nearby HP bar.
    cyan = cv2.inRange(image, (145, 115, 40), (255, 230, 150))
    if cv2.countNonZero(cyan) < 330:
        return None
    field = image[351:623]
    bars = cv2.inRange(field, (65, 185, 65), (130, 237, 130))
    bars |= cv2.inRange(field, (62, 63, 220), (100, 95, 255))
    for x, y, w, h, area in _blobs(bars):
        cx, cy = x + 46, y + 351 + 35
        if cx > 270 or cy > 650 or not (3 <= w <= 35 and 2 <= h <= 4 and area >= w * 1.5):
            continue
        # Search ±3 pixels. Reject solid blue sprites.
        patch = cyan[cy - 43 : cy + 44, cx - 43 : cx + 44]
        if not 330 <= cv2.countNonZero(patch) <= 2000:
            continue
        scores = cv2.matchTemplate(patch, _SHIELD, cv2.TM_CCORR)
        _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
        if score >= 330 * 255:
            return (cx + dx - 3, cy + dy - 3), w
    return None


def _hero(image) -> tuple[Point, int] | None:
    return _shielded_hero(image) or _cloud_hero(image)


def _sliver_hero(frame, image) -> tuple[Point, int] | None:
    # At 2 HP only two native columns remain. Averaging four columns erases red.
    if frame.shape[:2] != (2772, 1272):
        return None
    red = cv2.inRange(frame[1400:2496, :1008], (62, 63, 240), (86, 87, 255))
    for left, top, w, h, area in _blobs(red):
        if not (1 <= w <= 4 and 12 <= h <= 16 and area >= 0.9 * w * h):
            continue
        x, y = left // 4, 350 + top // 4
        if not (4 <= x < 252 and 350 < y < 620):
            continue
        # Require the empty dark bar, its white value, red costume and gold cloud.
        bar = image[y : y + 5, x + 1 : x + 32]
        if cv2.countNonZero(cv2.inRange(bar, (15, 5, 20), (35, 20, 40))) < 90:
            continue
        number = image[y - 13 : y - 2, x - 1 : x + 9]
        if cv2.countNonZero(cv2.inRange(number, (175, 175, 175), (255, 255, 255))) < 7:
            continue
        cx, cy = _marker(image, x + 46, y + 35)
        costume = image[cy - 27 : cy + 5, cx - 13 : cx + 13]
        cloud = image[cy + 6 : cy + 30, cx - 20 : cx + 20]
        if (
            cv2.countNonZero(cv2.inRange(costume, (0, 0, 180), (120, 125, 255))) >= 60
            and cv2.countNonZero(cv2.inRange(cloud, (0, 115, 180), (145, 255, 255))) > 140
        ):
            return (cx, cy), 1
    return None


def _cloud_hero(image) -> tuple[Point, int] | None:
    # The left edge stays fixed when the HP bar shrinks and turns red.
    bars = cv2.inRange(image, (65, 185, 65), (120, 237, 120))
    bars |= cv2.inRange(image, (62, 63, 240), (86, 87, 255))
    for x, y, w, h, area in _blobs(bars):
        if x < 252 and 350 < y < 620 and 1 <= w <= 35 and 2 <= h <= 4 and area >= w * 1.5:
            cx, cy = x + 46, y + 35
            if x < 10:
                # The HP bar sticks to the border while the hero keeps moving.
                gold = cv2.inRange(image[cy + 6 : cy + 30, :76], (0, 115, 180), (145, 255, 255))
                pixels = np.nonzero(gold)[1]
                if len(pixels) > 140:
                    cx = int(np.median(pixels))
            if cx >= 18:
                cx, cy = _marker(image, cx, cy)
            cloud = image[cy + 6 : cy + 30, max(0, cx - 20) : cx + 20]
            if cv2.countNonZero(cv2.inRange(cloud, (0, 115, 180), (145, 255, 255))) > 140:
                return (cx, cy), w
    return None


def _warnings(image, hero_y: int) -> tuple[Point, ...]:
    # The Owl telegraphs a fan of red lanes. Ignore isolated red sprites.
    mask = cv2.inRange(image, (32, 18, 98), (85, 75, 183))
    if cv2.countNonZero(mask[300:640]) < 4500:
        return ()
    strip = mask[hero_y - 60 : hero_y + 60]
    cells = cv2.resize(strip, (32, 12), interpolation=cv2.INTER_AREA)
    return tuple(
        (int(x) * 10 + 5, hero_y - 55 + int(y) * 10) for y, x in np.argwhere(cells > 85)
    )


def _shelter(image) -> Point | None:
    field = image[290:]
    red = cv2.subtract(field[:, :, 2], field[:, :, 0])
    if np.count_nonzero(red > 14) < red.size * 0.6:
        return None
    white = cv2.inRange(field, (170, 170, 170), (255, 255, 255))
    # Padding allows a clipped rim and keeps coordinates relative to the center.
    scores = cv2.matchTemplate(np.pad(white, 58), _RIM, cv2.TM_CCORR)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score >= 460 * 255 and y >= 80:
        return x, y + 290
    return None


def _boss(image) -> str | None:
    # Only use this after _hud. The skull moves left during a boss fight.
    if image[50, 35, 2] < 180:
        return None
    white = cv2.inRange(image[79:94, 70:248], (175, 175, 175), (255, 255, 255))
    # Stable caption widths on this layout avoid OCR in the flight loop.
    left, _, width, _ = cv2.boundingRect(white)
    if abs(left + width / 2 - 89) < 4:
        for expected, name in (
            (59, "Bat Queen"),
            (101, "Thunder Owl King"),
            (87, "Lantern Demon"),
            (73, "Frost Dragon"),
        ):
            if abs(width - expected) <= 3:
                return name
    return "Boss"


def _frost_templates():
    # Frost Crescent has a pale outer rim, a blue band and a hollow center.
    y, x = np.ogrid[:54, -36:36]
    outer = np.hypot(x, y - 34)
    inner = np.hypot(x, y - 46)

    def average(region):
        # Match at one third of the arena resolution. Scores are fractions of
        # the template region covered by a binary 0/255 mask.
        patch = cv2.resize(region.astype(np.float32), (24, 18), interpolation=cv2.INTER_AREA)
        return patch / (255 * patch.sum())

    rim = average((outer <= 33) & (outer > 26) & (y <= 26))
    band = average((outer <= 26) & (inner > 29) & (y < 37)) - average(inner < 25)
    return rim, band, ((outer < 40) & (inner > 24)).astype(np.uint8) * 255


_FROST_RIM, _FROST_BAND, _FROST_ARC = _frost_templates()


def _frost_residual(hsv, blue):
    def match(mask, template):
        small = cv2.resize(mask, (106, 231), interpolation=cv2.INTER_AREA)
        return cv2.matchTemplate(small.astype(np.float32), template, cv2.TM_CCORR)

    cyan = cv2.inRange(hsv, (87, 45, 145), (108, 205, 255))
    rim = match(cv2.inRange(hsv, (70, 5, 125), (115, 53, 255)), _FROST_RIM)
    band = match(cyan, _FROST_BAND)
    score = rim + band
    peaks = score == cv2.dilate(score, np.ones((3, 3), np.uint8))
    arcs = np.zeros_like(blue)
    for y, x in np.argwhere(peaks & (rim >= 0.2) & (band >= 0.5) & (score >= 0.85)) * 3:
        arcs[y : y + 54, x : x + 72] |= _FROST_ARC
    # Closely spaced casts can merge into one peak. Keep other shades of blue.
    return blue & ~(cyan & cv2.dilate(arcs, np.ones((5, 13), np.uint8)))


def _enemies(
    hsv, boss: str | None, *, frost_filter: bool = False
) -> tuple[tuple[Point, ...], Point | None]:
    blue = cv2.inRange(hsv, (87, 45, 145), (153, 255, 255))
    groups = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((6, 10), np.uint8))
    residual = _frost_residual(hsv, blue) if frost_filter else None
    enemies = []
    center = None
    largest = 0
    for x, y, w, h, area in _blobs(groups):
        if w < 15 or h < 13 or area < 150 or area < w * h * 0.16:
            continue
        # Do not model a single large boss as a formation of smaller enemies.
        if boss and w >= 78 and h >= 70 and area > 2600 and w < 235:
            if area > largest:
                center = x + w // 2, y + h // 2
                largest = area
            continue
        # Preserve mixed groups when substantial blue remains outside the arcs.
        if (
            residual is not None
            and 22 <= w <= 135
            and 25 <= h <= 65
            and cv2.countNonZero(residual[y : y + h, x : x + w]) < 60
            and cv2.countNonZero(blue[y : y + h, x : x + w]) >= 300
        ):
            continue
        # Touching wings often join a whole row into one component.
        cols, rows = max(1, round(w / 42)), max(1, round(h / 34))
        for i in range(cols):
            for j in range(rows):
                enemies.append((x + int((i + 0.5) * w / cols), y + int((j + 0.5) * h / rows)))
    if boss == "Thunder Owl King":
        # Pale wing feathers stay visible through the Owl's damage flashes.
        panel = hsv[130:390]
        feathers = cv2.inRange(panel, (16, 40, 180), (32, 255, 255))
        feathers |= cv2.inRange(panel, (87, 24, 112), (135, 255, 255))
        wings = cv2.morphologyEx(feathers, cv2.MORPH_CLOSE, np.ones((9, 12), np.uint8))
        for x, y, w, h, area in _blobs(wings):
            if 80 < w < 177 and 70 < h < 180 and area > 3200:
                center = x + w // 2, 130 + y + h // 2
                break
    # Lantern Demon is red. Restrict its search to the upper boss area to
    # avoid matching Wukong, his clones or the red warning lanes.
    red = cv2.inRange(hsv[110:400], (0, 165, 114), (6, 255, 255))
    demon = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((14, 20), np.uint8))
    for x, y, w, h, area in _blobs(demon):
        if 85 <= w <= 165 and 75 <= h <= 145 and area > 3800:
            demon_center = (x + w // 2, 110 + y + h // 2)
            if boss:
                center = demon_center
            else:
                enemies.append(demon_center)
    return tuple(enemies), center


def _shots(hsv, image) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
    pink = cv2.inRange(hsv, (165, 155, 190), (179, 255, 255))
    orange = cv2.inRange(hsv, (5, 180, 210), (22, 255, 255))
    purple = cv2.inRange(hsv, (131, 120, 190), (141, 255, 255))
    # Neighbouring rings merge in a volley. Their bright cores stay separate.
    rims = pink | orange | purple
    cores = cv2.inRange(image, (165, 165, 165), (255, 255, 255))
    cores &= cv2.dilate(rims, np.ones((9, 9), np.uint8))
    shots = []
    large = []
    for x, y, w, h, area in _blobs(cores):
        if not (3 <= w <= 9 and 3 <= h <= 9 and 7 <= area <= 65):
            continue
        cx, cy = x + w // 2, y + h // 2
        if cx < 5 or cy < 5:
            continue
        if cv2.countNonZero(rims[cy - 5 : cy + 6, cx - 5 : cx + 6]) >= 16:
            shots.append((cx, cy))
            if w >= 7 or h >= 7:
                large.append((cx, cy))
    return tuple(shots), tuple(large)


def _damage_flash(image) -> bool:
    def red(strip):
        return np.median(strip[:, :, 2].astype(np.int16) - strip[:, :, 0])

    return bool(min(red(image[130:490, :8]), red(image[130:490, -8:])) >= 40)


def observe(frame, *, frost_filter: bool = False) -> Arena | None:
    image = _small(frame)
    if not _hud(image) or not (player := _hero(image) or _sliver_hero(frame, image)):
        return None
    hero, width = player
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    boss = _boss(image)
    hsv[: 105 if boss else 72] = 0
    # Ignore wave progress on the left.
    hsv[245:466, :40] = 0
    green = cv2.inRange(hsv, (32, 140, 170), (70, 255, 255))
    gems = tuple(
        (x + w // 2, y + h // 2)
        for x, y, w, h, a in _blobs(green)
        if 7 <= w <= 15 and 6 <= h <= 12 and a >= 35
    )
    enemies, center = _enemies(hsv, boss, frost_filter=frost_filter)
    shots, large = _shots(hsv, image)
    return Arena(
        hero,
        enemies,
        shots,
        gems,
        _warnings(image, hero[1]),
        width,
        boss,
        center,
        large,
        shelter=_shelter(image) if boss == "Lantern Demon" else None,
        damage_flash=_damage_flash(image),
    )


def result(frame) -> str | None:
    # A missing hero is usually a hit flash, not the end of the run.
    if _hud(_small(frame)):
        return None
    if ocr.read(frame, (104, 166, 215, 196)) != "Run over":
        return None
    if ocr.read(frame, (104, 195, 216, 220)) != "Time Attack":
        return None
    value = ocr.read(frame, (107, 235, 212, 276))
    return value if re.fullmatch(r"\d+:[0-5]\d[.]\d", value) else None
