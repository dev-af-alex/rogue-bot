"""One local viewer can borrow input while the series worker is parked."""

import secrets
import time
from collections import deque
from dataclasses import dataclass, replace
from threading import Lock

from pydantic import BaseModel, ConfigDict, Field

from rogue_bot.adapters.device.capture import Source
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.managed import SERIAL
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.device.play_store import verify_manual_focus
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.bootstrap.messages import Message


class SessionConflict(RuntimeError):
    """The requested transition is unavailable in this state."""


class Point(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    x: int = Field(ge=0, lt=1272)
    y: int = Field(ge=0, lt=2772)


class Gesture(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    frame: int = Field(ge=1)
    start: Point
    end: Point | None = None
    duration: int = Field(default=250, ge=50, le=1500)


class View:
    """Bind gestures to frames actually sent over this connection. Never retain pixels."""

    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.source: Source | None = None
        self._lock = Lock()
        self._sent = deque(maxlen=48)
        self._after = 0
        self._device_lock = None
        self.manual = False
        self.encoder = None

    def sent(self, frame):
        with self._lock:
            self._sent.append(replace(frame, image=None))

    def enable(self, running):
        if not running and not self._device_lock:
            self._device_lock = lock_phone(data_dir() / "phone.lock")
        self.manual = True
        self._after = time.monotonic()

    def disable(self):
        self.manual = False
        if self._device_lock:
            lock, self._device_lock = self._device_lock, None
            lock.close()

    def send(self, gesture: Gesture, *, device=None):
        with self._lock:
            frame = next((f for f in reversed(self._sent) if f.sequence == gesture.frame), None)
        source = self.source
        if not frame or frame.timestamp <= self._after or source is None or not source.running:
            raise RuntimeError(Message("stale_frame"))
        phone = Phone(source.mode)
        if phone.serial != source.serial or not phone.serial.startswith("emulator-"):
            raise RuntimeError(Message("grpc_device"))
        if device and phone.serial == SERIAL:
            verify_manual_focus(device)
        else:
            phone.verify()
        source.frames.guard(frame)
        if time.monotonic() - frame.timestamp > 0.6:
            raise RuntimeError(Message("stale_frame"))
        self._after = time.monotonic()
        try:
            phone.gesture(gesture.start, gesture.end, gesture.duration)
        finally:
            self._after = time.monotonic()


@dataclass
class ManualControl:
    """Access is serialized by the controller lock, including the actual gesture."""

    view: View | None = None
    parked: bool = False

    @property
    def enabled(self):
        return bool(self.view and self.view.manual)

    def ready(self, active):
        return self.enabled and (not active or self.parked)

    def attach(self, view):
        if self.view is not view:
            if self.view:
                self.detach(self.view)
            self.view = view

    def detach(self, view):
        if self.view is view:
            self.view = None
            view.disable()

    def require_view(self, token):
        if not self.view or self.view.token != token:
            raise SessionConflict(Message("no_stream"))
        return self.view

    def revoke(self):
        if self.view and self.view.manual:
            try:
                self.view.disable()
            except Exception:
                self.view = None
                raise

    def wait_for_resume(self, folder, status):
        # Only the worker calls this, after its last gesture has finished.
        self.parked = (
            status == "running"
            and not (folder / "stop").exists()
            and ((folder / "pause").exists() or self.enabled)
        )
        return self.parked

    def send(self, token, gesture, *, active, device):
        view = self.require_view(token)
        if not self.enabled:
            raise SessionConflict(Message("no_stream"))
        if not self.ready(active):
            raise SessionConflict(Message("manual_wait"))
        view.send(gesture, device=None if active else device)
