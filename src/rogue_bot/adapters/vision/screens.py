"""Fixed 318 x 693 logical coordinates for the portrait Rogue Legend UI."""

import re

import cv2
import numpy as np

from rogue_bot.adapters.vision import miner
from rogue_bot.adapters.vision.ocr import crop, read, white_text
from rogue_bot.application.miner import choose_tile
from rogue_bot.application.skills import canonical
from rogue_bot.domain.events import CARD_EVENTS, card_choice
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


def silver_shop_layout(frame, offset=0):
    # Both SHOP and BLACK MARKET have the same silver tokens and bottom controls.
    for x, y in [(171, 283), (261, 360), (261, 445), (261, 535), (259, 284)]:
        y -= offset
        if silver_icon(frame, (x - 3, y - 3, x + 3, y + 3)) or (
            offset and silver_icon(frame, (x - 3, y - 7, x + 3, y - 1))
        ):
            return (
                read(frame, (40, 640, 123, 670)) == "Exit"
                and read(frame, (150, 632, 238, 657)) == "Reroll"
            )
    return False


def shop(frame, layout=STANDARD, profile=RecognitionProfile()):
    offset = layout.shop
    names = []
    for y in layout.shop_rows:
        # A wider price label moves the coin across the original yellow probe.
        if not (
            enabled(frame, 250, y + 45, profile)
            or (offset and enabled(frame, 250, y + 41, profile))
        ):
            names.append("")
            continue
        label = read(frame, (85, y, 290, y + 21), profile.shop_label_threshold)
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
    if enabled(frame, 156, 280 - offset, profile):
        label = read(frame, (143, 246 - offset, 213, 268 - offset))
        stat = next((key for key in ("HP", "ATK", "DEF") if key in label), None)
        if not stat:
            # Exclude the green upgrade arrow and the sides of the stat tile.
            short = read(frame, (152, 248 - offset, 194, 266 - offset))
            if short not in ("HP", "Max HP", "ATK", "DEF"):
                return None
            stat = "HP" if short == "Max HP" else short
    refresh = read(frame, (167, 654, 236, 678))
    # Insufficient funds turn the price red. Require white digits or FREE.
    can_refresh = "FREE" in refresh or read(frame, (190, 653, 225, 676)).isdecimal()
    return {
        "screen": "shop",
        "skills": names,
        "stat": stat,
        "refresh": can_refresh,
        "balance_label": read(frame, layout.token_box),
        **({"shifted": True} if offset else {}),
    }


def dice_dialog(frame, layout=STANDARD):
    if "Dice Battle" not in read(frame, layout.dialog(70, 43, 245, 80)):
        return None
    view = dice_battle(frame, layout)
    if view and layout.center and view["screen"] != "wait":
        view["shifted"] = True
    return view


def dice_battle(frame, layout=STANDARD):
    # The left control becomes CLAIM on the first win. Ignore the rematch offer.
    button = read(frame, layout.dialog(46, 642, 140, 677)).upper()
    if "CLAIM" in button:
        return {"screen": "claim"}
    if "STAND" not in button:
        if read(frame, layout.dialog(108, 644, 205, 680)).lower() == "leave":
            return {"screen": "dice_leave"}
        # During the opponent's turn the controls disappear.
        if crop(frame, layout.dialog(50, 645, 133, 673))[:, :, 2].mean() < 120:
            return {"screen": "wait"}
        return None
    # Exclude the clipped "Me" label, which makes OCR read 4 as h.
    score = read(frame, layout.dialog(137, 540, 208, 573))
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


