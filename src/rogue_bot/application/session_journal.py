"""Translate session activity into ordered journal records and restore confirmed actions."""

import time
from dataclasses import dataclass, field
from sqlite3 import Connection

from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.vision import ocr
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.fishing import Exchange, FishingActivity


@dataclass
class StepTiming:
    start: float = field(default_factory=time.monotonic)
    capture: float = 0
    local: float = 0
    codex: float = 0
    verification: float = 0
    details: dict = field(default_factory=dict)

    def capture_metrics(self, phone, stage):
        metrics = getattr(phone, "frame_metrics", None)
        if isinstance(metrics, dict):
            self.details.setdefault(stage, []).append(metrics)

    def durations(self):
        return (
            self.capture,
            self.local,
            self.codex,
            self.verification,
            time.monotonic() - self.start,
        )


@dataclass(frozen=True)
class SessionJournal:
    db: Connection

    def has_history(self) -> bool:
        return journal.has_history(self.db)

    def commit_launch(self, count: int | None, joined: bool) -> None:
        journal.launch(self.db, count, joined)

    def input_pending(self) -> bool:
        return journal.input_pending(self.db)

    def begin_input(self, frame: str, action: str) -> None:
        journal.begin_input(self.db, frame, action)

    def cancel_input(self, frame: str) -> None:
        journal.cancel_input(self.db, frame)

    def begin_call(self, frame: str) -> None:
        journal.begin_call(self.db, frame)

    def end_call(self, frame: str, stats: dict, duration: float, screen: str) -> None:
        journal.end_call(self.db, frame, stats, duration, screen)

    def restore(self, game):
        for view, action in journal.actions(self.db):
            game.policy.confirm(view, action)
        game.reset_observation()
        if isinstance(game.activity, FishingActivity):
            state = game.activity.context
            if state.exchange and state.exchange.used is None:
                state.exchange = Exchange()
        if game.activity.phase == "done":
            raise RuntimeError(Message("finished"))

    def record(self, path, activity, view, action, timing):
        print(time.strftime("%H:%M:%S"), path.name, view, action, flush=True)
        attempt = activity.attempts_used
        if activity.phase in {"aiming", "playing"} or action in {"home", "aim"}:
            attempt += 1
        event = journal.Observation(
            path,
            view,
            action,
            path.is_file(),
            attempt,
            activity.phase,
            timing.durations(),
            ocr.ocr_stats(),
            timing.details,
        )
        journal.append(self.db, event)
