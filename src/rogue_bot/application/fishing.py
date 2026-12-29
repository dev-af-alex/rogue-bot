"""Interpret fishing frames with the current cast and exchange state."""

from rogue_bot.adapters.vision import fishing
from rogue_bot.domain.fishing import RESULTS, FishingActivity, pull_ms


def recognize_fishing(activity: FishingActivity, frame, *, age, previous_action, recorder):
    state = activity.context
    if (
        previous_action
        in {
            "open_pass",
            "close_pass",
            "open_packs",
            "close_packs",
            "claim_event_reward",
            "open_tasks",
            "close_tasks",
            "claim_task",
            "claim_task_reward",
            "leave_exchange",
            "leave_lake",
            "claim_bait",
            "claim_progress",
            "select_max",
            "exchange_max",
            "visit_exchange",
            "select_bait",
        }
        and age < 0.7
    ):
        return {"screen": "wait", "reason": "transition"}
    if (
        previous_action
        in RESULTS | {"next_lake", "claim_progress", "claim_pass", "claim_ad_pack"}
        and age < 1.6
    ):
        return {"screen": "wait", "reason": "transition"}
    view = fishing.detect(frame, activity.phase)
    if (
        state.exchange
        and view
        and view["screen"]
        in {"lake", "fishing_event", "exchange_shop", "exchange_bait", "bait_reward"}
    ):
        view = dict(view, exchange=state.exchange.record())
    if view and view["screen"] == "tension":
        return observe_tension(state, view)
    if not view and activity.phase == "playing" and age < 9:
        if previous_action == "cast" and not state.cast_grade:
            state.cast_grade = fishing.grade(frame)
            if state.cast_grade:
                recorder.keep()
                return {"screen": "wait", "reason": "bite", "grade": state.cast_grade}
        return {"screen": "wait", "reason": "bite"}
    return view or {"screen": "unknown"}


def observe_tension(state, view):
    floor = state.line.observe(view["tension"])
    view = dict(
        view,
        floor=floor,
        rarity=state.line.rarity(state.bait_cost),
        rates=state.line.rates,
    )
    if state.let_go is None and floor is not None:
        state.let_go = bool(
            state.exchange and state.exchange.remaining and view["rarity"] == "Rare"
        )
    if state.let_go:
        return dict(
            view,
            screen="wait",
            reason="release_rare",
            remaining=state.exchange.remaining,
        )
    view["hold_ms"] = pull_ms(view)
    if not view["hold_ms"]:
        return dict(view, screen="wait", reason="release")
    return view