def speed_visible(frame):
    # The speed control stays bright on the moving board and in combat.
    # It disappears on paths and dims behind dialogs. Never mask a red die.
    badge = cv2.resize(crop(frame, (15, 646, 68, 672)), (53, 26), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(badge)
    chevrons = (b > 132) & (b < 190) & (g > 195) & (r > 205)
    background = (r < 78) & (r > 42) & (g < 61) & (g > 30) & (b > 54) & (b < 97)
    return chevrons.mean() > 0.08 and background.mean() > 0.25


def game_speed(frame):
    if speed_visible(frame):
        label = read(frame, (42, 648, 66, 667), 150).casefold()
        if re.fullmatch(r"[x×][1-4]", label):
            return int(label[1])
    return None


def speed_control(frame):
    value = game_speed(frame)
    if value and value < 4:
        return {"screen": "speed", "multiplier": value}
    return None


def automatic_play(frame, *, probe=False):
    if not speed_visible(frame):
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
    if probe:
        return False  # Resolve an ambiguous die on the next verified frame.
    b, g, r = cv2.split(crop(resample(frame), (127, 574, 184, 617)))
    return ((r > 190) & (g < 120) & (b < 100)).mean() <= 0.24


def combat_watch(frame):
    """Only wake the full detector. Video probes never authorize input."""
    if not automatic_play(frame, probe=True):
        return None

    def speed_mask(image):
        return white_text(crop(image, (42, 648, 66, 667)), 150)

    initial = speed_mask(frame)

    def interrupted(image):
        return (
            revive_visible(image)
            or claim_visible(image)
            or not np.array_equal(speed_mask(image), initial)
            or not automatic_play(image, probe=True)
        )

    return interrupted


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


def victory_crown(frame):
    # The gold centre moves upwards before the result banner unfolds.
    crown = crop(frame, (120, 40, 198, 160))[::4, ::4].astype(int)
    return (np.max(abs(crown - [125, 242, 255]), axis=2) < 12).mean() > 0.09


def continue_point(frame, layout=STANDARD):
    # The optional x2 offer expires, moving the free button to the centre.
    dy = layout.center

    def locate(image):
        if read(image, layout.dialog(26, 592, 154, 649)) == "Continue":
            return (92, 616 - dy)
        if read(image, layout.dialog(99, 583, 219, 622)) == "Continue":
            return (159, 602 - dy)
        return None

    point = locate(frame)
    if not point and frame is not None and victory_crown(frame):
        return locate(resample(frame))
    return point


def battle_result(frame, layout=STANDARD):
    dy = layout.center
    rolls = read(frame, layout.dialog(80, 245, 239, 288))

    def title(offset):
        text = read(frame, (74, 158 - offset, 245, 199 - offset), 0).upper()
        return re.sub("[^A-Z]", "", text)

    banner = title(dy)
    # The outlined C is sometimes read as a G on a half-scale screenshot.
    victory = banner.replace("G", "C") == "VICTORY"
    if dy and not victory and rolls == "30 Rolls" and victory_crown(frame):
        victory = title(dy - 4).replace("G", "C") == "VICTORY"
    if not re.fullmatch(r"\d+ Rolls?", rolls) or not continue_point(frame, layout):
        return {"screen": "retry", "reason": "victory animation"} if victory else None
    if banner == "DEFEAT" and read(frame, layout.dialog(96, 228, 223, 250)) == "You Survived":
        return {"screen": "defeat", "shifted": True} if dy else {"screen": "defeat"}
    if rolls == "30 Rolls" and victory:
        return {"screen": "victory", "shifted": True} if dy else {"screen": "victory"}
    return None


def reward(frame, layout=STANDARD):
    label = read(frame, layout.dialog(39, 252, 282, 296))
    if label not in ("You Forgot", "You Received"):
        return None
    name = canonical(read(frame, layout.dialog(45, 293, 275, 316), 185, True))
    if not name and label == "You Received":
        name = canonical(read(frame, layout.dialog(89, 311, 288, 334), 185, True))
    field = "lost" if label == "You Forgot" else "gained"
    return {"screen": "dismiss", field: name}


def home_chapter(frame):
    if read(frame, (90, 551, 191, 583), 0).upper() != "START":
        return None
    title = read(frame, (74, 179, 247, 205))
    if ("-" in title and any(c.isdigit() for c in title)) or re.fullmatch(
        r"\d{1,3}\. [A-Za-z' ]+ [IVXLCDM]+", title
    ):
        return {"chapter": title}
    # In the seasonal layout the usual title row shows the roll record.
    title = read(frame, (74, 143, 247, 170))
    if re.fullmatch(r"\d{1,3}(?:-\d{1,3})?\. [A-Za-z' ]+ [IVXLCDM]+", title):
        return {"chapter": title, "shifted": True}
    return None


def resample(frame):
    reduced = cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)
    return cv2.resize(reduced, (1272, 2772))


SKILL_ROWS = STANDARD.skill_rows()


def skill_names(frame, rows=SKILL_ROWS):
    return [canonical(read(frame, (89, y, 285, y + 20), 185, green=True)) for y in rows]


def waiting_banner(text):
    return bool(re.search(r"round\s*\d+|boss in.*rolls|wave \d+/\d+", text, re.I))


