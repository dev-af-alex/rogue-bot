"""Pure rules for continuing after a previous verified action."""

from enum import Enum, auto
from typing import NamedTuple

from rogue_bot.domain.modes import SCROLL
from rogue_bot.domain.observations import CampaignObservation, ShopObservation

MAX_CHAPTER_SCROLLS = 40


class PreviousStep(NamedTuple):
    action: str
    snapshot: object
    view: dict


class Transition(Enum):
    READY = auto()
    WAIT = auto()
    UNCHANGED = auto()


class Repeat(Enum):
    PROCEED = auto()
    WAIT = auto()
    STOP = auto()
    EXIT_SHOP = auto()
    CHAPTER_UNAVAILABLE = auto()


def same_screen(before, after):
    if before.get("screen") in {"home", "challenge"}:
        # A flickering optional counter does not prove that the tap took effect.
        return CampaignObservation.from_view(before) == CampaignObservation.from_view(after)
    if before.get("screen") == after.get("screen") == "shop":
        old = ShopObservation.from_view(before)
        new = ShopObservation.from_view(after)
        if old.balance_label is None or new.balance_label is None:
            return old.same_offer(new)
    return before == after


def repeat_policy(
    action, transition, previous: PreviousStep | None, view, series, ready_attempts
) -> Repeat:
    if transition is Transition.WAIT:
        return Repeat.WAIT
    if action in SCROLL:
        if (
            series.scrolls >= MAX_CHAPTER_SCROLLS
            or previous
            and same_screen(previous.view, view)
        ):
            return Repeat.CHAPTER_UNAVAILABLE
        return Repeat.PROCEED
    if action == "ready" and ready_attempts:
        # READY overlaps START. Only retry an unchanged button and listing once.
        if (
            ready_attempts == 1
            and series.selected
            and transition is Transition.UNCHANGED
            and previous is not None
            and previous.view == view
        ):
            return Repeat.PROCEED
        return Repeat.STOP
    if transition is Transition.UNCHANGED:
        if action in {"stat", "refresh"}:
            return Repeat.EXIT_SHOP
        if action not in {"dismiss", "minigame", "done", "patrol_reset"}:
            return Repeat.STOP
    return Repeat.PROCEED
