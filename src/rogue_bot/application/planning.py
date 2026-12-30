"""Bind a decision strategy to one activity, independent of how views were recorded."""

from rogue_bot.application.skills import policy
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.policies import (
    Activity,
    ActivityPolicy,
    CampaignPolicy,
    DailyPolicy,
    FishingPolicy,
)
from rogue_bot.domain.series import FINISH, CampaignActivity
from rogue_bot.domain.strategy import SkillPolicy


def policy_for(activity: Activity, *, skills: SkillPolicy | None = None) -> ActivityPolicy:
    if isinstance(activity, DailyActivity):
        return DailyPolicy(activity, skills if skills is not None else policy())
    if isinstance(activity, FishingActivity):
        return FishingPolicy(activity)
    if isinstance(activity, CampaignActivity):
        return CampaignPolicy(activity, skills if skills is not None else policy())
    raise ValueError(f"Unknown activity: {type(activity).__name__}")


def continue_point(frame, layout):
    from rogue_bot.adapters.vision.combat import continue_point as detect

    return detect(frame, layout)


def observed_view(view, frame):
    if frame is None or view["screen"] not in FINISH:
        return view
    return {**view, "verified_continue": continue_point(frame, layout_of(view))}


def plan(view, series, owned, frame):
    """Compatibility entry point for callers supplying an explicit inventory."""
    strategy = policy_for(series)
    observation = observed_view(view, frame)
    if isinstance(strategy, CampaignPolicy):
        return strategy.choose(observation, owned)
    return strategy.plan(observation)
