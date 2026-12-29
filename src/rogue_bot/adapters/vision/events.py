"""Event options, token receipts and Cursed Vendor contracts."""

import re

import numpy as np

from rogue_bot.adapters.vision import combat, ocr, pixels, shops
from rogue_bot.application.skills import canonical
from rogue_bot.domain.events import CARD_EVENTS, card_choice
from rogue_bot.domain.layout import STANDARD

HP_TRADE_EVENTS = {
    "the dark fissure": ("Peek", "Put Arm Inside"),
    "two fight, the third benefits": ("Observe", "Steal"),
}


def card_event(frame, title):
    def words(rect):
        return " ".join(ocr.read(frame, rect, 0, multiline=True).lower().split())

    left = words((40, 470, 161, 500))
    right_box = (166, 470, 284, 500)
    right = (
        ocr.read(frame, right_box, 0).strip().lower()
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
        right = ocr.read(frame, right_box, 150).lower()
    if title == "generous fairy's new blessing" and not right:
        right = " ".join(ocr.read(frame, right_box, 120, multiline=True).lower().split())
    return card_choice(title, left, right, a, b, learned)


def choice_event(frame, title):
    if title in CARD_EVENTS:
        return card_event(frame, title) or card_event(pixels.resample(frame), title)
    if "minigame taxi" in title and "No Thanks" in ocr.read(frame, (40, 470, 161, 500), 0):
        return {"screen": "event", "side": "left", "reason": "Free heal"}
    if title not in HP_TRADE_EVENTS and title not in (
        "kidnapped!",
        "goblin encampment",
        "the magical shop taxi",
    ):
        return None
    labels = ocr.read(frame, (40, 470, 161, 500), 0), ocr.read(frame, (166, 470, 284, 500), 0)
    if title == "kidnapped!":
        if labels != ("Escape", "Pay Them"):
            return None
        loss = ocr.read(frame, (50, 601, 153, 666), 0, multiline=True)
        cost = ocr.read(frame, (163, 601, 287, 679), 0, multiline=True)
        balance = ocr.read(frame, shops.token_layout(frame).header(25, 70, 72, 93))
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
        free = ocr.read(frame, (55, 599, 144, 663), 0, multiline=True)
        cost = ocr.read(frame, (166, 632, 295, 668), 0, multiline=True)
        if re.fullmatch(r"Learn\s*a\s+Common\s+Skill", free) and re.fullmatch(
            r"Lose -\d+% Max\s+HP", cost
        ):
            return {"screen": "event", "side": "left", "reason": labels[0]}
        return None
    if (
        title == "goblin encampment"
        and labels == ("Sneak In", "Raid Camp")
        and "Lose -15%" in ocr.read(frame, (11, 633, 158, 650), 0)
        and ocr.read(frame, (167, 639, 299, 657), 0) == "Legendary Skill"
    ):
        return {"screen": "event", "side": "right", "reason": "Raid Camp"}
    if (
        title == "the magical shop taxi"
        and labels == ("No Thanks", "Travel to Shop")
        and ocr.read(frame, (34, 603, 157, 624), 0) == "Heal +15%"
        and ocr.read(frame, (164, 601, 281, 618), 0) == "Pay 50 Shop"
    ):
        return {"screen": "event", "side": "left", "reason": "Free heal"}
    return None


def cursed_vendor(frame, layout=STANDARD):
    # The burgundy header is above both contracts. Read only the penalties.
    b, g, r = frame[(80 - layout.center) * 4, 38 * 4]
    if not (45 < b < 85 and g < 50 and 120 < r < 170):
        return None
    if ocr.read(frame, layout.dialog(50, 65, 272, 95)) != "Cursed Vendor":
        return None
    if any(
        ocr.read(frame, layout.dialog(*box)) != "Sign"
        for box in ((30, 641, 130, 670), (183, 641, 282, 670))
    ):
        return None
    curses = [
        " ".join(
            ocr.read(frame, layout.dialog(x, 541, x + 136, 621), 0, multiline=True).split()
        )
        for x in (12, 169)
    ]
    return {
        "screen": "vendor",
        "curses": curses,
        **({"shifted": True} if layout.center else {}),
    }


def event_screen(frame, dice):
    title = ocr.read(frame, (4, 360, 315, 395)).lower()
    # Event card background. Retry small header text at the same scale as replay.
    if (
        title not in CARD_EVENTS
        and title != "kidnapped!"
        and all(
            np.max(abs(frame[620 * 4, x * 4].astype(int) - [200, 233, 249])) < 15
            for x in (55, 175, 262)
        )
    ):
        retry = ocr.read(pixels.resample(frame), (4, 360, 315, 395)).lower()
        if retry in CARD_EVENTS or retry == "kidnapped!":
            title = retry
    event = choice_event(frame, title)
    if event:
        return event
    if title == "kidnapped!":
        # The receipt keeps the same header after Pay Them.
        if (
            ocr.read(frame, (77, 650, 245, 684), 0).lower() == "tap to continue"
            and ocr.read(frame, (49, 470, 270, 500), 0) == "You lost 100 Shop Tokens"
        ):
            return {"screen": "dismiss", "reason": "Kidnapped! payment confirmed"}
        # Never delegate an unverified payment to the generic event policy.
        return {"screen": "unknown", "reason": "Kidnapped! payment not confirmed"}
    if title == "a deal you cannot refuse":
        if (
            ocr.read(frame, (77, 650, 245, 684), 0).lower() == "tap to continue"
            and ocr.read(frame, (20, 528, 300, 557), 0) == "(You lost ALL your Shop Tokens)"
        ):
            return {"screen": "dismiss", "reason": "Token loss confirmed"}
        return {"screen": "unknown", "reason": "Unconfirmed token loss"}
    if "moment" in title:
        if "train" in ocr.read(frame, (175, 470, 252, 502), 0).lower():
            return {"screen": "camp"}
    if (
        "tap anywhere" in ocr.read(frame, (60, 575, 255, 608)).lower()
        or "tap to continue" in ocr.read(frame, (77, 650, 245, 684), 0).lower()
    ):
        return {"screen": "dismiss"}
    # The animation can obscure the "u" in Captured. Only wait for automatic rolls.
    if re.search(r"Capt.red by Bandits!$", ocr.read(frame, (19, 95, 301, 135))):
        return {"screen": "retry", "reason": "bandit dice"}
    # Damage numbers can cover the round counter while a red skill overlaps
    # the die region. Only retry the speed badge after all prompts were checked.
    if dice is None and combat.automatic_play(pixels.resample(frame)):
        return {"screen": "wait", "reason": "auto combat"}
    return None
