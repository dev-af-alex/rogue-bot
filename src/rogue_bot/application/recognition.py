"""Read the current frame with a bounded fallback on an unchanged screen."""

import subprocess
import time

from rogue_bot.adapters.codex import Settings, inspect_game
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import local, treasure_miner
from rogue_bot.adapters.vision.verification import changed
from rogue_bot.application.fishing import recognize_fishing

MAX_CODEX_PER_SCREEN = 2


class RecognitionService:
    def __init__(self, game, recorder, db, *, allow_codex):
        self.game = game
        self.recorder = recorder
        self.db = db
        self.allow_codex = allow_codex
        self.codex_settings = Settings.load() if allow_codex else None
        self.reset()

    def reset(self):
        self.codex_snap = None
        self.codex_calls = 0
        self.local_time = self.codex_time = 0

    def recognize(self, frame, *, path, snapshot, clock, previous_action, last_action):
        activity = self.game.activity
        self.codex_time = 0
        start = time.monotonic()
        if activity.mode == "fishing":
            view = recognize_fishing(
                activity,
                frame,
                age=clock() - last_action,
                previous_action=previous_action,
                recorder=self.recorder,
            )
            self.local_time = time.monotonic() - start
            return view
        if self.codex_snap is not None and changed(self.codex_snap, snapshot):
            self.codex_snap = None
        encounter = activity.attempt.encounter
        view = None
        if activity.phase != "playing":
            view = entry_screen(frame, activity.level)
        if view is None:
            view = local(
                frame,
                prefer_shop=activity.prefer_shop,
                profile=self.game.device.profile,
                retry_owned=activity.owned_skills
                if encounter.retry_reason == "dealing"
                else None,
            )
        view = encounter.recheck(view, clock)
        self.local_time = time.monotonic() - start
        if view or not self.allow_codex:
            return view or {"screen": "unknown"}
        return self._fallback(frame, path, snapshot)

    def _fallback(self, frame, path, snapshot):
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
        self.codex_time = time.monotonic() - start
        journal.end_call(self.db, path.name, stats, self.codex_time, view["screen"])
        if view["screen"] == "miner":
            return treasure_miner(frame)
        return view
