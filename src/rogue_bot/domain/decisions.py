from typing import NamedTuple

from rogue_bot.domain import fishing, miner
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.modes import ENTRY_SCREENS, entry_action
from rogue_bot.domain.series import FINISH
from rogue_bot.domain.strategy import shop_or_camp, vendor_side

TAPS = {
    "revive": (159, 413),
    "revive_video": (226, 413),
    "modifiers": (159, 542),
    "leave": (159, 641),
    "dice_leave": (159, 660),
    "spin": (158, 599),
    "anvil": (100, 630),
    "camp": (215, 555),
    "dismiss": (157, 406),
    "power_next": (159, 601),
    "roll": (157, 589),
    "speed": (41, 659),
    "claim": (91, 655),
    "stand": (91, 655),
    "throw": (224, 655),
    "reroll": (158, 601),
    "refresh": (195, 656),
    "exit": (79, 654),
    "stat": (178, 283),
}


def settled_offer(view, previous):
    cards = view.get("cards")
    if cards and cards == previous:
        return {
            "screen": "skills",
            "skills": cards,
            "settled": True,
            **({"shifted": True} if view.get("shifted") else {}),
        }
    return None


def decide(view, owned, skills, *, prefer_shop=False):
    screen = view["screen"]
    if screen == "speed":
        value = view.get("multiplier")
        return "speed" if type(value) is int and 1 <= value < 4 else None
    if screen == "revive":
        if view.get("video_free") is True:
            return "revive_video"
        left = view.get("free_left")
        return "revive" if type(left) is int and left > 0 else None
    if screen == "vendor":
        return vendor_side(*view["curses"])
    if screen == "miner":
        if view.get("leave") and view.get("picks") == 0:
            return "leave"
        if view.get("picks", 0) > 0 and tuple(view.get("cell", ())) in miner.GRID:
            return "dig"
        return None
    if screen in {
        "home",
        "modifiers",
        "camp",
        "dismiss",
        "power_next",
        "roll",
        "claim",
        "anvil",
        "spin",
        "dice_leave",
    }:
        return screen
    if screen == "dice" and 0 <= view["points"] <= 21:
        return "stand" if view["points"] >= 16 else "throw"
    if screen == "path" and view.get("shop_side") in ("left", "right"):
        if prefer_shop or view.get("alternative") in ("empty", "house"):
            return view["shop_side"]
        if isinstance(view.get("tokens"), int):
            return shop_or_camp(view["shop_side"], view["tokens"])
    if screen == "event" and view.get("learn_side") in ("left", "right"):
        skill = skills.canonical(view.get("learn", ""))
        if skill and skills.score(skill, owned) >= 70:
            return view["learn_side"]
    if screen in ("path", "event"):
        return view["side"] if view.get("side") in ("left", "right") else None
    if screen not in ("skills", "shop"):
        return None
    offers = view["skills"]
    if screen == "skills" and view.get("settled") and offers == ["Trash"]:
        return "forced_trash"
    if screen == "shop":
        offers = ["" if name == "Trash" else name for name in offers]
    names = [skills.canonical(name) if name else None for name in offers]
    special_offer = screen == "skills" and view.get("settled") and len(names) in (1, 2, 4)
    if (len(names) != 3 and not special_offer) or any(
        raw and not name for raw, name in zip(offers, names, strict=True)
    ):
        return None
    if screen == "shop":
        return skills.shop_action(
            list(filter(None, names)),
            owned,
            view.get("stat"),
            view.get("refresh") is True,
        )
    if not all(names):
        return None
    best = skills.choose(names, owned)
    if skills.score(best, owned) < 70 and view.get("reroll") is True:
        return "reroll"
    # A fully recognized level-up offer requires a choice even if every score is negative.
    return best


def target(view, action, skills):
    if action == "forced_trash":
        return 156, 305 - layout_of(view).skills
    if action == "dig":
        return miner.center(view["cell"])
    layout = layout_of(view)
    if action in TAPS:
        x, y = TAPS[action]
        if action in {"anvil", "throw", "stand", "claim", "dice_leave", "spin"}:
            y -= layout.center
        elif action == "reroll":
            y -= layout.skills
        elif action == "stat":
            y -= layout.shop
        return x, y
    if action in ("left", "right"):
        if view["screen"] == "vendor":
            return (80 if action == "left" else 237, 657 - layout.center)
        return (103 if action == "left" else 215, 553)
    index = [skills.canonical(name) for name in view["skills"]].index(action)
    if view["screen"] == "shop":
        return 270, 355 - layout.shop + 89 * index
    raised = len(view["skills"]) == 4 or (len(view["skills"]) == 3 and view.get("settled"))
    return 156, (280 if raised else 305) - layout.skills + 83 * index


def popup_point(view):
    x, y = view.get("x"), view.get("y")
    if not isinstance(x, int) or not isinstance(y, int) or not (8 < x < 310 and 40 < y < 677):
        return None
    button = view.get("button")
    if button == "X" and (x > 195 and y < 425):
        return x, y
    if button in ("Close", "No Thanks", "Later", "OK", "Continue", "Skip") and y > 260:
        return x, y
    return None


class Decision(NamedTuple):
    action: str | None
    point: tuple[int, int] | None


def plan(view, series, owned, skills, continue_button=None) -> Decision:
    return Decision(*select_action(view, series, owned, skills, continue_button))


def select_action(view, series, owned, skills, continue_button):
    if series.mode == "fishing":
        return fishing.plan(view, series)
    screen = view["screen"]
    if screen == "dismiss" and view.get("reason") == "tap anywhere to claim":
        return "dismiss", (159, 540)  # Empty space below the reward.
    if screen == "modifiers" and series.mode != "elite":
        return None, None
    if screen in ENTRY_SCREENS:
        return entry_action(view, series)
    if screen in FINISH:
        # Prefer the locally verified free button over the adjacent x2 offer.
        point = continue_button
        if point:
            return screen, point
        if view.get("button") == "Continue" and popup_point(view):
            return screen, popup_point(view)
        return None, None
    if series.phase != "playing":
        if screen == "popup" and popup_point(view):
            return "close", popup_point(view)
        if screen == "dismiss":
            return "dismiss", (159, 402)
        return None, None
    if screen == "minigame":
        x, y = view.get("x"), view.get("y")
        if isinstance(x, int) and isinstance(y, int) and 12 < x < 306 and 120 < y < 678:
            return "minigame", (x, y)
        return None, None
    action = decide(view, owned, skills, prefer_shop=series.prefer_shop)
    return action, target(view, action, skills) if action else None
