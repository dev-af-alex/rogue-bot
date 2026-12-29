"""In-process task selection at confirmed home boundaries. No timers or device I/O."""

from dataclasses import dataclass, replace

from rogue_bot.domain.daily import PATROL_CAP, PATROL_INTERVAL
from rogue_bot.domain.series import CampaignActivity


@dataclass(frozen=True)
class Task:
    name: str
    due_at: float = 0
    priority: int = 0
    currency: str | None = None
    cost: int = 0
    interval: float | None = None

    def __post_init__(self):
        if self.cost < 0 or bool(self.currency) != bool(self.cost):
            raise ValueError("A paid task needs a currency and a positive cost")
        if self.interval is not None and self.interval <= 0:
            raise ValueError("Task interval must be positive")

    @classmethod
    def patrol(cls, last_claim):
        return PatrolTask("patrol", last_claim + PATROL_INTERVAL, interval=PATROL_INTERVAL)


class PatrolTask(Task):
    def accumulated(self, now):
        last_claim = self.due_at - PATROL_INTERVAL
        return min(PATROL_CAP, max(0, now - last_claim))


class Scheduler:
    """One explicitly supplied plan. A reservation is not input permission."""

    def __init__(self, game, tasks, *, budgets=None):
        self.game = game
        self.tasks = sorted(tasks, key=lambda task: task.priority, reverse=True)
        if len({task.name for task in self.tasks}) != len(self.tasks):
            raise ValueError("Each scheduled task needs a distinct name")
        self.budgets = dict(budgets or {})
        self.pending = None

    def reserve(self, now, *, input_pending, cancelled=False):
        game = self.game
        if cancelled or input_pending or self.pending is not None:
            return None
        if game.navigation.screen != "home" or game.navigation.dialog is not None:
            return None
        activity = game.activity
        if activity is not None and activity.phase != "done":
            if (
                not isinstance(activity, CampaignActivity)
                or activity.phase not in {"initial", "returning"}
                or activity.selected
            ):
                return None
        self.pending = self.next_due(now)
        return self.pending

    def next_due(self, now, *, finished=()):
        for task in self.tasks:
            if task.name in finished:
                continue
            if task.due_at > now:
                continue
            if task.cost > self.budgets.get((task.name, task.currency), 0):
                continue
            return task
        return None

    def cancel_before_input(self, task):
        if task is None or self.pending is not task:
            raise ValueError("No matching reservation")
        self.pending = None

    def confirm(self, task, now):
        if task is None or self.pending is not task:
            raise ValueError("No matching reservation")
        if task.cost:
            self.budgets[task.name, task.currency] -= task.cost
        if task.interval is None:
            self.tasks.remove(task)
        else:
            self.tasks[self.tasks.index(task)] = replace(task, due_at=now + task.interval)
        self.pending = None