def combat_position(frame):
    if not automatic_play(frame):
        return None
    banner = read(frame, (76, 73, 242, 93))
    match = re.fullmatch(r"Round\s+([1-9]|[12]\d|30)/30(?:\s+Wave\s+([1-3])/3)?", banner, re.I)
    if match:
        return int(match[1]), int(match[2]) if match[2] else None
    return None


def miner_dialog(frame, layout):
    if (
        miner.looks_like_board(frame, layout)
        and "miner" in read(frame, layout.dialog(70, 67, 246, 97)).lower()
    ):
        return treasure_miner(frame, layout)
    return None


def treasure_miner(frame, layout=STANDARD):
    board, picks = miner.scan(frame, layout)
    view = layout.mark({"screen": "miner", "picks": picks})
    footer = read(frame, layout.dialog(42, 630, 278, 660)).lower()
    if picks == 0 and footer == "leave":
        return {**view, "leave": True}
    # Do not dig during reveals, reward overlays or counter animations.
    # A revisit grants nine more picks on the same board.
    if "tap tiles" not in footer or (picks + len(board.revealed)) % 9:
        return view
    cell = choose_tile(board, picks)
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
    balance = token_layout(frame).token_box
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


def revive_visible(frame):
    b, g, r = frame[226 * 4, 45 * 4]
    return b > 100 and g < 95 and r < 120


def revive_offer(frame):
    # The countdown changes every second. Recheck the offer, not the timer.
    if not revive_visible(frame):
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


def recover_power_up(names, owned, frame, rows=SKILL_ROWS):
    # A lingering glow can erase the dark outline of a learned skill.
    if names.count(None) != 1:
        return None
    index = names.index(None)
    y = rows[index]
    name = canonical(read(frame, (89, y, 285, y + 20), 230, green=True))
    if not name or name not in owned:
        return None
    recovered = names.copy()
    recovered[index] = name
    return {"screen": "skills", "skills": recovered, "reroll": False}


def visible_slots(frame, rows):
    """Count consecutive bright cards only when all unused slots are dark."""
    brightness = [crop(frame, (100, y + 37, 260, y + 63)).mean() for y in rows]
    visible = [135 < value < 240 for value in brightness]
    count = sum(visible)
    if all(visible[:count]) and all(value < 90 for value in brightness[count:]):
        return count
    return 0


def trash_label(frame, y):
    # The right border sometimes looks like punctuation. Confirm with a tighter crop.
    title = read(frame, (89, y, 285, y + 20), 185, green=True)
    if title.strip(" )") == "Trash":
        return True
    return (
        title.strip(" )|;") == "Trash"
        and read(frame, (89, y, 200, y + 20), 185, green=True) == "Trash"
    )


def skill_offer(frame, header, retry_owned=None, *, layout=STANDARD, raised=False):
    rows = layout.skill_rows(raised=raised)
    names = skill_names(frame, rows)
    if not raised and not all(names):
        names = skill_names(resample(frame), rows)
    waiting = {"screen": "settling"}
    if all(names):
        if raised:
            return layout.mark(dict(waiting, cards=names))
        reroll = read(frame, layout.reroll_box)
        return layout.mark(
            {
                "screen": "skills",
                "skills": names,
                "reroll": reroll.lower().replace(" ", "") == "reroll(1)",
            }
        )

    # Missing text alone never proves a slot empty. The four-slot upgrade
    # dialog only has a confirmed partial layout with three cards.
    count = visible_slots(frame, rows)
    if not count or (raised and count != 3) or any(names[count:]):
        return waiting
    if count == len(rows):
        if "POWER" in header and retry_owned:
            recovered = recover_power_up(names, retry_owned, frame, rows)
            if recovered:
                return layout.mark(recovered)
        return waiting
    if count == 1 and not names[0] and trash_label(frame, rows[0]):
        names = ["Trash"]
    if all(names[:count]):
        return layout.mark(dict(waiting, cards=names[:count]))
    return waiting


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
    learned = None
    if (
        title == "the magical book"
        and (left, right) == ("read", "work out instead")
        and a.startswith("learn ")
        and b == "+5% atk / def / max hp"
    ):
        learned = canonical(words((40, 620, 162, 686)))
    if title == "the mysterious herb" and not right:
        right = read(frame, right_box, 150).lower()
    if title == "generous fairy's new blessing" and not right:
        right = " ".join(read(frame, right_box, 120, multiline=True).lower().split())
    return card_choice(title, left, right, a, b, learned)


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
        balance = read(frame, token_layout(frame).header(25, 70, 72, 93))
        if (
            loss.split() == ["-25%", "Max", "HP"]
            and cost.split() == ["Lose", "100", "Shop", "Tokens"]
            and balance.isdecimal()
            and int(balance) >= 100
        ):
            return {
                "screen": "event",
                "side": "right",
                "reason": "Pay Them",
                "tokens": int(balance),
            }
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


