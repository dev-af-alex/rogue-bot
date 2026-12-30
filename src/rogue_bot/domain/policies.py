"""One decision and confirmation contract for live and recorded observations."""

from dataclasses import dataclass
from typing import Protocol

from rogue_bot.domain import fishing
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.daily_modes import DailyModes
from rogue_bot.domain.decisions import Decision, campaign_action
from rogue_bot.domain.navigation import OverlayHandler
from rogue_bot.domain.observations import CampaignObservation
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.domain.strategy import SkillPolicy

type View = dict[str, object]
type Activity = DailyActivity | fishing.FishingActivity | CampaignActivity


class ActivityPolicy(Protocol):
    @property
    def activity(self) -> Activity: ...
    def plan(self, view: View) -> Decision: ...
    def confirm(self, view: View, action: str) -> None: ...


@dataclass(frozen=True)
class DailyPolicy:
    activity: DailyActivity
    skills: SkillPolicy | None = None

    def plan(self, view: View) -> Decision:
        if view["screen"] == "notice":
            return Decision(*OverlayHandler.close_notice(view))
        task = self.activity.tasks.get(self.activity.phase)
        if view["screen"] == "dive_skills" and isinstance(task, DailyModes) and self.skills:
            return Decision(*task.dive.choose(dict(view), self.skills))
        return Decision(*self.activity.plan(view))

    def confirm(self, view: View, action: str) -> None:
        self.activity.apply(action, view)


@dataclass(frozen=True)
class FishingPolicy:
    activity: fishing.FishingActivity

    def plan(self, view: View) -> Decision:
        return Decision(*fishing.plan(view, self.activity))

    def confirm(self, view: View, action: str) -> None:
        self.activity.apply(action, view.get("map_name"), view=view)


@dataclass(frozen=True)
class CampaignPolicy:
    activity: CampaignActivity
    skills: SkillPolicy

    def plan(self, view: View) -> Decision:
        return self.choose(view, self.activity.attempt.skills)

    def choose(self, view, owned):
        return Decision(*campaign_action(view, self.activity, owned, self.skills))

    def confirm(self, view: View, action: str) -> None:
        self.activity.apply(action, view.get("map_name"))
        attempt = self.activity.attempt
        if action in {"ready", "home"}:
            entry = CampaignObservation.from_view(view)
            if entry and entry.chapter is not None:
                attempt.chapter = entry.chapter
                attempt.world_id = entry.world_id
        if view.get("screen") == "speed":
            multiplier = view.get("multiplier")
            attempt.speed = multiplier if type(multiplier) is int else None
        if view.get("screen") == "path" or "tokens" in view:
            tokens = view.get("tokens")
            attempt.tokens = tokens if type(tokens) is int else None
        elif view.get("screen") == "shop":
            balance = view.get("balance_label")
            attempt.tokens = (
                int(balance) if isinstance(balance, str) and balance.isdecimal() else None
            )
        self.skills.update_owned(attempt.skills, view, action)
        attempt.encounter.confirmed(view, action)
