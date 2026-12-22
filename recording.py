"""Frame retention and progress indicators for one active worker."""

import time
from collections import deque
from typing import Literal

import cv2

Retention = Literal["context", "decisions", "all"]


class Recorder:
    def __init__(self, mode="context", seconds=12):
        if mode not in ("context", "decisions", "all") or not 1 <= seconds <= 60:
            raise ValueError("Invalid frame retention")
        self.mode = mode
        self.seconds = seconds
        self.pending = deque()
        self.current = None
        self.next_sample = 0
        self.reset()

    def reset(self):
        self.reference = None
        self.since = self.changed = self.updated = time.monotonic()
        self.state = "starting"
        self.warned = False

    def capture(self, path, image):
        self.current = (path, image)
        if self.mode == "all":
            self.keep()

    def keep(self):
        if self.current is not None:
            path, image = self.current
            if not cv2.imwrite(str(path), image):
                raise OSError("Unable to save frame")
            self.current = None

    def flush(self):
        self.keep()
        while self.pending:
            _, path, data = self.pending[0]
            if data.ndim == 3:
                if not cv2.imwrite(str(path), data):
                    raise OSError("Unable to save animation frame")
            else:
                path.write_bytes(data)
            self.pending.popleft()

    def animation(self, folder, frame):
        """Sample long waits at 2 fps without OCR or PNG encoding in context mode."""
        now = time.monotonic()
        if self.mode == "decisions" or now < self.next_sample:
            return
        self.next_sample = now + 0.5
        path = folder / f"{time.time_ns()}.png"
        snap = cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)
        if self.mode == "all":
            self.capture(path, snap)
        else:
            self.expire(now)
            self.pending.append((now, path, snap))

    def expire(self, now):
        while self.pending and self.pending[0][0] < now - self.seconds:
            self.pending.popleft()

    def update(self, state):
        now = time.monotonic()
        if state != self.state:
            self.since = now
        self.state = state
        self.updated = now

    def observe(self, image, view, action):
        screen = view.get("screen", "stale")
        state = view.get("reason") if screen == "wait" else screen
        self.update("spin" if action == "spin" else state or "wait")
        now = self.updated
        thumb = cv2.resize(image, (96, 209), interpolation=cv2.INTER_AREA)
        if (
            action
            or self.reference is None
            or cv2.absdiff(thumb, self.reference).mean() >= 1.6
        ):
            self.reference = thumb
            self.changed = now
            self.warned = False
        if screen != "wait" or action:
            self.keep()
        if self.mode == "context":
            self.expire(now)
            if now - self.changed >= 15 and not self.warned:
                self.flush()
                self.warned = True
            if self.current:
                path, snap = self.current
                ok, data = cv2.imencode(".png", snap)
                if not ok:
                    raise OSError("Unable to encode frame")
                self.pending.append((now, path, data))
        self.current = None

    def snapshot(self):
        now = time.monotonic()
        warning = None
        if now - self.updated >= 15:
            warning = "heartbeat"
        elif now - self.changed >= 15 and self.state != "codex":
            warning = "static"
        return dict(
            state=self.state,
            elapsed=int(now - self.since),
            unchanged=int(now - self.changed),
            silence=int(now - self.updated),
            warning=warning,
        )
