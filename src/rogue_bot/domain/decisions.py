from typing import NamedTuple

from rogue_bot.domain import fishing, miner
from rogue_bot.domain.encounters import settled_offer as settled_offer
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.modes import ENTRY_SCREENS
from rogue_bot.domain.navigation import Navigator, OverlayHandler
from rogue_bot.domain.observations import MinerObservation, ShopObservation, SkillObservation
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
        board = MinerObservation.from_view(view)
        if board.leave and board.picks == 0:
            return "leave"
        if board.picks and board.picks > 0 and board.cell in miner.GRID:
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
    offer = (
        ShopObservation.from_view(view)
        if screen == "shop"
        else SkillObservation.from_view(view)
    )
    offers = offer.skills
    if isinstance(offer, SkillObservation) and offer.settled and offers == ("Trash",):
        return "forced_trash"
    if isinstance(offer, ShopObservation):
        offers = tuple("" if name == "Trash" else name for name in offers)
    names = [skills.canonical(name) if name else None for name in offers]
    special_offer = isinstance(offer, SkillObservation) and (
        (offer.settled and len(names) in (1, 2, 4))
        or (offer.centered_cards and len(names) == 2)
    )
    if (len(names) != 3 and not special_offer) or any(
        raw and not name for raw, name in zip(offers, names, strict=True)
    ):
        return None
    if isinstance(offer, ShopObservation):
        return skills.shop_action(
            list(filter(None, names)),
            owned,
            offer.stat,
            offer.refresh,
        )
    if not all(names):
        return None
    best = skills.choose(names, owned)
    if skills.score(best, owned) < 70 and offer.reroll:
        return "reroll"
    # A fully recognized level-up offer requires a choice even if every score is negative.
    return best


def target(view, action, skills):
    if action == "dismiss" and view.get("game") == "wise_monk":
        return 44, 634
    if action == "spin" and view.get("game") == "wise_monk":
        return 159, 634
    if action == "forced_trash":
        if view.get("centered_cards") or view.get("centered_pair"):
            return 156, 348
        return layout_of(view).skill_point(0)
    if action == "dig":
        return miner.center(view["cell"], layout_of(view))
    layout = layout_of(view)
    if action in TAPS:
        x, y = TAPS[action]
        if action in {"anvil", "throw", "stand", "claim", "dice_leave", "spin", "leave"}:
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
        return layout.shop_point(index)
    if view.get("centered_cards") or view.get("centered_pair"):
        return 156, 348 + 83 * index
    if "power_step" in view:
        return 156, 321 + 83 * index
    raised = len(view["skills"]) == 4 or (len(view["skills"]) == 3 and view.get("settled"))
    return layout.skill_point(index, raised=raised)


class Decision(NamedTuple):
    action: str | None
    point: tuple[int, int] | None


def plan(view, series, owned, skills, continue_button=None) -> Decision:
    return Decision(*select_action(view, series, owned, skills, continue_button))


def select_action(view, series, owned, skills, continue_button):
    if series.mode == "daily":
        if view["screen"] == "notice" and series.phase in {"initial", "returning"}:
            return OverlayHandler.close_notice(view)
        return series.plan(view)
    if series.mode == "fishing":
        return fishing.plan(view, series)
    screen = view["screen"]
    if screen == "dismiss" and view.get("reason") == "tap anywhere to claim":
        return "dismiss", (159, 540)  # Empty space below the reward.
    if screen == "modifiers" and series.mode != "elite":
        return None, None
    if screen in ENTRY_SCREENS:
        return Navigator(series).next_step(view)
    if screen in FINISH:
        # Prefer the locally verified free button over the adjacent x2 offer.
        point = continue_button
        if point:
            return screen, point
        if view.get("button") == "Continue" and OverlayHandler.popup_point(view):
            return screen, OverlayHandler.popup_point(view)
        return None, None
    if series.phase != "playing":
        if screen == "popup" and OverlayHandler.popup_point(view):
            return "close", OverlayHandler.popup_point(view)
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
