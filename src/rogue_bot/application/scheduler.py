"""In-process task selection at confirmed home boundaries. No timers or device I/O."""

from dataclasses import dataclass, replace

from rogue_bot.domain.series import CampaignActivity

PATROL_INTERVAL = 2 * 3600
PATROL_CAP = 8 * 3600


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
    """One explicitly supplied plan for one account. A reservation is not input permission."""

    def __init__(self, game, tasks, *, budgets=None):
        self.game = game
        self.account = game.account
        self.tasks = sorted(tasks, key=lambda task: task.priority, reverse=True)
        if len({task.name for task in self.tasks}) != len(self.tasks):
            raise ValueError("Each scheduled task needs a distinct name")
        self.budgets = dict(budgets or {})
        self.pending = None

    def reserve(self, now, *, input_pending, cancelled=False):
        game = self.game
        if game.account is not self.account:
            return None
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
        for task in self.tasks:
            if task.due_at > now:
                continue
            if task.cost > self.budgets.get((task.name, task.currency), 0):
                continue
            self.pending = task
            return task
        return None

    def cancel_before_input(self, task):
        if self.game.account is not self.account or task is None or self.pending is not task:
            raise ValueError("No matching reservation")
        self.pending = None

    def confirm(self, task, now):
        if self.game.account is not self.account or task is None or self.pending is not task:
            raise ValueError("No matching reservation")
        if task.cost:
            self.budgets[task.name, task.currency] -= task.cost
        if task.interval is None:
            self.tasks.remove(task)
        else:
            self.tasks[self.tasks.index(task)] = replace(task, due_at=now + task.interval)
        self.pending = None