def cursed_vendor(frame, layout=STANDARD):
    # The burgundy header is above both contracts. Read only the penalties.
    b, g, r = frame[(80 - layout.center) * 4, 38 * 4]
    if not (45 < b < 85 and g < 50 and 120 < r < 170):
        return None
    if read(frame, layout.dialog(50, 65, 272, 95)) != "Cursed Vendor":
        return None
    if any(
        read(frame, layout.dialog(*box)) != "Sign"
        for box in ((30, 641, 130, 670), (183, 641, 282, 670))
    ):
        return None
    curses = [
        " ".join(read(frame, layout.dialog(x, 541, x + 136, 621), 0, multiline=True).split())
        for x in (12, 169)
    ]
    return {
        "screen": "vendor",
        "curses": curses,
        **({"shifted": True} if layout.center else {}),
    }


def moving_on_board(frame):
    # Pale die above the board and a roll counter also occur at forks.
    # Sample the rim so a two-digit roll cannot cover the right probe.
    if not all(
        np.max(abs(frame[4 * y, 4 * x].astype(int) - [255, 239, 240])) < 12
        for x, y in ((140, 150), (152, 184), (173, 150))
    ):
        return False
    return (
        dice_state(frame) != "roll"
        and (
            re.fullmatch(r"\d{1,2}/30", read(frame, (0, 380, 46, 398)))
            or re.fullmatch(r"\d{1,2}/30", read(frame, (0, 378, 46, 403), 230))
            or re.fullmatch(r"\d{1,2}/30", read(resample(frame), (0, 378, 46, 403), 230))
        )
        and read(frame, (57, 606, 142, 631)) != "Path A"
        and read(frame, (176, 606, 262, 631)) != "Path B"
    )


def gold_ribbon(frame, y):
    for x in (51, 270):
        b, g, r = frame[y * 4, x * 4]
        if b > 45 or g < 135 or r < 190:
            return False
    return True


def claim_visible(frame):
    # Cheap wake-up hint only. The gold ribbon must have a white footer.
    if not (gold_ribbon(frame, 270) or gold_ribbon(frame, 252)):
        return False
    footer = crop(frame, (59, 626, 262, 662))[::4, ::4]
    return (footer.min(axis=2) > 180).mean() > 0.04


def claim_reward(frame):
    if read(frame, (59, 626, 262, 662)).casefold() == "tap anywhere to claim":
        offer = reward(frame)
        if not offer and gold_ribbon(frame, 252):
            offer = reward(frame, HIGHER)
        if offer and "gained" in offer:
            return {**offer, "reason": "tap anywhere to claim"}


def wise_monk(frame):
    if read(frame, (98, 59, 221, 86)) != "Wise Monk":
        return None
    if (
        near(frame, 43, 634, [215, 241, 255])
        and near(frame, 25, 635, [69, 38, 50])
        and read(frame, (26, 504, 290, 530)) == "Spend 25% HP to meditate again"
    ):
        return {"screen": "dismiss", "game": "wise_monk"}
    if (
        read(frame, (53, 502, 265, 530)) == "Meditate to learn a skill"
        and read(frame, (113, 615, 205, 653)) == "SPIN"
    ):
        return {"screen": "spin", "game": "wise_monk"}


def lucky_treasure(frame, layout=STANDARD):
    dy = layout.center
    if "LUCKY TREASURE" not in read(frame, layout.dialog(32, 204, 290, 245)):
        return None
    button = layout.dialog(91, 580, 228, 619)
    # The green button disappears completely while the reels are spinning.
    b, g, r = cv2.split(crop(frame, button))
    if ((r > 110) & (g < 80) & (b < 100)).mean() > 0.9:
        return {"screen": "wait", "reason": "lucky treasure animation"}
    if read(frame, button) == "SPIN!":
        return {"screen": "spin", "shifted": True} if dy else {"screen": "spin"}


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
            crop(frame, (x - 11, y - 11, x + 11, y + 11)).mean() > 84
            for x in range(x0, x0 + 81, 40)
        ]
        if all(lights) or lights != sorted(lights, reverse=True):
            return waiting
        counts.append(sum(lights))
    opened = 0
    target = None
    for y in (363, 439, 515):
        for x in (45, 121, 197, 273):
            patch = crop(frame, (x - 30, y - 30, x + 30, y + 30))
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


