"""Fixed 318 x 693 logical coordinates for the portrait Rogue Legend UI."""

import os
import re
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import miner
from native_ocr import Engine
from strategy import canonical

LOCAL = Path(__file__).resolve().parent / ".ocr/usr"
ENV = dict(os.environ, OMP_THREAD_LIMIT="1")
OCR = "tesseract"
OCR_CWD = None
if os.name != "nt" and LOCAL.exists():
    OCR = str(LOCAL / "bin/tesseract")
    ENV.update(
        LD_LIBRARY_PATH=str(LOCAL / "lib/x86_64-linux-gnu"),
        TESSDATA_PREFIX=str(LOCAL / "share/tesseract-ocr/5/tessdata"),
    )


def crop(frame, rect):
    x, y, right, bottom = rect
    return frame[y * 4 : bottom * 4, x * 4 : right * 4]


_worker = threading.local()


def reset_ocr_stats():
    _worker.stats = dict(calls=0, hits=0, seconds=0.0)


def ocr_stats():
    if not hasattr(_worker, "stats"):
        reset_ocr_stats()
    return _worker.stats


def read(frame, rect, threshold=180, green=False, *, multiline=False):
    started = time.perf_counter()
    stats = ocr_stats()
    stats["calls"] += 1
    try:
        return _read(frame, rect, threshold, green, multiline)
    finally:
        stats["seconds"] += time.perf_counter() - started


def ocr_engine():
    if not hasattr(_worker, "engine"):
        backend = os.getenv("ROGUE_OCR", "auto")
        if backend not in ("auto", "native", "cli"):
            raise ValueError("ROGUE_OCR must be auto, native or cli")
        engine = None
        if backend != "cli":
            data = ENV.get("TESSDATA_PREFIX")
            if data and OCR_CWD:
                data = Path(OCR_CWD) / data
            try:
                engine = Engine(LOCAL, OCR, data)
            except (OSError, AttributeError, RuntimeError):
                if backend == "native":
                    raise
        _worker.engine = engine
    return _worker.engine


def _read(frame, rect, threshold, green, multiline):
    region = crop(frame, rect)
    mask = (
        np.min(region, axis=2)
        if threshold
        else cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    )
    if green:
        mask = region[:, :, 1]
    if threshold:
        mask = np.where(mask > threshold, 0, 255).astype("uint8")
    # Cache only captions and names. Balances, prices and confirmations
    # always go through recognition, even if the previous pixels match.
    if rect not in CACHEABLE or mask.nbytes > 96000:
        return recognize_mask(mask, multiline)
    if not hasattr(_worker, "cache"):
        _worker.cache = {}
    cache = _worker.cache
    key = (rect, mask.shape, threshold, green, multiline, mask.tobytes())
    if key in cache:
        ocr_stats()["hits"] += 1
        return cache[key]
    result = recognize_mask(mask, multiline)
    if len(cache) >= 128:
        del cache[next(iter(cache))]
    cache[key] = result
    return result


CACHEABLE = {
    (40, 640, 123, 670), (150, 632, 238, 657), (70, 197, 245, 232),
    (76, 73, 242, 93), (76, 145, 242, 174), (80, 489, 235, 515),
    (52, 91, 266, 126), (70, 43, 245, 80), (80, 88, 235, 146),
    (40, 56, 279, 90), (50, 65, 272, 95), (32, 204, 290, 245),
    *((85, y, 290, y + 21) for y in (307, 397, 487)),
    *((89, y, 285, y + 20) for y in (266, 349, 432, 241, 324, 407, 490)),
}


def recognize_mask(mask, multiline):
    engine = ocr_engine()
    if engine:
        return engine.read(mask, 6 if multiline else 7)
    png = cv2.imencode(".png", mask)[1]
    result = subprocess.run(
        [OCR, "stdin", "stdout", "--psm", "6" if multiline else "7"],
        input=png.tobytes(),
        capture_output=True,
        env=ENV,
        cwd=OCR_CWD,
        timeout=5,
        check=True,
    )
    return result.stdout.decode().strip()


def enabled(frame, x, y):
    # Shop price buttons are yellow when affordable, grey when disabled.
    blue, green, red = frame[y * 4, x * 4]
    return blue < 50 and green > 145 and red > 205


