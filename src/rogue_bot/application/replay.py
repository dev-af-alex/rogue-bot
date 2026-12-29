"""Audit recorded decisions without connecting to a phone or a model."""

from collections import Counter

from rogue_bot.adapters.storage.queries import (
    journal_rows,
    read_recorded_frame,
    replay_snapshot,
)
from rogue_bot.application.planning import policy_for
from rogue_bot.domain.fishing import EXCHANGE_SCREENS, Exchange, FishingActivity
from rogue_bot.domain.series import create_activity


def frame_path(folder, name):
    path = (folder / name).resolve()
    if path.parent != folder or path.suffix != ".png":
        raise ValueError("Invalid journal frame path")
    return path


def recognize_frame(frame, series, view):
    from rogue_bot.adapters.vision import daily, fishing
    from rogue_bot.adapters.vision.entry import entry_screen
    from rogue_bot.adapters.vision.screens import local

    if series.mode == "daily":
        return daily.detect(frame, series)
    if series.mode == "fishing":
        if view.get("grade") and fishing.grade(frame) == view["grade"]:
            return {"screen": "wait"}
        return fishing.detect(frame, series.phase)
    entry = entry_screen(frame, series.level) if series.phase != "playing" else None
    return entry or local(frame, prefer_shop=series.prefer_shop)


def ocr_result(path, series, view):
    frame = read_recorded_frame(path)
    if frame is None:
        return "damaged"
    current = recognize_frame(frame, series, view)
    match = current and current.get("screen") == view.get("screen")
    return "ocr_matched" if match else "ocr_review"


def replay(folder, *, check_ocr=False, on_mismatch=None):
    folder = folder.resolve()
    counts = Counter()
    (mode, level, limit), upper, identity = replay_snapshot(folder)
    series = create_activity(limit, mode=mode, level=level)
    policy = policy_for(series)
    for name, view, action, required in journal_rows(folder, upper, identity=identity):
        if isinstance(series, FishingActivity) and view.get("screen") in EXCHANGE_SCREENS:
            # Offline only. A resumed live session needs independent permission to exchange.
            series.context.exchange = (
                Exchange.from_record(view["exchange"]) if "exchange" in view else None
            )
        if name:
            counts["observations"] += 1
            path = frame_path(folder, name)
            if not path.is_file():
                counts["missing" if required else "omitted"] += 1
            elif check_ocr:
                counts[ocr_result(path, series, view)] += 1
            if action:
                predicted = policy.plan(view).action
                counts["matched" if predicted == action else "review"] += 1
                if predicted != action and on_mismatch:
                    on_mismatch(name, action, predicted)
        if action:
            policy.confirm(view, action)
    return counts
