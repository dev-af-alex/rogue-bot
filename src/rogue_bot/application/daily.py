"""Select due work at home and persist only verified observations."""

from rogue_bot.adapters.vision import daily
from rogue_bot.application.scheduler import Scheduler, Task
from rogue_bot.domain.daily import PATROL_INTERVAL


class DailyRoutine:
    def __init__(self, game, patrol_clock, now):
        self.activity = game.activity
        self.clock = patrol_clock
        self.now = now
        start = self.clock.start_time(self.now())
        # Patrol time shows whole seconds. The first eligible reading is 02:00:01.
        tasks = [Task("patrol") if start is None else Task.patrol(start + 1)]
        tasks.extend(Task(name) for name in self.activity.tasks if name != "patrol")
        self.schedule = Scheduler(game, tasks)

    def recognize(self, frame):
        activity = self.activity
        view = daily.detect(frame, activity)
        if view and view["screen"] == "home":
            task = self.schedule.next_due(self.now(), finished=activity.finished)
            view["task"] = task.name if task else None
            if not task and not activity.finished:
                view["reason"] = "patrol_early"
        # Keep the receipt while a video or its original button remains visible.
        if activity.awaiting_ad and (
            not view or (view["screen"] != "notice" and not activity.plan(view)[0])
        ):
            return {"screen": "wait", "reason": "patrol_ad"}
        if not view and activity.last_action in {
            "dive_finish",
            "quest_chest",
            "quest_continue",
            "quest_cards",
            "collect_daily",
            "silver_free",
            "obsidian_free",
        }:
            return {"screen": "wait", "reason": "transition"}
        return view or {"screen": "unknown"}

    def confirm(self, view, action):
        if action in {"collect_patrol", "patrol_reset"}:
            self.clock.record_claim(self.now(), view.get("seconds", 0))
        elif action == "close_patrol" and view["seconds"] <= PATROL_INTERVAL:
            self.clock.record_timer(self.now(), view["seconds"])
