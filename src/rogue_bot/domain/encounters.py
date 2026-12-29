"""Transient observations scoped to a single campaign attempt."""

from dataclasses import dataclass, field

from rogue_bot.domain.layout import STANDARD, Layout, layout_of
from rogue_bot.domain.miner import Board, Cell, treasure_complete
from rogue_bot.domain.observations import MinerObservation, SkillObservation
from rogue_bot.domain.strategy import vendor_side

RETRY_SECONDS = {
    "moving": 4.0,
    # Automatic bandit rolls can keep the dialog visible for seven seconds.
    "bandit dice": 8.0,
    "dealing": 1.5,
}


def settled_offer(view, previous):
    cards = view.get("cards")
    if cards and cards == previous:
        if view.get("centered_cards"):
            return dict(screen="skills", skills=cards, settled=True, centered_cards=True)
        return layout_of(view).mark({"screen": "skills", "skills": cards, "settled": True})
    return None


@dataclass
class SkillSelectionContext:
    partial_cards: list[str] | None = None
    layout: Layout = STANDARD
    offer: tuple[SkillObservation, float] | None = None

    def settle(self, view):
        previous = self.partial_cards if self.layout == layout_of(view) else None
        self.layout = layout_of(view)
        self.partial_cards = view.get("cards")
        return settled_offer(view, previous)

    def accepting_input(self, view, now):
        seen = SkillObservation.from_view(view)
        if not self.offer or self.offer[0] != seen:
            self.offer = seen, now
        return now - self.offer[1] >= 0.4


@dataclass
class TreasureMinerContext:
    picks: int
    last_cell: Cell | None = None

    def needs_scan(self, picks: int, age: float) -> bool:
        return self.last_cell is not None and age < 3 and picks < self.picks

    def reveal_pending(self, age: float, board: Board | None) -> bool:
        if board is not None and self.last_cell is not None:
            return treasure_complete(board, self.last_cell) or age < 0.85
        return age < 0.85


@dataclass
class EncounterContext:
    retry_reason: str | None = None
    retry_since: float | None = None
    selection: SkillSelectionContext = field(default_factory=SkillSelectionContext)
    miner: TreasureMinerContext | None = None

    def confirmed(self, view, action):
        if view.get("screen") == "miner":
            if action == "leave":
                self.miner = None
            elif action == "dig":
                board = MinerObservation.from_view(view)
                self.miner = TreasureMinerContext(board.picks, board.cell)
        if view.get("screen") == "skills":
            self.selection = SkillSelectionContext()

    def recheck(self, view, clock):
        screen = view.get("screen") if view else None
        if screen not in {"miner", "dismiss", "wait", "retry"}:
            self.miner = None
        if screen != "settling":
            self.selection.partial_cards = None
        if screen not in {"skills", "settling"}:
            self.selection.offer = None
        if not view:
            reason = "unknown"
        elif screen == "settling":
            if offer := self.selection.settle(view):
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
        grace = RETRY_SECONDS.get(reason, 0.75)
        if not self.selection.partial_cards and now - self.retry_since >= grace:
            return None
        return {"screen": "wait", "reason": reason}
