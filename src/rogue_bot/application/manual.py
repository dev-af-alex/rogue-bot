"""One local viewer can borrow input while the series worker is parked."""

import secrets
import time
from collections import deque
from dataclasses import replace
from threading import Lock

from pydantic import BaseModel, ConfigDict, Field

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.managed import SERIAL
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.device.play_store import verify_manual_focus
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.bootstrap.messages import Message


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
        self.source = None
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
            self._device_lock.close()
            self._device_lock = None

    def send(self, gesture, *, device=None):
        with self._lock:
            frame = next((f for f in reversed(self._sent) if f.sequence == gesture.frame), None)
        source = self.source
        if not frame or frame.timestamp <= self._after or not source.running:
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