def silver_shop_layout(frame):
    # Both SHOP and BLACK MARKET have the same silver tokens and bottom controls.
    for x, y in [(171, 283), (261, 360), (261, 445), (261, 535), (259, 284)]:
        icon = crop(frame, (x - 3, y - 3, x + 3, y + 3))
        b, g, r = cv2.split(icon)
        if ((b > 210) & (g > 155) & (r < 200)).mean() > 0.3:
            return (
                read(frame, (40, 640, 123, 670)) == "Exit"
                and read(frame, (150, 632, 238, 657)) == "Reroll"
            )
    return False


def shop(frame):
    names = []
    for y in (307, 397, 487):
        if not enabled(frame, 250, y + 45):
            names.append("")
            continue
        label = read(frame, (85, y, 290, y + 21), 170)
        name = canonical(label)
        if not name:
            short = read(frame, (85, y, 242, y + 18), 185, green=True)
            if short.strip().lower() == "trash":
                names.append("")
                continue
            name = canonical(short)
        if not name:
            return None
        names.append(name)
    stat = ""
    if enabled(frame, 156, 280):
        label = read(frame, (143, 246, 213, 268))
        stat = next((key for key in ("HP", "ATK", "DEF") if key in label), None)
        if not stat:
            # Exclude the green upgrade arrow and the sides of the stat tile.
            short = read(frame, (152, 248, 194, 266))
            if short not in ("HP", "Max HP", "ATK", "DEF"):
                return None
            stat = "HP" if short == "Max HP" else short
    refresh = read(frame, (167, 654, 236, 678))
    # Insufficient funds turn the price red. Require white digits or FREE.
    price = read(frame, (190, 653, 225, 676))
    can_refresh = "FREE" in refresh or price.isdecimal()
    return {
        "screen": "shop",
        "skills": names,
        "stat": stat,
        "refresh": can_refresh,
        "balance_label": read(frame, (24, 71, 69, 92)),
    }


def dice_battle(frame):
    # The left control becomes CLAIM on the first win. Ignore the rematch offer.
    button = read(frame, (46, 642, 140, 677)).upper()
    if "CLAIM" in button:
        return {"screen": "claim"}
    if "STAND" not in button:
        if read(frame, (108, 644, 205, 680)).lower() == "leave":
            return {"screen": "dice_leave"}
        # During the opponent's turn the controls disappear.
        if crop(frame, (50, 645, 133, 673))[:, :, 2].mean() < 120:
            return {"screen": "wait"}
        return None
    # Exclude the clipped "Me" label, which makes OCR read 4 as h.
    score = read(frame, (137, 540, 208, 573))
    match = re.fullmatch(r"(?:Me\s+)?(\d{1,2})\s*/\s*21", score)
    if match and int(match[1]) > 21:
        return {"screen": "wait"}
    if match:
        return {"screen": "dice", "points": int(match[1])}
    return None


def dice_state(frame):
    # Both dice buttons have solid-colored top faces with light pips.
    area = crop(frame, (127, 574, 184, 617))
    b, g, r = cv2.split(area)
    if ((r > 224) & (b > 150) & (g > 183)).mean() < 0.12:
        return None
    if ((r > 200) & (g < 110) & (b < 90)).mean() > 0.42:
        return "roll"
    if ((r > 125) & (g > 155) & (b < 50)).mean() > 0.42:
        return "wait"
    return None


def automatic_play(frame):
    # The speed control stays bright on the moving board and in combat.
    # It disappears on paths and dims behind dialogs. Never mask a red die.
    badge = cv2.resize(
        crop(frame, (15, 646, 68, 672)), (53, 26), interpolation=cv2.INTER_AREA
    )
    b, g, r = cv2.split(badge)
    chevrons = (b > 132) & (b < 190) & (g > 195) & (r > 205)
    background = (r < 78) & (r > 42) & (g < 61) & (g > 30) & (b > 54) & (b < 97)
    if chevrons.mean() <= 0.08 or background.mean() <= 0.25:
        return False
    b, g, r = cv2.split(crop(frame, (127, 574, 184, 617)))
    red = (r > 190) & (g < 120) & (b < 100)
    if red.mean() <= 0.24:
        return True
    # Combat damage can briefly resemble the die in a full-resolution frame.
    if red.mean() >= 0.42 or dice_state(frame) == "roll":
        return False
    # A red skill icon can cover the upper half of the die region.
    # During combat the strip below the icon is dark, unlike the die base.
    if crop(frame, (130, 610, 181, 634))[:, :, 2].mean() < 45:
        return True
    b, g, r = cv2.split(crop(resample(frame), (127, 574, 184, 617)))
    return ((r > 190) & (g < 120) & (b < 100)).mean() <= 0.24


