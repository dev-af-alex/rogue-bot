"""Select due work at home and persist only verified observations."""

import time

from rogue_bot.adapters.storage.daily import PatrolClock
from rogue_bot.adapters.vision import daily
from rogue_bot.application.scheduler import Scheduler, Task
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.daily import PATROL_INTERVAL, Patrol


class DailyRoutine:
    def __init__(self, game):
        self.activity = game.activity
        self.clock = PatrolClock(data_dir() / "daily.db", game.device.serial)
        start = self.clock.start_time(time.time())
        # Patrol time shows whole seconds. The first eligible reading is 02:00:01.
        tasks = [Task("patrol") if start is None else Task.patrol(start + 1)]
        self.schedule = Scheduler(game, tasks)

    def recognize(self, frame):
        activity = self.activity
        view = daily.detect(frame, activity)
        if view and view["screen"] == "home":
            task = self.schedule.next_due(time.time(), finished=activity.finished)
            view["task"] = task.name if task else None
            if not task and not activity.finished:
                view["reason"] = "patrol_early"
        # Never try to interact with an ad. Wait for the game to return or
        # the session idle timeout, including on an unchanged counter.
        patrol = activity.tasks.get(activity.phase)
        if (
            isinstance(patrol, Patrol)
            and patrol.pending == "ads"
            and (
                not view
                or (view["screen"] == "quick_patrol" and view.get("ads") == patrol.remaining)
            )
        ):
            return {"screen": "wait", "reason": "patrol_ad"}
        return view or {"screen": "unknown"}

    def confirm(self, view, action):
        if action in {"collect_patrol", "patrol_reset"}:
            self.clock.save(time.time(), view.get("seconds", 0), claimed=True)
        elif action == "close_patrol" and view["seconds"] <= PATROL_INTERVAL:
            self.clock.save(time.time(), view["seconds"], claimed=False)