def chest_prompt(frame, *, shifted=False):
    if shifted:
        if (
            read(frame, HIGHER.dialog(52, 91, 266, 126)).casefold() == "you found a chest!"
            and read(frame, HIGHER.dialog(60, 575, 255, 608), 0).casefold()
            == "tap anywhere to open!"
        ):
            return {"screen": "dismiss", "reason": "open chest", "shifted": True}
        return None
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


def near(frame, x, y, bgr):
    return np.max(np.abs(frame[y * 4, x * 4].astype(int) - bgr)) < 18


def skill_dialog(frame, retry_owned, layout, *, quick=False):
    if (
        all(near(frame, x, 255, [0, 168, 217]) for x in (51, 266))
        and read(frame, (92, 242, 225, 270)).upper() in ("POWER UP!", "LEVEL UP!")
        and read(frame, (83, 278, 233, 299)) == "Select a Skill to learn!"
    ):
        names = skill_names(frame, (309, 392))
        count = visible_slots(frame, (309, 392, 475))
        if count == 1 and not names[1] and trash_label(frame, 309):
            return dict(screen="settling", cards=["Trash"], centered_cards=True)
        if all(names) and count == 2:
            reroll = read(frame, STANDARD.reroll_box).lower().replace(" ", "") == "reroll(1)"
            return dict(screen="skills", skills=names, reroll=reroll, centered_cards=True)
        return {"screen": "settling"}
    if offer := two_step_power(frame):
        return offer
    # Both the fast color probe and the OCR fallback must inspect the same rows.
    partial = None
    for candidate in layout.candidates():
        dy = candidate.skills
        if quick and not all(near(frame, x, 213 - dy, [0, 168, 217]) for x in (51, 266)):
            continue
        header = read(frame, (70, 197 - dy, 245, 232 - dy)).upper()
        if header in ("LEVEL UP!", "POWER UP!"):
            return skill_offer(frame, header, retry_owned, layout=candidate)
        if not quick and not dy and ("LEVEL" in header or "POWER" in header):
            partial = header
    if partial:
        return skill_offer(frame, partial, retry_owned)
    return None


def two_step_power(frame):
    # Higher single offers share the banner and both captions. Only the step
    # indicators distinguish them before reading the different card rows.
    if (
        all(near(frame, x, 199, [0, 168, 217]) for x in (51, 266))
        and read(frame, (92, 188, 225, 214)).upper() == "POWER UP!"
        and read(frame, (83, 224, 233, 245)) == "Select a Skill to learn!"
    ):
        active = [near(frame, x, 258, [74, 112, 215]) for x in (140, 165)]
        if not any(active) and not any(
            near(frame, x, 258, [170, 134, 135]) for x in (140, 165)
        ):
            return None
        if active.count(True) != 1:
            return {"screen": "settling"}
        rows = (282, 365, 448)
        names = skill_names(frame, rows)
        if not all(names):
            names = skill_names(resample(frame), rows)
        if not all(names):
            return {"screen": "settling"}
        return dict(
            screen="skills", skills=names, reroll=False, power_step=active.index(True) + 1
        )
    return None


def quick_dialog(frame, retry_owned, layout=STANDARD):
    if offer := skill_dialog(frame, retry_owned, layout, quick=True):
        return offer
    if (
        near(frame, 40, 378, [79, 47, 59])
        and near(frame, 271, 377, [79, 47, 59])
        and near(frame, 193, 521, [140, 68, 87])
        and "moment" in read(frame, (4, 360, 315, 395)).lower()
        and "train" in read(frame, (175, 470, 252, 502), 0).lower()
    ):
        return {"screen": "camp"}
    return None


def loading_visible(frame):
    # A partially uncovered menu can be bright around the dark loading label.
    box = (95, 332, 223, 364)
    region = crop(frame, box)[::4, ::4]
    return (
        (region.max(axis=2) < 40).mean() > 0.4
        and (region.min(axis=2) > 180).mean() > 0.02
        and read(frame, box).rstrip(".").casefold() == "loading"
    )