def victory_crown(frame):
    # The gold centre moves upwards before the result banner unfolds.
    crown = crop(frame, (120, 40, 198, 160))[::4, ::4].astype(int)
    return (np.max(abs(crown - [125, 242, 255]), axis=2) < 12).mean() > 0.09


def continue_point(frame):
    # The optional x2 offer expires, moving the free button to the centre.
    if read(frame, (26, 592, 154, 649)) == "Continue":
        return (92, 616)
    if read(frame, (99, 583, 219, 622)) == "Continue":
        return (159, 602)
    if frame is not None and victory_crown(frame):
        reduced = resample(frame)
        if read(reduced, (26, 592, 154, 649)) == "Continue":
            return (92, 616)
        if read(reduced, (99, 583, 219, 622)) == "Continue":
            return (159, 602)
    return None


def battle_result(frame):
    rolls = read(frame, (80, 245, 239, 288))
    title = read(frame, (74, 158, 245, 199), 0).upper()
    victory = re.sub("[^A-Z]", "", title).replace("G", "C") == "VICTORY"
    if not re.fullmatch(r"\d+ Rolls?", rolls) or not continue_point(frame):
        return {"screen": "retry", "reason": "victory animation"} if victory else None
    if (
        re.sub("[^A-Z]", "", title) == "DEFEAT"
        and read(frame, (96, 228, 223, 250)) == "You Survived"
    ):
        return {"screen": "defeat"}
    # The outlined C is sometimes read as a G on a half-scale screenshot.
    if rolls == "30 Rolls" and victory:
        return {"screen": "victory"}
    return None


def reward(frame):
    label = read(frame, (39, 252, 282, 296))
    if label not in ("You Forgot", "You Received"):
        return None
    name = canonical(read(frame, (45, 293, 275, 316), 185, True))
    if not name and label == "You Received":
        name = canonical(read(frame, (89, 311, 288, 334), 185, True))
    field = "lost" if label == "You Forgot" else "gained"
    return {"screen": "dismiss", field: name}


def home_title(frame):
    if read(frame, (90, 551, 191, 583), 0).upper() != "START":
        return None
    title = read(frame, (74, 179, 247, 205))
    if "-" in title and any(c.isdigit() for c in title):
        return title
    return None


def resample(frame):
    reduced = cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)
    return cv2.resize(reduced, (1272, 2772))


SKILL_ROWS = (266, 349, 432)


def skill_names(frame, rows=SKILL_ROWS):
    return [
        canonical(read(frame, (89, y, 285, y + 20), 185, green=True))
        for y in rows
    ]


def waiting_banner(text):
    return bool(re.search(r"round\s*\d+|boss in.*rolls|wave \d+/\d+", text, re.I))


def treasure_miner(frame):
    board, picks = miner.scan(frame)
    view = {"screen": "miner", "picks": picks}
    footer = read(frame, (42, 630, 278, 660)).lower()
    if picks == 0 and footer == "leave":
        return {**view, "leave": True}
    # Do not dig during reveals, reward overlays or counter animations.
    # A revisit grants nine more picks on the same board.
    if "tap tiles" not in footer or (picks + len(board.revealed)) % 9:
        return view
    cell = miner.choose_tile(board, picks)
    if cell:
        view["cell"] = list(cell)
    return view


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
    awning = ((b > 75) & (b < 95) & (g > 75) & (g < 95) & (r > 71) & (r < 91))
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
            reduced = resample(frame)
            icons = [path_icon(reduced, x) for x in (100, 219)]
            if icons.count("shop") == 1 and (prefer_shop or "camp" in icons):
                return read_path(reduced, icons, prefer_shop)
        return None
    view = read_path(frame, icons, prefer_shop)
    if view is None:
        # Thin lettering and the balance are clearer at the journal scale.
        view = read_path(resample(frame), icons, prefer_shop)
    return view


