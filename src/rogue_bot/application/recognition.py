"""Read the current frame with a bounded fallback on an unchanged screen."""

import subprocess
import time

from rogue_bot.adapters.codex import inspect_game
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.minigames import treasure_miner
from rogue_bot.adapters.vision.screens import local
from rogue_bot.adapters.vision.verification import changed
from rogue_bot.application.fishing import recognize_fishing

MAX_CODEX_PER_SCREEN = 2


class RecognitionService:
    def __init__(self, game, recorder, db, *, daily=None, codex_settings=None):
        self.game = game
        self.recorder = recorder
        self.db = db
        self.daily = daily
        self.codex_settings = codex_settings
        self.reset()

    def reset(self):
        self.codex_snap = None
        self.codex_calls = 0

    def recognize(self, frame, *, path, snapshot, timing, clock, previous_action, last_action):
        activity = self.game.activity
        start = time.monotonic()
        if self.daily:
            view = self.daily.recognize(frame)
            timing.local = time.monotonic() - start
            timing.details["daily"] = timing.local
            return view
        if activity.mode == "fishing":
            view = recognize_fishing(
                activity,
                frame,
                age=clock() - last_action,
                previous_action=previous_action,
                recorder=self.recorder,
            )
            timing.local = time.monotonic() - start
            timing.details["fishing"] = timing.local
            return view
        if self.codex_snap is not None:
            if changed(self.codex_snap, snapshot):
                self.codex_snap = None
            timing.details["fallback_diff"] = time.monotonic() - start
        view = self._campaign_view(frame, clock, timing)
        timing.local = time.monotonic() - start
        if view or self.codex_settings is None:
            return view or {"screen": "unknown"}
        return self._fallback(frame, path, snapshot, timing)

    def _campaign_view(self, frame, clock, timing):
        activity = self.game.activity
        encounter = activity.attempt.encounter
        view = None
        if activity.phase != "playing":
            before = time.monotonic()
            view = entry_screen(frame, activity.level)
            timing.details["entry_screen"] = time.monotonic() - before
        if view is None:
            before = time.monotonic()
            view = local(
                frame,
                prefer_shop=activity.prefer_shop,
                profile=self.game.device.profile,
                retry_owned=activity.owned_skills
                if encounter.retry_reason == "dealing"
                else None,
            )
            timing.details["local"] = time.monotonic() - before
        before = time.monotonic()
        view = encounter.recheck(view, clock)
        timing.details["recheck"] = time.monotonic() - before
        return view

    def _fallback(self, frame, path, snapshot, timing):
        activity = self.game.activity
        if self.codex_snap is None:
            self.codex_snap = snapshot
            self.codex_calls = 0
        if self.codex_calls >= MAX_CODEX_PER_SCREEN:
            return {"screen": "unknown", "reason": "Codex limit on unchanged screen"}
        self.recorder.keep()
        self.recorder.update("codex")
        self.codex_calls += 1
        journal.begin_call(self.db, path.name)
        start = time.monotonic()
        stats = {}
        try:
            view = inspect_game(
                path,
                activity.owned_skills,
                activity.phase,
                prefer_shop=activity.prefer_shop,
                settings=self.codex_settings,
                stats=stats,
            )
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            stats["failure"] = type(exc).__name__
            view = {"screen": "unknown", "error": type(exc).__name__}
        timing.codex = time.monotonic() - start
        journal.end_call(self.db, path.name, stats, timing.codex, view["screen"])
        return safe_model_view(view, frame)


def safe_model_view(view, frame):
    """Model coordinates and side labels cannot establish that an offer is free."""
    screen = view["screen"]
    if screen in {"minigame", "event"}:
        return {"screen": "unknown", "reason": f"unverified {screen}"}
    if screen in {"victory", "defeat"}:
        # Planning must locate Continue locally, away from the adjacent x2 offer.
        return {"screen": screen}
    if screen == "miner":
        return treasure_miner(frame)
    return view
