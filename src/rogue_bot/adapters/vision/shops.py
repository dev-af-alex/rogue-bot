"""Silver shop, token balance and route cards."""

import cv2
import numpy as np

from rogue_bot.adapters.catalog import canonical
from rogue_bot.adapters.vision import ocr, pixels
from rogue_bot.adapters.vision.ocr import crop, white_text
from rogue_bot.domain.layout import HIGHER, STANDARD, RecognitionProfile


def enabled(frame, x, y, profile=RecognitionProfile()):
    # Shop price buttons are yellow when affordable, grey when disabled.
    blue, green, red = frame[y * 4, x * 4]
    b, g, r = profile.shop_button_bgr
    return blue < b and green > g and red > r


def silver_icon(frame, box):
    b, g, r = cv2.split(crop(frame, box))
    return ((b > 210) & (g > 155) & (r < 200)).mean() > 0.3


def token_layout(frame):
    return HIGHER if silver_icon(frame, (4, 42, 26, 49)) else STANDARD


def free_skill_icon(frame, y):
    return silver_icon(frame, (253, y + 43, 259, y + 49))


def silver_shop_layout(frame, offset=0):
    # Both SHOP and BLACK MARKET have the same silver tokens and bottom controls.
    prices = ((171, 283), (261, 360), (261, 445), (261, 535), (259, 284))
    # FREE pushes the silver icon left on both upgrades and skills.
    for x, y in (*prices, (165, 282), (253, 282)):
        y -= offset
        if silver_icon(frame, (x - 3, y - 3, x + 3, y + 3)) or (
            offset and silver_icon(frame, (x - 3, y - 7, x + 3, y - 1))
        ):
            break
    else:
        if not any(free_skill_icon(frame, y - offset) for y in STANDARD.shop_rows):
            return False
    return (
        ocr.read(frame, (40, 640, 123, 670)) == "Exit"
        and ocr.read(frame, (150, 632, 238, 657)) == "Reroll"
    )


def shop(frame, layout=STANDARD, profile=RecognitionProfile()):
    offset = layout.shop
    names = []
    for y in layout.shop_rows:
        # FREE can cover the usual probe. Check the yellow edge and the price together.
        if not (
            enabled(frame, 250, y + 45, profile)
            or (offset and enabled(frame, 250, y + 41, profile))
            or (
                free_skill_icon(frame, y)
                and enabled(frame, 250, y + 36, profile)
                and ocr.read(frame, (264, y + 37, 296, y + 54)) == "FREE"
            )
        ):
            names.append("")
            continue
        label = ocr.read(frame, (85, y, 290, y + 21), profile.shop_label_threshold)
        name = canonical(label)
        if not name:
            short = ocr.read(frame, (85, y, 242, y + 18), 185, green=True)
            if short.strip().lower() == "trash":
                names.append("")
                continue
            name = canonical(short)
        if not name:
            return None
        names.append(name)
    stat = ""
    if enabled(frame, 156, 280 - offset, profile):
        label = ocr.read(frame, (143, 246 - offset, 213, 268 - offset))
        stat = next((key for key in ("HP", "ATK", "DEF") if key in label), None)
        if not stat:
            # Exclude the green upgrade arrow and the sides of the stat tile.
            short = ocr.read(frame, (152, 248 - offset, 194, 266 - offset))
            if short not in ("HP", "Max HP", "ATK", "DEF"):
                return None
            stat = "HP" if short == "Max HP" else short
    refresh = ocr.read(frame, (167, 654, 236, 678))
    # Insufficient funds turn the price red. Require white digits or FREE.
    can_refresh = "FREE" in refresh or ocr.read(frame, (190, 653, 225, 676)).isdecimal()
    return {
        "screen": "shop",
        "skills": names,
        "stat": stat,
        "refresh": can_refresh,
        "balance_label": ocr.read(frame, layout.token_box),
        **({"shifted": True} if offset else {}),
    }


def shop_watch(layout, clock):
    """Animated silver digits often outlast the button animation."""
    previous = None
    since = 0

    def settled(image):
        nonlocal previous, since
        digits = white_text(crop(image, layout.token_box), 180)
        now = clock()
        if previous is None or cv2.countNonZero(cv2.absdiff(digits, previous)) > 32:
            previous, since = digits, now
            return False
        return now - since >= 0.10

    return settled


def path_icon(frame, x):
    b, g, r = cv2.split(crop(frame, (x - 26, 523, x + 26, 573)))
    roof = ((r > 140) & (g > 65) & (g < 190) & (b < 70)).mean()
    flame = ((g > 195) & (r < 80) & (b > 80)).mean()
    if roof > 0.15 and flame < 0.03:
        # The house has red tiles above the height of the shop awning.
        top = crop(frame, (x - 19, 512, x + 19, 534)).astype(int)
        if (np.max(abs(top - [54, 90, 189]), axis=2) < 19).mean() > 0.5:
            return "house"
        return "shop"
    # Black Market has a charcoal awning and a cyan flask, not an orange roof.
    awning = (b > 75) & (b < 95) & (g > 75) & (g < 95) & (r > 71) & (r < 91)
    flask = (b > 110) & (g > 110) & (r < 80)
    if awning.mean() > 0.22 and 0.01 < flask.mean() < 0.08:
        return "shop"
    if flame > 0.10 and roof < 0.07:
        return "camp"
    return None


def shop_path(frame, *, prefer_shop=False):
    icons = [path_icon(frame, x) for x in (100, 219)]
    if "house" in icons and "shop" in icons:
        prefer_shop = True
    # After "All campfires are removed" the Atlantis fork has a bare tile.
    # Do not treat every unreadable card as an empty alternative.
    if not prefer_shop and icons.count("shop") == 1 and None in icons:
        x = (100, 219)[icons.index(None)]
        tile = crop(frame, (x - 26, 535, x + 26, 585)).astype(int)
        if (np.max(abs(tile - [194, 203, 139]), axis=2) < 20).mean() > 0.65:
            icons[icons.index(None)] = "empty"
            prefer_shop = True
    if icons.count("shop") != 1 or (not prefer_shop and "camp" not in icons):
        # Two purple Path labels can survive a missed icon on animated frames.
        if all(
            np.max(abs(frame[620 * 4, x * 4].astype(int) - [122, 51, 71])) < 18
            for x in (143, 175, 262)
        ):
            reduced = pixels.resample(frame)
            icons = [path_icon(reduced, x) for x in (100, 219)]
            if icons.count("shop") == 1 and (prefer_shop or "camp" in icons):
                return read_path(reduced, icons, prefer_shop)
        return None
    view = read_path(frame, icons, prefer_shop)
    if view is None:
        # Thin lettering and the balance are clearer at the journal scale.
        view = read_path(pixels.resample(frame), icons, prefer_shop)
    return view


def read_path(frame, icons, prefer_shop):
    if (
        ocr.read(frame, (57, 606, 142, 631)).replace(" ", "") != "PathA"
        or ocr.read(frame, (176, 606, 262, 631)).replace(" ", "") != "PathB"
    ):
        return None
    view = {"screen": "path", "shop_side": "left" if icons[0] == "shop" else "right"}
    if "empty" in icons:
        return {**view, "alternative": "empty"}
    if "house" in icons:
        return {**view, "alternative": "house"}
    if prefer_shop:
        return view
    # Touching digits (notably 88) can merge at the default threshold.
    balance = token_layout(frame).token_box
    tokens = ocr.read(frame, balance)
    if not tokens.isdecimal():
        tokens = ocr.read(frame, balance, 225)
    return dict(view, tokens=int(tokens)) if tokens.isdecimal() else None
