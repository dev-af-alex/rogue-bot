"""Frame retention and progress indicators for one active worker."""

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import cv2

MAX_CONTEXT_BYTES = 256 * 1024 * 1024


def encode(image):
    try:
        ok, data = cv2.imencode(".png", image)
    except cv2.error as exc:
        raise OSError("Unable to encode frame") from exc
    if not ok:
        raise OSError("Unable to encode frame")
    return data


class Progress:
    """Track silence and movement independently from retention and PNG encoding."""

    def __init__(self, clock):
        self.clock = clock
        self.reset()

    def reset(self):
        self.reference = None
        self.since = self.changed = self.updated = self.clock()
        self.state = "starting"
        self.warned = False

    def update(self, state):
        now = self.clock()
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
        if action or self.reference is None or cv2.absdiff(thumb, self.reference).mean() >= 1.6:
            self.reference = thumb
            self.changed = now
            self.warned = False

    def needs_context(self):
        return self.updated - self.changed >= 15 and not self.warned

    def snapshot(self):
        now = self.clock()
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


class Recorder:
    def __init__(self, mode="context", seconds=12, *, clock=None):
        if mode not in ("context", "decisions", "all") or not 1 <= seconds <= 60:
            raise ValueError("Invalid frame retention")
        self.mode = mode
        self.seconds = seconds
        self.pending = deque()
        self.pending_bytes = 0
        self.encoder = None
        self.encoding = None
        self.current = None
        self.next_sample = 0
        self.clock = time.monotonic if clock is None else clock
        self.progress = Progress(self.clock)

    def reset(self):
        self.progress.reset()

    @property
    def state(self):
        return self.progress.state

    def snapshot(self):
        return self.progress.snapshot()

    def update(self, state):
        self.progress.update(state)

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

    def close(self):
        if self.encoder:
            self.encoder.shutdown()
            self.encoder = None
        self.encoding = None
        self.pending.clear()
        self.pending_bytes = 0

    def retain(self, now, path, data):
        self.pending.append((now, path, data))
        self.pending_bytes += data.nbytes
        self.expire(now)

    def drain(self):
        # Only the game thread mutates the retention window or writes files.
        if self.encoding is None:
            return
        now, path, image, future = self.encoding
        self.encoding = None
        try:
            data = future.result()
        except OSError:
            self.retain(now, path, image)
            raise
        self.retain(now, path, data)

    def flush(self):
        self.keep()
        try:
            self.drain()
        except OSError:
            # Retry a failed encode below using the original pixels.
            pass
        while self.pending:
            _, path, data = self.pending[0]
            if data.ndim == 3:
                if not cv2.imwrite(str(path), data):
                    raise OSError("Unable to save animation frame")
            else:
                path.write_bytes(data)
            self.pending.popleft()
            self.pending_bytes -= data.nbytes

    def animation(self, folder, frame):
        """Sample long waits at 2 fps without OCR or PNG encoding in context mode."""
        now = self.clock()
        if self.mode == "decisions" or now < self.next_sample:
            return
        self.next_sample = now + 0.5
        path = folder / f"{time.time_ns()}.png"
        snap = cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)
        if self.mode == "all":
            self.capture(path, snap)
        else:
            self.drain()
            self.retain(now, path, snap)

    def expire(self, now):
        while self.pending and (
            self.pending[0][0] < now - self.seconds or self.pending_bytes > MAX_CONTEXT_BYTES
        ):
            self.pending_bytes -= self.pending.popleft()[2].nbytes

    def observe(self, image, view, action):
        self.progress.observe(image, view, action)
        now = self.progress.updated
        if view.get("screen") != "wait" or action:
            self.keep()
        if self.mode == "context":
            # Never enqueue more than one raw preview, even under sustained load.
            self.drain()
            self.expire(now)
            if self.progress.needs_context():
                self.flush()
                self.progress.warned = True
            if self.current:
                path, snap = self.current
                if self.encoder is None:
                    self.encoder = ThreadPoolExecutor(
                        max_workers=1, thread_name_prefix="context"
                    )
                image = snap.copy()
                self.encoding = now, path, image, self.encoder.submit(encode, image)
        self.current = None
