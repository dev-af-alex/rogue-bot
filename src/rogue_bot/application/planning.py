"""Shared action selection for live campaigns, replay and benchmarks."""

from rogue_bot.adapters.vision.screens import continue_point
from rogue_bot.application.skills import policy
from rogue_bot.domain import decisions
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.series import FINISH


def plan(view, series, owned, frame):
    button = None
    if view["screen"] in FINISH:
        button = (
            continue_point(frame, layout_of(view))
            if frame is not None
            else view.get("verified_continue")
        )
    return decisions.plan(view, series, owned, policy(), button)
