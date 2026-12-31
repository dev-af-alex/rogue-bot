"""Local Fishing Journey detectors, isolated from combat and generic pop-ups."""

import re

import cv2
import numpy as np

from rogue_bot.adapters.vision.entry import button_color, entry_screen
from rogue_bot.adapters.vision.ocr import read
from rogue_bot.adapters.vision.pixels import resample
from rogue_bot.domain.home import Card, PanelPage
from rogue_bot.domain.layout import HIGHER, STANDARD, layout_of

CAST_STRIP = np.s_[1812:2028:2, 312:960:2]


def _scale_masks(strip):
    green = cv2.inRange(strip, (0, 130, 0), (100, 255, 130))
    yellow = cv2.inRange(strip, (0, 125, 180), (115, 255, 255))
    return green, yellow


def _needle(green, yellow):
    if cv2.countNonZero(green) < 1000 or not 150 <= cv2.countNonZero(yellow) <= 650:
        return None
    _, _, width, height = cv2.boundingRect(green)
    # Wide targets span 130 preview pixels, with slight variation at the curved edges.
    if not (32 <= width <= 136 and height >= 60 and cv2.boundingRect(yellow)[3] >= 55):
        return None
    return round(float(yellow.nonzero()[1].mean()))


def cast_marker(strip):
    # Near the centre the needle itself can obscure the bright target.
    green, yellow = _scale_masks(strip)
    if cv2.countNonZero(green) < 100 and cv2.countNonZero(yellow) < 30:
        return "hidden"
    return _needle(green, yellow)


def casting_scale(frame):
    # Work in half-resolution pixels. The thin yellow needle splits the green band.
    strip = frame[CAST_STRIP]
    green, yellow = _scale_masks(strip)
    needle = _needle(green, yellow)
    if needle is None:
        return None
    x, _, width, _ = cv2.boundingRect(green)
    # Perfect is the brightest stripe. On a curved scale its centroid can be
    # several pixels from the midpoint of the entire green bounding box.
    bright = cv2.inRange(strip, (0, 227, 0), (55, 255, 110))
    if cv2.countNonZero(bright) < 800:
        return None
    target = round(float(bright.nonzero()[1].mean()))
    if abs(target - (x + width / 2)) > 9:
        return None
    return dict(screen="aim", target=target, needle=needle)


REEL_LABEL = np.s_[2200:2360:2, 580:690:2]


def aim_started(before, current):
    # The bait cost disappears from the reel when the aiming scale opens.
    # Ignore a transient darkening of the whole button on touch-down.
    yellow = cv2.inRange(current, (0, 150, 200), (110, 255, 255))
    had_label = (before[:, :, 2] < 170).mean() > 0.05
    return had_label and cv2.countNonZero(yellow) > 0.94 * yellow.size


def grade(frame):
    box = (108, 191, 212, 214)
    for rect in (box, HIGHER.dialog(*box), HIGHER.header(*box)):
        text = read(frame, rect, 110, green=True).rstrip("!")
        if text in {"Good", "Perfect"}:
            return text
    return None


