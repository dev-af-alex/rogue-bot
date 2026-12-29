"""One pass over due tasks. Only confirmed actions advance a task."""

from dataclasses import dataclass, field
from typing import Protocol

from rogue_bot.domain.home import NavigationBar
from rogue_bot.domain.modes import DEFAULT_LEVEL

PATROL_INTERVAL = 2 * 3600
PATROL_CAP = 8 * 3600
QUICK_COST = 10
NO_ACTION = (None, None)


class DailyTask(Protocol):
    close_action: str

    def start(self, home): ...
    def plan(self, view): ...
    def apply(self, action, view): ...


@dataclass
class Patrol:
    close_action = "close_patrol"
    claiming: bool = False
    collected: bool = False
    quick_open: bool = False
    quick_done: bool = False
    pending: str | None = None
    remaining: int = 0

    def start(self, home):
        return ("open_patrol", NavigationBar().patrol) if home.get("bag") else NO_ACTION

    def plan(self, view):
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
        ads, energy = view.get("ads"), view.get("energy_uses")
        if not all(type(n) is int and n >= 0 for n in (ads, energy)):
            return NO_ACTION
        # A tap or a reward animation alone cannot authorize another purchase.
        if self.pending and view[self.pending] != self.remaining - 1:
            return NO_ACTION
        if ads:
            return ("quick_ad", (98, 400)) if view.get("free") else NO_ACTION
        if energy:
            balance = view.get("energy")
            if view.get("cost") != QUICK_COST or type(balance) is not int:
                return NO_ACTION
            if balance >= QUICK_COST:
                return "quick_energy", (219, 400)
        return "close_quick", (159, 489)

    def apply(self, action, view):
        if action == "claim_patrol":
            self.claiming = True
        elif action in {"collect_patrol", "patrol_reset"}:
            self.claiming = False
            self.collected = True
        elif action == "open_quick":
            self.quick_open = True
        elif action in {"quick_ad", "quick_energy"}:
            self.pending = "ads" if action == "quick_ad" else "energy_uses"
            self.remaining = view[self.pending]
        elif action == "close_quick":
            self.pending = None
            self.quick_open = False
            self.quick_done = True


@dataclass
class DailyActivity:
    phase: str = "initial"
    finished: set[str] = field(default_factory=set)
    tasks: dict[str, DailyTask] = field(default_factory=lambda: {"patrol": Patrol()})

    mode = "daily"
    level = DEFAULT_LEVEL
    limit = 1
    owned_skills = frozenset()

    @property
    def completed(self):
        return len(self.finished)

    @property
    def attempts_used(self):
        return self.completed

    def reset_observation(self):
        # Keep pending receipts across pause and reconnect.
        pass

    def plan(self, view):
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

    def apply(self, action, view):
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