def local(
    frame, *, prefer_shop=False, retry_owned=None, layout=None, profile=RecognitionProfile()
):
    layout = layout or profile.layout
    revive = revive_offer(frame)
    if revive:
        return revive
    if claim_visible(frame) and (claim := claim_reward(frame)):
        return claim
    if speed := speed_control(frame):
        return speed
    if automatic_play(frame):
        return {"screen": "wait"}
    crown = victory_crown(frame)
    if crown and frame[1400::16, ::16].mean() < 25:
        return {"screen": "wait", "reason": "victory animation"}
    # A silver price icon and both footer labels identify the shop without
    # running OCR for unrelated map banners and minigames on every purchase.
    for candidate in layout.candidates():
        offset = candidate.shop
        if silver_shop_layout(frame, offset):
            return shop(frame, candidate, profile) or shop(resample(frame), candidate, profile)
    dialog = quick_dialog(frame, retry_owned, layout)
    if dialog:
        return dialog
    cards = treasure_cards(frame)
    if cards:
        return cards
    for candidate in layout.candidates():
        if vendor := cursed_vendor(frame, candidate):
            return vendor
    if level_modifiers(frame):
        return {"screen": "modifiers"}
    # Loading can leave the previous result and its buttons visible but dim.
    if loading_visible(frame):
        return {"screen": "wait", "reason": "loading"}
    if enabled(frame, 99, 568) or crop(frame, (95, 556, 188, 590))[:, :, 2].mean() > 180:
        chapter = home_chapter(frame)
        if chapter:
            return {"screen": "home", **chapter}
    if frame[-500::20, ::20].mean() < 12 and frame[0:500:20, ::20].mean() < 12:
        # Lucky Treasure dims the whole board behind the claim dialog.
        return claim_reward(frame) or {"screen": "wait"}
    return board_screen(frame, prefer_shop, retry_owned, crown, layout, profile)


def higher_anvil(frame):
    return (
        read(frame, HIGHER.dialog(40, 56, 279, 90)) == "Blacksmith's Anvil"
        and read(frame, HIGHER.dialog(49, 611, 149, 652)) == "Take"
    )


def board_screen(
    frame, prefer_shop, retry_owned, crown, layout=STANDARD, profile=RecognitionProfile()
):
    dice = dice_state(frame)
    if dice and (
        "30" in read(frame, (0, 378, 46, 403))
        or re.fullmatch(r"\d{1,2}/30", read(frame, HIGHER.dialog(0, 378, 46, 403)))
    ):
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
    for candidate in layout.candidates():
        if board := miner_dialog(frame, candidate):
            return board
    if waiting_banner(read(frame, (80, 489, 235, 515))):
        return {"screen": "wait"}
    for candidate in layout.candidates():
        if chest := chest_prompt(frame, shifted=candidate == HIGHER):
            return chest
    for candidate in layout.candidates():
        if battle := dice_dialog(frame, candidate):
            return battle
    if read(frame, (80, 88, 235, 146), 0) == "SHOP":
        return shop(frame, profile=profile) or shop(resample(frame), profile=profile)

    if "Anvil" in read(frame, (40, 56, 279, 90)) and read(frame, (49, 611, 149, 652)) == "Take":
        return {"screen": "anvil"}
    if higher_anvil(frame):
        return {"screen": "anvil", "shifted": True}
    result = reward(frame)
    if result:
        return result
    for candidate in layout.candidates():
        outcome = battle_result(frame, candidate)
        if crown and (not outcome or outcome["screen"] == "retry"):
            outcome = battle_result(resample(frame), candidate) or outcome
        if outcome:
            return outcome
    if monk := wise_monk(frame):
        return monk
    if power_next(frame):
        return {"screen": "power_next"}
    for candidate in layout.candidates():
        if treasure := lucky_treasure(frame, candidate):
            return treasure
    if offer := skill_dialog(frame, retry_owned, layout):
        return offer
    if read(frame, (50, 145, 264, 180)).upper() == "POWER UP!":
        return skill_offer(frame, "POWER UP!", raised=True)
    return event_screen(frame, dice)


def event_screen(frame, dice):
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
    # The animation can obscure the "u" in Captured. Only wait for automatic rolls.
    if re.search(r"Capt.red by Bandits!$", read(frame, (19, 95, 301, 135))):
        return {"screen": "retry", "reason": "bandit dice"}
    # Damage numbers can cover the round counter while a red skill overlaps
    # the die region. Only retry the speed badge after all prompts were checked.
    if dice is None and automatic_play(resample(frame)):
        return {"screen": "wait", "reason": "auto combat"}
    return None