def read_path(frame, icons, prefer_shop):
    if (
        read(frame, (57, 606, 142, 631)).replace(" ", "") != "PathA"
        or read(frame, (176, 606, 262, 631)).replace(" ", "") != "PathB"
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
    balance = (24, 71, 69, 92)
    tokens = read(frame, balance)
    if not tokens.isdecimal():
        tokens = read(frame, balance, 225)
    return dict(view, tokens=int(tokens)) if tokens.isdecimal() else None


def level_modifiers(frame):
    # The purple title and the green button stay bright over a darkened map.
    b, g, r = frame[245 * 4, 45 * 4]
    if not (b > 110 and g < 85 and r < 120):
        return False
    b, g, r = frame[537 * 4, 98 * 4]
    if not (b < 90 and g > 185 and r > 150):
        return False
    return (
        read(frame, (67, 232, 249, 262)) == "Level Modifiers"
        and read(frame, (93, 525, 224, 556)) == "Continue"
    )


def video_revive_button(frame):
    # Two-button layout: crystals on the left, orange Free button on the right.
    b, g, r = cv2.split(crop(frame, (201, 396, 263, 426)))
    if ((b < 80) & (g > 140) & (r > 210)).mean() < 0.5:
        return False
    b, g, r = cv2.split(crop(frame, (179, 399, 201, 421)))
    purple = (b > 130) & (g < 145) & (r > 90) & (r < 220)
    if purple.mean() < 0.45:
        return False
    return read(frame, (209, 394, 262, 427)) == "Free"


def revive_offer(frame):
    # The countdown changes every second. Recheck the offer, not the timer.
    b, g, r = frame[226 * 4, 45 * 4]
    if not (b > 100 and g < 95 and r < 120):
        return None
    if read(frame, (88, 221, 233, 251)) != "Revive Now!":
        return None
    # Keep paid, unavailable and unreadable variants out of the model fallback.
    unavailable = {"screen": "wait", "reason": "unconfirmed free revive"}
    if video_revive_button(frame):
        return {"screen": "revive", "video_free": True}
    b, g, r = frame[393 * 4, 119 * 4]
    if not (b < 90 and g > 185 and r > 150):
        return unavailable
    balance = read(frame, (67, 362, 250, 384), 0)
    match = re.fullmatch(r"Free Revives left today: ([1-9]\d*)/([1-9]\d*)", balance)
    if not match or int(match[1]) > int(match[2]):
        return unavailable
    if read(frame, (144, 392, 206, 433)) != "Revive":
        return unavailable
    return {"screen": "revive", "free_left": int(match[1])}


def recover_power_up(names, owned, frame):
    # A lingering glow can erase the dark outline of a learned skill.
    if names.count(None) != 1:
        return None
    index = names.index(None)
    y = SKILL_ROWS[index]
    name = canonical(read(frame, (89, y, 285, y + 20), 230, green=True))
    if not name or name not in owned:
        return None
    recovered = names.copy()
    recovered[index] = name
    return {"screen": "skills", "skills": recovered, "reroll": False}


def skill_offer(frame, header, retry_owned=None):
    names = skill_names(frame)
    if not all(names):
        names = skill_names(resample(frame))
    if all(names):
        return {
            "screen": "skills",
            "skills": names,
            "reroll": read(frame, (113, 588, 206, 614)).lower().replace(" ", "")
            == "reroll(1)",
        }
    # A missing OCR label is not evidence that the slot is empty.
    brightness = [crop(frame, (100, y, 260, y + 26)).mean() for y in (303, 386, 469)]
    visible = [135 < value < 240 for value in brightness]
    count = sum(visible)
    if "POWER" in header and retry_owned and all(visible):
        recovered = recover_power_up(names, retry_owned, frame)
        if recovered:
            return recovered
    if (
        0 < count < 3 and all(visible[:count])
        and all(value < 90 for value in brightness[count:])
        and not any(names[count:])
    ):
        if count == 1 and not any(names):
            title = read(frame, (89, 266, 285, 286), 185, green=True)
            if title.strip(" )") == "Trash" or (
                title.strip(" )|") == "Trash"
                and read(frame, (89, 266, 200, 286), 185, green=True) == "Trash"
            ):
                return {"screen": "settling", "cards": ["Trash"]}
        if all(names[:count]):
            return {"screen": "settling", "cards": names[:count]}
    return {"screen": "settling"}


HP_TRADE_EVENTS = {
    "the dark fissure": ("Peek", "Put Arm Inside"),
    "two fight, the third benefits": ("Observe", "Steal"),
}


def card_event(frame, title):
    def words(rect):
        return " ".join(read(frame, rect, 0, multiline=True).lower().split())

    left = words((40, 470, 161, 500))
    right_box = (166, 470, 284, 500)
    right = (
        read(frame, right_box, 0).strip().lower()
        if title == "generous fairy's new blessing"
        else words(right_box)
    )
    a = words((40, 601, 162, 686))
    b = words((164, 601, 292, 686))
    side = None
    if title == "a moment to rest":
        if (
            (left, right) == ("rest", "eat")
            and a == "restore 100% hp"
            and b == "improve 2 existing skills"
        ):
            side = "right"
    elif title == "the magical book":
        if (
            (left, right) == ("read", "work out instead")
            and a.startswith("learn ")
            and b == "+5% atk / def / max hp"
        ):
            skill = canonical(words((40, 620, 162, 686)))
            if skill:
                return {"screen": "event", "side": "right", "learn_side": "left",
                        "learn": skill, "reason": title}
    elif title == "the boiling springs":
        if (
            (left, right) == ("enter hot spring", "leave")
            and a == "gain +5% max hp take -8% hp damage"
            and b == "walk away"
        ):
            side = "right"
    elif title == "another deal with the devil":
        if (
            (left, right) == ("sign", "leave")
            and a == "learn 1 legendary skill forget 2 common skills"
            and b == "walk away"
        ):
            side = "right"
    elif title == "potion maker's new brew":
        if (
            (left, right) == ("green potion", "blue potion")
            and a == "upgrade a random skill"
            and b.replace(" ", "") == "learnacommonskill"
        ):
            side = "left"
    elif title == "the mysterious herb":
        if not right:
            right = read(frame, right_box, 150).lower()
        if (
            (left, right) == ("make tea", "eat it")
            and a.replace(" ", "") == "upgradearandomskill"
            and b == "replace a random skill with another skill of a higher rarity"
        ):
            side = "left"
    elif title == "a disorienting vista":
        if (
            (left, right) == ("resist", "gaze")
            and a == "-30% max hp"
            and b.replace(" ", "") == "forgetarandomskill"
        ):
            side = "right"
    elif title == "generous fairy's new blessing":
        if (
            (left, right) == ("special blessing", "regular blessing")
            and a.startswith("replace ")
            and a.replace(" ", "").endswith("witharandomskillofthesamerarity")
            and b.replace(" ", "") == "upgradeaskill"
        ):
            side = "right"
    elif title == "the fairy prince":
        if (
            left == "refuse"
            and right in {"embarass yourself", "embarrass yourself"}
            and a == "get sent to jail"
            and b.replace(" ", "") == "forgetarandomskill"
        ):
            side = "left"
    elif title == "the slime culinarian":
        if (
            (left, right) == ("indulge", "refuse")
            and a == "pay 75 shop tokens receive a random reward"
            and b == "walk away"
        ):
            side = "right"
    elif title == "another abandoned cart":
        if (left, right) == ("grab some coins", "grab many coins") and (
            a == "gain +50 shop tokens" and b == "gain +150 shop tokens lose -25% atk"
        ):
            side = "left"
    elif title == "haunting spirits":
        if (
            (left, right) == ("embrace darkness", "ignore")
            and b == "walk away"
            and a.startswith("lose -40% max hp ")
        ):
            side = "right"
    elif title == "a deal you can refuse":
        if (
            left == "accept"
            and a.startswith("lose all shop tokens ")
            and b == "walk away"
        ):
            side = "right"
    elif (
        title == "a deal you cannot refuse"
        and (left, right) == ("refuse", "accept")
        and a == "lose all your shop tokens"
        and re.fullmatch(
            r"all buff tiles become debuff tiles \(\d+ tiles affected\)", b
        )
    ):
        # Both outcomes are penalties. Keep buffs, as in the recorded run.
        side = "left"
    if side:
        return {"screen": "event", "side": side, "reason": title}


CARD_EVENTS = {
    "a moment to rest",
    "the magical book",
    "the boiling springs",
    "another deal with the devil",
    "potion maker's new brew",
    "the mysterious herb",
    "a disorienting vista",
    "generous fairy's new blessing",
    "the fairy prince",
    "the slime culinarian",
    "another abandoned cart",
    "haunting spirits",
    "a deal you can refuse",
    "a deal you cannot refuse",
}


def choice_event(frame, title):
    if title in CARD_EVENTS:
        return card_event(frame, title) or card_event(resample(frame), title)
    if "minigame taxi" in title and "No Thanks" in read(frame, (40, 470, 161, 500), 0):
        return {"screen": "event", "side": "left", "reason": "Free heal"}
    if title not in HP_TRADE_EVENTS and title not in (
        "kidnapped!",
        "goblin encampment",
        "the magical shop taxi",
    ):
        return None
    labels = read(frame, (40, 470, 161, 500), 0), read(frame, (166, 470, 284, 500), 0)
    if title == "kidnapped!":
        if labels != ("Escape", "Pay Them"):
            return None
        loss = read(frame, (50, 601, 153, 666), 0, multiline=True)
        cost = read(frame, (163, 601, 287, 679), 0, multiline=True)
        balance = read(frame, (25, 70, 72, 93))
        if (
            loss.split() == ["-25%", "Max", "HP"]
            and cost.split() == ["Lose", "100", "Shop", "Tokens"]
            and balance.isdecimal()
            and int(balance) >= 100
        ):
            return {"screen": "event", "side": "right", "reason": "Pay Them"}
        return None
    if title in HP_TRADE_EVENTS:
        if labels != HP_TRADE_EVENTS[title]:
            return None
        free = read(frame, (55, 599, 144, 663), 0, multiline=True)
        cost = read(frame, (166, 632, 295, 668), 0, multiline=True)
        if re.fullmatch(r"Learn\s*a\s+Common\s+Skill", free) and re.fullmatch(
            r"Lose -\d+% Max\s+HP", cost
        ):
            return {"screen": "event", "side": "left", "reason": labels[0]}
        return None
    if (
        title == "goblin encampment"
        and labels == ("Sneak In", "Raid Camp")
        and "Lose -15%" in read(frame, (11, 633, 158, 650), 0)
        and read(frame, (167, 639, 299, 657), 0) == "Legendary Skill"
    ):
        return {"screen": "event", "side": "right", "reason": "Raid Camp"}
    if (
        title == "the magical shop taxi"
        and labels == ("No Thanks", "Travel to Shop")
        and read(frame, (34, 603, 157, 624), 0) == "Heal +15%"
        and read(frame, (164, 601, 281, 618), 0) == "Pay 50 Shop"
    ):
        return {"screen": "event", "side": "left", "reason": "Free heal"}
    return None


def cursed_vendor(frame):
    # The burgundy header is above both contracts. Read only the penalties.
    b, g, r = frame[80 * 4, 38 * 4]
    if not (45 < b < 85 and g < 50 and 120 < r < 170):
        return None
    if read(frame, (50, 65, 272, 95)) != "Cursed Vendor":
        return None
    if any(
        read(frame, box) != "Sign"
        for box in ((30, 641, 130, 670), (183, 641, 282, 670))
    ):
        return None
    curses = [
        " ".join(read(frame, (x, 541, x + 136, 621), 0, multiline=True).split())
        for x in (12, 169)
    ]
    return {"screen": "vendor", "curses": curses}


def moving_on_board(frame):
    # Pale die above the board and a roll counter also occur at forks.
    if not all(
        np.max(abs(frame[4 * y, 4 * x].astype(int) - [255, 239, 240])) < 12
        for x, y in ((140, 150), (152, 184), (173, 160))
    ):
        return False
    return (
        dice_state(frame) != "roll"
        and re.fullmatch(r"\d{1,2}/30", read(frame, (0, 380, 46, 398)))
        and read(frame, (57, 606, 142, 631)) != "Path A"
        and read(frame, (176, 606, 262, 631)) != "Path B"
    )


def claim_visible(frame):
    # Cheap wake-up hint only. The gold ribbon must have a white footer.
    for x in (51, 270):
        b, g, r = frame[270 * 4, x * 4]
        if b > 45 or g < 135 or r < 190:
            return False
    footer = crop(frame, (59, 626, 262, 662))[::4, ::4]
    return (footer.min(axis=2) > 180).mean() > 0.04


def claim_reward(frame):
    if read(frame, (59, 626, 262, 662)).casefold() == "tap anywhere to claim":
        offer = reward(frame)
        if offer and "gained" in offer:
            return {**offer, "reason": "tap anywhere to claim"}


def lucky_treasure(frame):
    if "LUCKY TREASURE" not in read(frame, (32, 204, 290, 245)):
        return None
    button = (91, 580, 228, 619)
    # The green button disappears completely while the reels are spinning.
    b, g, r = cv2.split(crop(frame, button))
    if ((r > 110) & (g < 80) & (b < 100)).mean() > 0.9:
        return {"screen": "wait", "reason": "lucky treasure animation"}
    if read(frame, button) == "SPIN!":
        return {"screen": "spin"}


def treasure_cards(frame):
    # Check the gold header before OCR, as most frames are unrelated battles.
    b, g, r = frame[106 * 4, 70 * 4]
    if b > 45 or g < 135 or r < 190:
        return None
    if read(frame, (75, 90, 244, 125)) != "Dig for Treasure":
        return None
    waiting = {"screen": "wait", "reason": "treasure animation"}
    counts = []
    for x0, y in ((51, 199), (62, 239), (71, 277)):
        lights = [
            crop(frame, (x-11, y-11, x+11, y+11)).mean() > 84
            for x in range(x0, x0+81, 40)
        ]
        if all(lights) or lights != sorted(lights, reverse=True):
            return waiting
        counts.append(sum(lights))
    opened = 0
    target = None
    for y in (363, 439, 515):
        for x in (45, 121, 197, 273):
            patch = crop(frame, (x-30, y-30, x+30, y+30))
            red = patch[:, :, 2].mean()
            if red > 115:
                opened += 1
            elif red < 28 and patch[:, :, 0].mean() > 90:
                target = target or (x, y)
            else:
                return waiting
    if not target or opened != sum(counts):
        return waiting
    return {"screen": "minigame", "x": target[0], "y": target[1], "game": "treasure"}


def chest_prompt(frame):
    if "you found a chest" not in read(frame, (52, 91, 266, 126)).lower():
        return None
    if read(frame, (60, 575, 255, 608)).lower().rstrip("!") == "tap anywhere to open":
        return {"screen": "dismiss", "reason": "open chest"}
    return {"screen": "dismiss"}


def power_next(frame):
    return (
        read(frame, (110, 580, 207, 623), 185) == "NEXT"
        and read(frame, (97, 288, 222, 327), 185) == "POWER UP!"
    )


def quick_dialog(frame, retry_owned):
    # Color probes only select an OCR path. Require the same text confirmations.
    def near(x, y, bgr):
        return np.max(np.abs(frame[y * 4, x * 4].astype(int) - bgr)) < 18

    if all(near(x, 213, [0, 168, 217]) for x in (51, 266)):
        header = read(frame, (70, 197, 245, 232)).upper()
        if header in ("LEVEL UP!", "POWER UP!"):
            return skill_offer(frame, header, retry_owned)
    if (near(40, 378, [79, 47, 59]) and near(271, 377, [79, 47, 59])
            and near(193, 521, [140, 68, 87])
            and "moment" in read(frame, (4, 360, 315, 395)).lower()
            and "train" in read(frame, (175, 470, 252, 502), 0).lower()):
        return {"screen": "camp"}
    return None


def local(frame, *, prefer_shop=False, retry_owned=None):
    revive = revive_offer(frame)
    if revive:
        return revive
    if claim_visible(frame) and (claim := claim_reward(frame)):
        return claim
    if automatic_play(frame):
        return {"screen": "wait"}
    crown = victory_crown(frame)
    if crown and frame[1400::16, ::16].mean() < 25:
        return {"screen": "wait", "reason": "victory animation"}
    # A silver price icon and both footer labels identify the shop without
    # running OCR for unrelated map banners and minigames on every purchase.
    if silver_shop_layout(frame):
        return shop(frame) or shop(resample(frame))
    dialog = quick_dialog(frame, retry_owned)
    if dialog:
        return dialog
    cards = treasure_cards(frame)
    if cards:
        return cards
    vendor = cursed_vendor(frame)
    if vendor:
        return vendor
    if level_modifiers(frame):
        return {"screen": "modifiers"}
    # Loading can leave the previous result and its buttons visible but dim.
    loading = (92, 330, 226, 366)
    if (
        frame[::16, ::16].mean() < 30
        and (crop(frame, loading).min(axis=2) > 180).mean() > 0.02
        and read(frame, loading).rstrip(".").casefold() == "loading"
    ):
        return {"screen": "wait", "reason": "loading"}
    if (
        enabled(frame, 99, 568)
        or crop(frame, (95, 556, 188, 590))[:, :, 2].mean() > 180
    ):
        title = home_title(frame)
        if title:
            return {"screen": "home", "chapter": title}
    if frame[-500::20, ::20].mean() < 12 and frame[0:500:20, ::20].mean() < 12:
        # Lucky Treasure dims the whole board behind the claim dialog.
        return claim_reward(frame) or {"screen": "wait"}
    dice = dice_state(frame)
    if dice and "30" in read(frame, (0, 378, 46, 403)):
        return {"screen": dice}
    path = shop_path(frame, prefer_shop=prefer_shop)
    if path:
        return path
    if moving_on_board(frame):
        return {"screen": "retry", "reason": "moving"}
    banner = read(frame, (76, 73, 242, 93))
    if waiting_banner(banner):
        return {"screen": "wait"}
    # The intro fades over the fully lit board, sometimes for several frames.
    if "Survive 30 Rolls" in read(frame, (76, 145, 242, 174), 0):
        return {"screen": "wait", "reason": "intro"}
    if (
        miner.looks_like_board(frame)
        and "miner" in read(frame, (70, 67, 246, 97)).lower()
    ):
        return treasure_miner(frame)
    if waiting_banner(read(frame, (80, 489, 235, 515))):
        return {"screen": "wait"}
    chest = chest_prompt(frame)
    if chest:
        return chest
    if "Dice Battle" in read(frame, (70, 43, 245, 80)):
        return dice_battle(frame)
    if read(frame, (80, 88, 235, 146), 0) == "SHOP":
        return shop(frame) or shop(resample(frame))

    if (
        "Anvil" in read(frame, (40, 56, 279, 90))
        and read(frame, (49, 611, 149, 652)) == "Take"
    ):
        return {"screen": "anvil"}
    result = reward(frame)
    if result:
        return result
    outcome = battle_result(frame)
    if crown and (not outcome or outcome["screen"] == "retry"):
        outcome = battle_result(resample(frame)) or outcome
    if outcome:
        return outcome
    if power_next(frame):
        return {"screen": "power_next"}
    treasure = lucky_treasure(frame)
    if treasure:
        return treasure
    header = read(frame, (70, 197, 245, 232)).upper()
    if "LEVEL" in header or "POWER" in header:
        return skill_offer(frame, header, retry_owned)
    if read(frame, (50, 145, 264, 180)).upper() == "POWER UP!":
        names = skill_names(frame, (241, 324, 407, 490))
        if all(names):
            return {"screen": "settling", "cards": names}
        return {"screen": "settling"}
    title = read(frame, (4, 360, 315, 395)).lower()
    # Event card background. Retry small header text at the same scale as replay.
    if (
        title not in CARD_EVENTS
        and title != "kidnapped!"
        and all(
            np.max(abs(frame[620 * 4, x * 4].astype(int) - [200, 233, 249])) < 15
            for x in (55, 175, 262)
        )
    ):
        retry = read(resample(frame), (4, 360, 315, 395)).lower()
        if retry in CARD_EVENTS or retry == "kidnapped!":
            title = retry
    event = choice_event(frame, title)
    if event:
        return event
    if title == "kidnapped!":
        # The receipt keeps the same header after Pay Them.
        if (
            read(frame, (77, 650, 245, 684), 0).lower() == "tap to continue"
            and read(frame, (49, 470, 270, 500), 0) == "You lost 100 Shop Tokens"
        ):
            return {"screen": "dismiss", "reason": "Kidnapped! payment confirmed"}
        # Never delegate an unverified payment to the generic event policy.
        return {"screen": "unknown", "reason": "Kidnapped! payment not confirmed"}
    if title == "a deal you cannot refuse":
        if (
            read(frame, (77, 650, 245, 684), 0).lower() == "tap to continue"
            and read(frame, (20, 528, 300, 557), 0) == "(You lost ALL your Shop Tokens)"
        ):
            return {"screen": "dismiss", "reason": "Token loss confirmed"}
        return {"screen": "unknown", "reason": "Unconfirmed token loss"}
    if "moment" in title:
        if "train" in read(frame, (175, 470, 252, 502), 0).lower():
            return {"screen": "camp"}
    if (
        "tap anywhere" in read(frame, (60, 575, 255, 608)).lower()
        or "tap to continue" in read(frame, (77, 650, 245, 684), 0).lower()
    ):
        return {"screen": "dismiss"}
    if read(frame, (19, 95, 301, 135)).endswith("Captured by Bandits!"):
        # The dice roll automatically. Allow a bounded retry before model fallback.
        return {"screen": "retry", "reason": "bandit dice"}
    # Damage numbers can cover the round counter while a red skill overlaps
    # the die region. Only retry the speed badge after all prompts were checked.
    if dice is None and automatic_play(resample(frame)):
        return {"screen": "wait", "reason": "auto combat"}
    return None
