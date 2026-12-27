"""Bounded recovery within a single locked series, without replaying an input."""

import subprocess
import time

from rogue_bot.adapters.device import capture
from rogue_bot.adapters.device.managed import SERIAL
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.vision.entry import entry_screen, new_update
from rogue_bot.adapters.vision.screens import local
from rogue_bot.bootstrap.messages import Message, error_message


class PreparationCancelled(RuntimeError):
    """The operator stopped the worker before a session could be recorded."""


def transient(exc):
    if isinstance(exc, subprocess.SubprocessError):
        return True
    message = error_message(exc)
    if not isinstance(message, Message):
        return False
    if message.key == "grpc_error":
        cause = message.values["error"]
        if isinstance(cause, Message):
            return cause.key == "stream_lost"
        return cause in {"UNAVAILABLE", "CANCELLED", "DEADLINE_EXCEEDED"}
    return message.key in {"no_frame", "foreground", "stream_lost", "no_stream"}


class Autonomy:
    def __init__(self, device, cancelled, report):
        self.device = device
        self.cancelled = cancelled
        self.report = report
        self.attempts = 0
        self.update_started = False

    def update(self, phone):
        if self.update_started:
            raise RuntimeError(Message("game_update"))
        version = self.device.game_version()
        if not new_update(phone.frame()) or self.cancelled():
            return False
        self.update_started = True
        self.report("updating", self.attempts)
        try:
            if not self.cancelled():
                phone.tap((159, 375), False)
                self.device.install_update(version, self.cancelled)
        except (RuntimeError, subprocess.SubprocessError) as exc:
            # Never reconnect and replay an input after an uncertain store transition.
            if transient(exc):
                raise RuntimeError(Message("game_update")) from exc
            raise
        self.report("checking", self.attempts)
        return True

    def wait_screen(self, phone, level, *, playing, allow_update=False):
        """Neither an Android foreground check nor a loading animation confirms a run."""
        if phone.serial != SERIAL or not phone.mode.startswith("grpc"):
            raise RuntimeError(Message("grpc_device"))
        deadline = time.monotonic() + 75
        while not self.cancelled() and time.monotonic() < deadline:
            frame = phone.frame()
            if new_update(frame):
                if playing or not allow_update:
                    raise RuntimeError(Message("game_update"))
                if self.update(phone):
                    deadline = time.monotonic() + 75
                continue
            menu = entry_screen(frame, level)
            if menu and menu["screen"] != "wait":
                if playing:
                    raise RuntimeError(Message("resume_run"))
                return
            if playing:
                view = local(frame)
                if view and view["screen"] == "home":
                    raise RuntimeError(Message("resume_run"))
                if (
                    view
                    and view["screen"] not in {"unknown", "popup"}
                    and view.get("reason") not in {"loading", "intro"}
                ):
                    return
            time.sleep(0.35)
        if not self.cancelled():
            raise RuntimeError(Message("resume_run" if playing else "entry_screen"))

    def reconnect(self, phone, level, playing, exc, *, allow_update=False):
        while transient(exc) and self.attempts < 2 and not self.cancelled():
            self.attempts += 1
            self.report("recovering", self.attempts)
            # A stalled reader may still be shared with a viewer. Retire that
            # generation before discovering the new authenticated endpoint.
            if phone.source:
                capture.retire(phone.source)
            phone.close()
            try:
                self.device.ensure(self.cancelled)
                self.wait_screen(phone, level, playing=playing, allow_update=allow_update)
                return
            except (RuntimeError, subprocess.SubprocessError) as failure:
                exc = failure
        raise exc

    def prepare(self, phone, level, *, playing, allow_update=False):
        try:
            self.wait_screen(phone, level, playing=playing, allow_update=allow_update)
        except (RuntimeError, subprocess.SubprocessError) as exc:
            self.reconnect(phone, level, playing, exc, allow_update=allow_update)
        if self.cancelled():
            raise PreparationCancelled

    def recover(self, run, exc):
        if not transient(exc) or run.series.mode == "fishing":
            raise exc
        if journal.input_pending(run.db):
            raise RuntimeError(Message("input_unknown")) from exc
        self.reconnect(run.phone, run.series.level, run.series.phase == "playing", exc)
        if self.cancelled():
            return
        run.series.selected = False
        run.partial_cards = run.retry_reason = run.uncertain_since = None
        run.skill_offer = run.home_seen = run.codex_snap = None
        run.challenge_seen = None
        run.recorder.reset()
        # Keep previous, owned, counters and the original deadline.
        self.report("running", self.attempts)
