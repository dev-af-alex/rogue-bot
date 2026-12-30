"""One pass over due tasks. Only confirmed actions advance a task."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

from rogue_bot.domain.daily_modes import DailyModes
from rogue_bot.domain.daily_rewards import NO_ACTION, Energy, Quests, Step, Store, VipCards
from rogue_bot.domain.home import NavigationBar
from rogue_bot.domain.modes import DEFAULT_LEVEL

PATROL_INTERVAL = 2 * 3600
PATROL_CAP = 8 * 3600
QUICK_COST = 10
type CounterName = Literal["ads", "energy_uses"]


class DailyTask(Protocol):
    close_action: str

    def start(self, home: dict) -> Step: ...
    def plan(self, view: dict) -> Step: ...
    def apply(self, action: str, view: dict) -> None: ...


@dataclass(frozen=True)
class PendingUse:
    counter: CounterName
    before: int

    def confirmed_by(self, offer):
        return getattr(offer, self.counter) == self.before - 1


@dataclass(frozen=True)
class QuickPatrolOffer:
    ads: int
    energy_uses: int
    free: bool
    cost: int | None
    energy: int | None

    @classmethod
    def from_view(cls, view):
        ads, uses = view.get("ads"), view.get("energy_uses")
        if not all(type(n) is int and n >= 0 for n in (ads, uses)):
            return None
        return cls(ads, uses, view.get("free") is True, view.get("cost"), view.get("energy"))


@dataclass
class Patrol:
    close_action = "close_patrol"
    claiming: bool = False
    collected: bool = False
    quick_open: bool = False
    quick_done: bool = False
    pending: PendingUse | None = None

    def start(self, home: dict) -> Step:
        return ("open_patrol", NavigationBar().patrol) if home.get("bag") else NO_ACTION

    def plan(self, view: dict) -> Step:
        screen = view["screen"]
        if screen == "patrol_reward":
            if self.claiming:
                return "collect_patrol", (159, 540)
            if self.pending:
                return "collect_quick", (159, 540)
        if screen == "quick_patrol" and self.quick_open:
            return self.quick(view)
        if screen != "patrol" or self.quick_open:
            return NO_ACTION
        seconds = view.get("seconds")
        if type(seconds) is not int or not 0 <= seconds <= PATROL_CAP:
            return NO_ACTION
        if self.claiming:
            # Accept a verified timer reset even without a separate reward dialog.
            return ("patrol_reset", None) if seconds < 60 else NO_ACTION
        if seconds > PATROL_INTERVAL and not self.collected:
            return "claim_patrol", (219, 481)
        if view.get("dot") and not self.quick_done:
            return "open_quick", (98, 481)
        return self.close_action, (159, 547)

    def quick(self, view):
        offer = QuickPatrolOffer.from_view(view)
        if not offer or (self.pending and not self.pending.confirmed_by(offer)):
            return NO_ACTION
        if offer.ads:
            return ("quick_ad", (98, 400)) if offer.free else NO_ACTION
        if offer.energy_uses:
            if offer.cost != QUICK_COST or type(offer.energy) is not int:
                return NO_ACTION
            if offer.energy >= QUICK_COST:
                return "quick_energy", (219, 400)
        return "close_quick", (159, 489)

    def apply(self, action: str, view: dict) -> None:
        if action == "claim_patrol":
            self.claiming = True
        elif action in {"collect_patrol", "patrol_reset"}:
            self.claiming = False
            self.collected = True
        elif action == "open_quick":
            self.quick_open = True
        elif action in {"quick_ad", "quick_energy"}:
            counter: CounterName = "ads" if action == "quick_ad" else "energy_uses"
            self.pending = PendingUse(counter, view[counter])
        elif action == "close_quick":
            self.pending = None
            self.quick_open = False
            self.quick_done = True


@dataclass
class DailyActivity:
    phase: str = "initial"
    last_action: str | None = None
    finished: set[str] = field(default_factory=set)
    tasks: dict[str, DailyTask] = field(
        default_factory=lambda: {
            "patrol": Patrol(),
            "store": Store(),
            "energy": Energy(),
            "vip": VipCards(),
            "modes": DailyModes(),
            "quests": Quests(),
        }
    )

    mode = "daily"
    level = DEFAULT_LEVEL
    limit = 1

    @property
    def completed(self):
        return len(self.finished)

    @property
    def attempts_used(self):
        return self.completed

    @property
    def awaiting_ad(self):
        return self.last_action in {
            "quick_ad",
            "silver_ad",
            "obsidian_ad",
            "gems_ad",
            "coins_ad",
            "energy_ad",
            "ticket_ad",
        }

    def reset_observation(self):
        # Keep pending receipts across pause and reconnect.
        pass

    def plan(self, view: dict) -> Step:
        if view["screen"] == "ad_complete" and self.awaiting_ad:
            x, y = view.get("x"), view.get("y")
            if (
                type(x) is int
                and type(y) is int
                and (10 <= x <= 44 or 274 <= x <= 308)
                and 8 <= y <= 90
            ):
                return "close_ad", (x, y)
            return NO_ACTION
        if self.phase in self.tasks:
            return self.tasks[self.phase].plan(view)
        if self.phase in {"initial", "returning"} and view["screen"] == "home":
            # Log the scheduler choice so replay never consults a clock.
            if "task" not in view:
                return NO_ACTION
            name = view["task"]
            if name is None:
                return "done", None
            if name in self.tasks and name not in self.finished:
                return self.tasks[name].start(view)
        return NO_ACTION

    def apply(self, action: str, view: dict) -> None:
        if action in {"close_notice", "close_ad"}:
            return
        self.last_action = action
        if action == "done":
            self.phase = "done"
        elif self.phase in self.tasks:
            task = self.tasks[self.phase]
            task.apply(action, view)
            if action == task.close_action:
                self.finished.add(self.phase)
                self.phase = "returning"
        elif view.get("screen") == "home" and view.get("task") in self.tasks:
            self.phase = view["task"]
            self.tasks[self.phase].apply(action, view)
