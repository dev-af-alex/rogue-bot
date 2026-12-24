"""State shared across observations and transitions in one game session."""

from dataclasses import dataclass

from rogue_bot.application.skills import update_skills
from rogue_bot.domain.decisions import settled_offer
from rogue_bot.domain.layout import STANDARD, Layout, layout_of
from rogue_bot.domain.strategy import vendor_side


def apply_action(series, view, action):
    """Apply the same confirmed transition in live play, restore and offline tools."""
    series.apply(action, view.get("map_name"))
    if view.get("screen") == "path" or "tokens" in view:
        series.attempt.tokens = view.get("tokens")
    elif view.get("screen") == "shop":
        balance = view.get("balance_label", "")
        series.attempt.tokens = (
            int(balance) if isinstance(balance, str) and balance.isdecimal() else None
        )
    update_skills(series.attempt.skills, view, action)


@dataclass
class GameContext:
    """Hints from confirmed screens, never authorization for the next input."""

    layout: Layout = STANDARD
    last_energy: int | None = None

    def observe(self, view):
        screen = view.get("screen")
        adventure = screen == "home" and view.get("mode") == "adventure"
        if adventure or screen == "challenge":
            self.last_energy = view.get("energy")
        if adventure or view.get("shifted"):
            self.layout = layout_of(view)


@dataclass
class EventContext:
    """Short-lived observations. Never replay these as confirmed actions."""

    retry_reason: str | None = None
    retry_since: float | None = None
    uncertain_since: float | None = None
    partial_cards: list[str] | None = None
    partial_layout: Layout = STANDARD
    skill_offer: tuple[dict, float] | None = None
    home_seen: float | None = None

    def recheck(self, view, clock):
        previous = self.partial_cards
        self.partial_cards = None
        if not view:
            reason = "unknown"
        elif view["screen"] == "settling":
            if self.partial_layout != layout_of(view):
                previous = None
            self.partial_layout = layout_of(view)
            self.partial_cards = view.get("cards")
            offer = settled_offer(view, previous)
            if offer:
                self.retry_reason = None
                return offer
            reason = "dealing"
        elif view["screen"] == "retry":
            reason = view["reason"]
        elif view["screen"] == "vendor" and not vendor_side(*view["curses"]):
            reason = "unclear curses"
        else:
            self.retry_reason = None
            return view
        now = clock()
        if self.retry_reason != reason:
            self.retry_reason = reason
            self.retry_since = now
        grace = {"moving": 4.0, "bandit dice": 2.5, "dealing": 1.5}.get(reason, 0.75)
        if not self.partial_cards and now - self.retry_since >= grace:
            return None
        return {"screen": "wait", "reason": reason}