# Centerline of the thinner tension gauge (in a 636×1386 preview).
_DX = np.arange(-135, 136)
_ARC = (2 * (945 + _DX**2 // 600), 2 * (318 + _DX))


def line_tension(frame):
    b, g, r = frame[_ARC].astype(int).T
    filled = (r > 160) & (r > b + 25)
    empty = (r < 80) & (g < 135) & (b < 155)
    length = int(filled.sum())
    # Reject isolated bright objects and bars that do not fill from the left.
    if length < 20 or not filled[:length].all() or (filled | empty).mean() <= 0.96:
        return None
    return round(100 * length / len(filled))


def fish_marker(frame):
    # The square travels down the water as distance drops. Its center stays
    # near x=434 and moves from y=709 at 80 m to y=829 at the dock.
    area = frame[1200:1820:2, 756:980:2]
    mask = cv2.inRange(area, (0, 40, 151), (125, 255, 255))
    candidates = []
    for x, y, w, h, count in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if not (25 < w < 95 and abs(w - h) < 5 and abs(x + w // 2 - 56) <= 4):
            continue
        if not 0.48 < count / (w * h) < 0.86:
            continue
        pixels = area[y : y + h, x : x + w]
        color = np.median(pixels, axis=(0, 1))
        for name, reference in (
            ("green", (60, 228, 196)),
            ("yellow", (0, 197, 254)),
            ("red", (99, 76, 253)),
        ):
            if np.max(abs(color - reference)) < 30:
                distance = max(0, round(float((229 - y - h / 2) / 1.5)))
                candidates.append(dict(color=name, distance=distance))
    return candidates[0] if len(candidates) == 1 else None


def line_sample(frame):
    marker = fish_marker(frame)
    return (marker["color"], line_tension(frame)) if marker else (None, None)


def event_icon(frame):
    home = entry_screen(frame, 82, include_energy=False)
    if not home or home["screen"] != "home":
        return None
    # Event slots move between weeks. Only act on a complete two-line label.
    cards = []
    layout = layout_of(home)
    for y in range(390, 169, -44):
        box = layout.header(271, y, 317, y + 23)
        label = read(frame, box, multiline=True)
        cards.append(Card(re.sub(r"\W", "", label), box[1] - 5))
    card = PanelPage("events", tuple(reversed(cards))).find("FishingJourney")
    return dict(screen="fishing_icon", y=card.y) if card else None


def retry_cross(frame, layout=STANDARD):
    for dx, dy in ((0, 0), (-8, -8), (8, -8), (-8, 8), (8, 8), (8, 0), (0, -8)):
        expected = [195, 228, 255] if abs(dx) == abs(dy) else [69, 38, 50]
        pixel = frame[4 * (463 - layout.center + dy), 4 * (159 + dx)]
        if np.max(abs(pixel.astype(int) - expected)) > 32:
            return False
    return True


def catch_weight(frame):
    raw = read(frame, (210, 110, 272, 149))
    # The badge font has an open 4 that OCR reads as L, even in isolation.
    # Keep corrections local to complete weight labels.
    match = re.fullmatch(r"([0-9]+|L)k[e¢]?g", raw)
    if not match:
        return raw
    digits = "4" if match[1] == "L" else match[1]
    return f"{digits}kg"


def reward(frame):
    if (
        read(frame, (111, 291, 210, 319)) == "Rewards"
        and read(frame, (72, 642, 251, 666)) == "Tap anywhere to claim"
    ):
        return dict(
            screen="caught",
            fish=read(frame, (70, 254, 250, 272)),
            weight=catch_weight(frame),
        )
    if (
        read(frame, (110, 222, 210, 252)) == "Rewards"
        and read(frame, (60, 614, 260, 641)) == "Tap anywhere to claim"
    ):
        return {"screen": "escaped"}
    return None


def event_layout(frame, threshold=180):
    # Match the title and balance in the same header. The reel stays fixed.
    for layout in STANDARD.candidates():
        if read(frame, layout.header(2, 45, 113, 70), threshold) == "Fishing Event":
            return layout
    return None


def progress_prompt(frame):
    # The dimmed reel and event title distinguish a lake milestone from shop
    # rewards, which use the same claim prompt and banner.
    if (
        np.max(abs(frame[2272, 560].astype(int) - [5, 41, 51])) >= 10
        or event_layout(frame, 35) is None
    ):
        return False
    prompt = read(frame, (60, 614, 260, 641))
    if prompt == "Tap anywhere to continue":
        return True
    if (
        prompt != "Tap anywhere to claim"
        or np.max(abs(frame[1288, 80].astype(int) - [71, 39, 51])) >= 16
    ):
        return False
    # Flying coins may cover the title but leave both gold edges visible.
    return read(frame, (110, 222, 210, 252)) == "Rewards" or all(
        np.max(abs(frame[1156, x].astype(int) - [57, 204, 247])) < 18 for x in (80, 1176)
    )


def panel_cross(frame, y):
    for dx, dy in ((0, 0), (-7, -7), (7, 7), (7, -7), (-7, 7), (-12, 0), (0, -13)):
        expected = [69, 37, 49] if dx == -12 or dy == -13 else [190, 222, 255]
        if np.max(abs(frame[4 * (y + dy), 4 * (159 + dx)].astype(int) - expected)) > 32:
            return False
    return True


def fishing_fund(frame):
    # The footer stays in place even when Claim All is greyed out.
    if np.max(abs(frame[2648, 128].astype(int) - [213, 240, 254])) > 35:
        return False
    return any(
        "fishing weight" in read(frame, layout.header(28, 190, 290, 217), threshold).lower()
        for layout in STANDARD.candidates()
        for threshold in (180, 120, 0)
    )


def ad_pack_available(frame, layout=STANDARD):
    # Only the first card can be an ad. Check both cyan edges and the
    # purple video tile with its light play symbol, never the paid rows.
    for x in (218, 274):
        blue, green, red = map(int, frame[4 * (287 - layout.center), 4 * x])
        if min(blue, green) < 170 or min(blue, green) - red < 50:
            return False
    blue, green, red = map(int, frame[4 * (284 - layout.center), 4 * 241])
    play = frame[4 * (286 - layout.center), 4 * 246]
    if blue - green < 60 or blue - red < 35 or play.min() < 175:
        return False
    if read(frame, layout.dialog(34, 240, 153, 259), 120) != "Ad Fishing Pack":
        return False
    limit = read(frame, layout.dialog(207, 258, 283, 270))
    return re.fullmatch(r"Daily Limit:\s*0/1", limit) is not None


def task_panel(frame, layout):
    # Ready tasks sort to the top. Do not scroll or follow GO shortcuts.
    if not panel_cross(frame, 622 - layout.center):
        return None
    if read(frame, layout.dialog(115, 182, 203, 211)) != "Tasks":
        return None
    bait = read(frame, layout.header(145, 50, 175, 69))
    if not bait.isdecimal():
        return None
    bar = frame[4 * (266 - layout.center), 4 * 268]
    bait_icon = frame[4 * (283 - layout.center), 4 * 50]
    full = np.max(abs(bar.astype(int) - [60, 228, 196])) < 32
    icon = np.max(abs(bait_icon.astype(int) - [207, 54, 127])) < 30
    ready = (
        full
        and icon
        and any(
            read(frame, layout.dialog(*box)).lower() in {"claim", "collect"}
            for box in ((232, 280, 275, 302), (229, 281, 277, 301), (230, 279, 276, 304))
        )
    )
    return layout.mark(dict(screen="fishing_tasks", ready=bool(ready), bait=int(bait)))


# None means a visible menu blocked recognition of the underlying lake.
NO_MENU = object()


def detect(frame, phase):
    layout = event_layout(frame)
    if layout is None:
        return overlay(frame, phase)
    if phase in {"initial", "returning"}:
        menu = event_menu(frame, layout)
        if menu is not NO_MENU:
            return menu
    if phase == "playing" and retry_cross(frame, layout):
        if read(frame, layout.dialog(105, 256, 213, 282)) == "Retry Now!":
            return layout.mark({"screen": "retry_fish"})
        return None
    if button_color(frame, 140, 568) != "yellow":
        # An empty bait balance may disable the reel. Still recognize the lake
        # so the last broken tackle can be exchanged before stopping.
        if (
            phase in {"initial", "returning"}
            and read(frame, layout.header(145, 50, 175, 69)) == "0"
            and read(frame, (113, 601, 139, 624)).lower() == "x1"
        ):
            return dict(screen="lake", bait=0)
        return None
    if phase == "playing":
        tension = line_tension(frame)
        if tension is not None and (marker := fish_marker(frame)):
            return dict(screen="tension", tension=tension, **marker)
        return None
    if phase == "aiming":
        return casting_scale(frame)
    return lake(frame, layout)


def overlay(frame, phase):
    if phase == "playing":
        return reward(frame)
    if phase in {"initial", "returning"} and fishing_fund(frame):
        return {"screen": "fishing_pass"}
    if phase in {"initial", "returning"} and exchange_currency(frame):
        # Downsample and restore to suppress video ringing around the
        # small multiplier and label. Recheck the entire dialog.
        dialog = exchange_dialog(frame)
        if dialog:
            return dialog
        return exchange_dialog(resample(frame))
    if phase in {"initial", "returning"} and progress_prompt(frame):
        return {"screen": "fishing_progress"}
    if (
        phase in {"initial", "returning"}
        and np.max(abs(frame[1332, 584].astype(int) - [207, 56, 128])) < 25
    ):
        if reward(frame) == {"screen": "escaped"}:
            for threshold in (160, 190, 230, 180):
                count = re.fullmatch(r"[xX](\d+)", read(frame, (144, 335, 174, 350), threshold))
                if count and 1 <= int(count[1]) <= 20:
                    return dict(screen="bait_reward", quantity=int(count[1]))
    if phase == "initial":
        return event_icon(frame)
    return None


def event_menu(frame, layout):
    if (
        panel_cross(frame, 613 - layout.center)
        and read(frame, layout.dialog(88, 174, 230, 202)) == "Event Packs"
    ):
        return layout.mark(
            dict(screen="fishing_packs", available=ad_pack_available(frame, layout))
        )
    if tasks := task_panel(frame, layout):
        return tasks
    if read(frame, layout.header(85, 181, 232, 209)) == "Exchange Shop":
        return exchange_shop(frame, layout)
    if read(frame, (90, 445, 235, 469)) == "Fishing Journey":
        bait = read(frame, layout.header(145, 50, 175, 69))
        return dict(
            screen="fishing_event",
            bait=int(bait) if bait.isdecimal() else None,
            pass_button=read(frame, (47, 589, 96, 610)) == "Pass",
            packs_button=read(frame, (21, 532, 67, 552)) == "Packs",
            tasks=read(frame, (223, 588, 269, 609)) == "Tasks",
        )
    return NO_MENU


def lake(frame, layout):
    bait = read(frame, layout.header(145, 50, 175, 69))
    if not bait.isdecimal():
        return None
    view = dict(screen="lake", bait=int(bait))
    if (
        read(frame, (113, 601, 139, 624)).lower() == "x1"
        and read(frame, (148, 572, 170, 595)) == "1"
    ):
        view["cost"] = 1
        if (
            all(
                frame[4 * y, 4 * x].min() > 225 for x, y in ((270, 658), (270, 670), (284, 663))
            )
            and frame[2624, 1148].max() < 100
            and frame[2680, 1136].max() < 100
        ):
            name = read(frame, (82, 650, 257, 678))
            total = re.fullmatch(r"(\d+)[,.]\d{2}KG", read(frame, (221, 540, 301, 559)))
            if total and re.fullmatch(r"[A-Z][A-Za-z' -]{2,30}", name):
                view.update(map_name=name, total_kg=int(total[1]), forward=True)
                goal = re.fullmatch(r"(\d+)[,.]\d{2}KG", read(frame, (221, 574, 301, 588)))
                if goal:
                    view["goal_kg"] = int(goal[1])
    return view


def broken_bait(frame, x, y):
    """Check the broken rod silhouette on lime, including the gap below the joint."""
    patch = frame[y * 4 - 56 : y * 4 + 56, x * 4 - 56 : x * 4 + 56]
    icon = cv2.resize(patch, (14, 14), interpolation=cv2.INTER_AREA)
    dark = cv2.inRange(icon, (0, 0, 0), (120, 155, 145)) > 0
    lime = cv2.inRange(icon, (0, 185, 155), (115, 255, 225)) > 0
    return (
        dark[3:6, 5:8].sum() >= 6
        and dark[2:4, 9:12].sum() >= 3
        and dark[8:11, 1:3].sum() >= 3
        and dark[9:12, 10:13].sum() >= 3
        and lime[8:12, 4:8].all()
    )


def exchange_shop(frame, layout):
    stock = read(frame, layout.header(145, 50, 175, 69))
    if not stock.isdecimal():
        return None
    # Bonus Sticker can occupy the first slot. Never follow the currency offer on the right.
    for dx in (0, 92):
        if read(frame, layout.header(28 + dx, 236, 107 + dx, 256)) != "Fishing Bait":
            continue
        text = read(frame, layout.header(30 + dx, 305, 103 + dx, 321), 120)
        limit = re.fullmatch(r"Event Limit:\s*(\d{1,2})/20", text)
        if not limit or int(limit[1]) > 20:
            continue
        price = read(frame, layout.header(68 + dx, 328, 94 + dx, 352))
        offer = price == "1" and broken_bait(frame, 61 + dx, 340 - layout.top)
        view = dict(
            screen="exchange_shop", used=int(limit[1]), stock=int(stock), offer=bool(offer)
        )
        if dx:
            view["middle"] = True
        return layout.mark(view)
    return None


def exchange_currency(frame):
    # The icon and stock/cost text are centred together on the green button.
    return any(broken_bait(frame, x, 419) for x in (143, 138, 133))


def exchange_dialog(frame):
    if (
        not exchange_currency(frame)
        or read(frame, (104, 198, 212, 223)) != "Exchange"
        or not any(read(frame, (128, 311, 191, 334), t) == "Bait" for t in (180, 170, 100))
        or read(frame, (221, 347, 261, 369)) != "Max"
    ):
        return None
    # The green button shows inventory / total cost. Match the reward
    # multiplier separately: Max must still cost exactly one tackle per bait.
    price = re.fullmatch(r"(\d+)/(\d+)", read(frame, (157, 405, 197, 433)))
    if not price:
        return None
    stock, cost = map(int, price.groups())
    if not 1 <= cost <= min(stock, 20):
        return None
    for threshold in (180, 190, 230, 160):
        count = read(frame, (142, 294, 175, 312), threshold).lower()
        if re.fullmatch(r"x\d+", count):
            if count == f"x{cost}":
                return dict(screen="exchange_bait", stock=stock, quantity=cost)
            return None
    return None
