"""ADB access bound to a single phone with Rogue Legend in the foreground."""

import gzip
import subprocess
import time
import zlib
from contextlib import ExitStack
from queue import Empty
from statistics import median
from typing import get_args

import cv2
import numpy as np

from rogue_bot.adapters.device.capture import FrameBuffer, StaleFrame, VideoFrame
from rogue_bot.application.device_errors import InputNotStarted, TransportInterrupted
from rogue_bot.bootstrap.config import Capture, defaults
from rogue_bot.bootstrap.messages import Message
from rogue_bot.bootstrap.portable import adb_executable
from rogue_bot.domain.fishing import (
    MAX_CAST_LATENCY,
    CastTiming,
    cast_center,
    cast_on_target,
    needle_stop,
    release_line,
    sweep_issue,
)

GAME = "com.pockethaven.roguelegend/"


def visual_change(before, current, point=None):
    # Sparse samples avoid resizing and OCR on every intermediate video frame.
    def differs(a, b, fraction):
        diff = cv2.absdiff(a, b)
        return diff is not None and (diff.max(axis=2) > 48).mean() > fraction

    if point:
        x, y = (v * 4 for v in point)
        box = np.s_[max(0, y - 44) : y + 44 : 4, max(0, x - 70) : x + 70 : 4]
        if differs(before[box], current[box], 0.07):
            return True
    return differs(before[::16, ::16], current[::16, ::16], 0.035)


class Phone:
    _cast_transport: str | None = None

    def __init__(self, capture=None):
        self.mode = capture or defaults().capture
        if self.mode not in get_args(Capture):
            raise ValueError("Invalid ROGUE_CAPTURE")
        self.source = self.last = None
        self._subscriptions = ExitStack()
        self.before_input = None
        self.after_input = 0
        self._reset_cast_timing()
        self.frame_metrics: dict = {}
        self.compress = True
        self.executable = adb_executable()
        if not self.executable:
            raise RuntimeError(Message("adb_missing"))
        self.serial = subprocess.check_output(
            [self.executable, "get-serialno"], timeout=12, text=True
        ).strip()

    def adb(self, *args):
        return subprocess.check_output([self.executable, "-s", self.serial, *args], timeout=12)

    def verify(self):
        focus = self.adb("shell", "dumpsys window | grep mCurrentFocus").decode()
        if GAME not in focus:
            raise TransportInterrupted(Message("foreground"))

    def frame(self):
        requested = time.monotonic()
        self.verify()
        verified = time.monotonic()
        metrics = self.frame_metrics = {"focus": verified - requested, "transport": self.mode}
        if self.mode != "adb":
            from rogue_bot.adapters.device import capture

            if self.source is None:
                self.source = self._subscriptions.enter_context(
                    capture.subscription(self.serial, mode=self.mode)
                )
            self.last = self.source.frames.read(max(self.after_input, requested))
            received = time.monotonic()
            if self._cast_transport is not None and self.last.transport != self._cast_transport:
                self._reset_cast_timing()
            if self._cast_transport is not None:
                self.cast_timing.focus.append(verified - requested)
            metrics["frame_wait"] = received - verified
            metrics["frame_age"] = received - self.last.timestamp
            metrics["transport"] = self.last.transport or self.mode
            if received - requested > 0.5:
                self.verify()
                metrics["refocus"] = time.monotonic() - received
            return self.last.image
        image = self.screenshot()
        metrics["frame_wait"] = time.monotonic() - verified
        return image

    def wait_for_signal(self, visible, cancelled, timeout, *, interval=0):
        """Watch the video only. A signal always requires a new verified frame."""
        reference = self.before_input or self.last
        self.before_input = None
        if not self.source or reference is None:
            return
        after = max(self.after_input, reference.timestamp)
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0 and not cancelled():
            latest = self.source.frames.wait_update(after, min(remaining, 0.2))
            if latest is None:
                continue
            if latest.generation != reference.generation or visible(latest.image):
                return
            after = latest.timestamp + interval

    def wait_for_update(self, point, waiting, idle):
        if not self.source:  # ADB diagnostics already block for a full capture.
            return
        reference = self.before_input or self.last
        sent = self.before_input is not None
        self.before_input = None
        if reference is None:
            return
        now = time.monotonic()
        # Animated battles need only a few checks per second. A static page
        # still gets a periodic full scan, including small text-only changes.
        after = max(self.after_input, now + (0.18 if waiting else 0))
        deadline = now + (0.55 if sent else min(0.60, 0.25 + 0.07 * idle))
        candidate = None
        while (remaining := deadline - time.monotonic()) > 0:
            latest = self.source.frames.wait_update(after, remaining)
            if latest is None or latest.generation != reference.generation:
                return
            after = latest.timestamp
            if not visual_change(reference.image, latest.image, point):
                candidate = None
                continue
            if not sent or (
                candidate is not None and not visual_change(candidate, latest.image, point)
            ):
                return
            candidate = latest.image

    def close(self):
        self.source = self.last = self.before_input = None
        self._reset_cast_timing()
        self._subscriptions.close()

    def _reset_cast_timing(self):
        self._cast_transport = None
        self.cast_timing = CastTiming()
        self.cast_latency: float | None = None
        self.cast_source = None

    def screenshot(self):
        raw = self.raw_capture()
        if len(raw) == 1272 * 2772 * 4 + 16 and tuple(np.frombuffer(raw, "<u4", 3)) == (
            1272,
            2772,
            1,
        ):
            rgba = np.frombuffer(raw, np.uint8, offset=16).reshape(2772, 1272, 4)
            return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
        png = self.adb("exec-out", "screencap", "-p")
        frame = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if frame is None or frame.shape[:2] != (2772, 1272):
            raise RuntimeError(Message("screenshot"))
        return frame

    def raw_capture(self):
        if self.compress:
            try:
                data = self.adb("exec-out", "screencap | gzip -1")
                raw = gzip.decompress(data)
                if len(raw) == 1272 * 2772 * 4 + 16:
                    return raw
            except gzip.BadGzipFile, EOFError, zlib.error, subprocess.SubprocessError:
                pass
            # Some Android builds lack gzip. Retry on the same device only.
            self.compress = False
            self.verify()
        return self.adb("exec-out", "screencap")

    def _verify_input_focus(self):
        # Only this read-only operation can prove a transport error preceded input.
        try:
            self.verify()
        except TransportInterrupted as exc:
            raise InputNotStarted(*exc.args) from exc
        except subprocess.SubprocessError as exc:
            raise InputNotStarted(Message("connection")) from exc

    def _guard_input_frame(self) -> tuple[FrameBuffer, VideoFrame]:
        source, decision = self.source, self.last
        if source is None:
            raise InputNotStarted(Message("no_stream"))
        if decision is None:
            raise StaleFrame(Message("stale_frame"))
        source.frames.guard(decision)
        return source.frames, decision

    @staticmethod
    def _measure_response(samples, before, generation, started, feedback, cancelled):
        # The producer timestamps the frame before decoding. Neither ADB's
        # return time nor the time we inspect the crop is the response time.
        deadline = started + MAX_CAST_LATENCY
        while not cancelled():
            try:
                stamp, stream, crop = samples.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                break
            if stream != generation or stamp > deadline:
                break
            if stamp > started and feedback(before, crop):
                return stamp - started
        return None

    def aim(self, point, area, feedback, cancelled):
        """Log opening feedback separately and freeze the estimate for this sweep."""
        self.cast_latency = None
        self.cast_source = None
        self._verify_input_focus()
        try:
            frames, decision = self._guard_input_frame()
        except StaleFrame:
            return False
        x, y = (str(n * 4) for n in point)
        with frames.watch_region(area) as samples:
            if cancelled():
                return False
            try:
                frames.guard(decision)
            except StaleFrame:
                return False
            started, finished = self._send_input("tap", x, y)
            opening = self._measure_response(
                samples, decision.image[area], decision.generation, started, feedback, cancelled
            )
        if opening is not None:
            self._cast_transport = decision.transport
            self.cast_latency, self.cast_source = self.cast_timing.estimate(opening)
        self.frame_metrics["aim"] = dict(latency=opening, adb=finished - started)
        return True

    @staticmethod
    def _sweep_frame(frames, decision):
        try:
            frame = frames.wait_update(decision.timestamp, 0)
        except RuntimeError as exc:
            raise InputNotStarted(*exc.args) from exc
        if frame is None or frame.generation != decision.generation:
            return None
        return frame

    def cast(self, point, at, cancelled, sample, area, marker):
        # Budget twice the last focus check. It runs before the deadline and
        # its duration is never added to the tap-to-display measurement.
        focus = getattr(self, "frame_metrics", {}).get("focus", 0)
        time.sleep(max(0, at - time.monotonic() - 2 * focus))
        start = time.monotonic()
        self._verify_input_focus()
        verified = time.monotonic()
        x, y = (str(n * 4) for n in point)
        try:
            frames, decision = self._guard_input_frame()
            if cancelled() or time.monotonic() - at > 0.012:
                return False
            # Use the remaining wait to correct the initial two-frame forecast.
            frame = self._sweep_frame(frames, decision)
            if frame is None:
                return False
            previous = sample(decision.image)
            latest = sample(frame.image)
            offset = cast_center(
                previous, latest, frame.timestamp - decision.timestamp, self.cast_latency
            )
            if offset is None:
                return False
            corrected = frame.timestamp + offset
            if corrected > at + 0.012:
                return False
            time.sleep(max(0, corrected - time.monotonic()))
            fresh = self._sweep_frame(frames, decision)
            if fresh is None:
                return False
            if fresh is not frame:
                latest = sample(fresh.image)
        except StaleFrame:
            return False
        elapsed = fresh.timestamp - decision.timestamp
        with frames.watch_region(area) as samples:
            try:
                frames.guard(decision)
            except StaleFrame:
                return False
            if cancelled() or time.monotonic() - min(at, corrected) > 0.012:
                return False
            stamps = frames.frame_timestamps()
            usual_focus = median(self.cast_timing.focus) if self.cast_timing.focus else focus
            age = time.monotonic() - fresh.timestamp
            skip = sweep_issue(stamps, age, max(focus, verified - start), usual_focus)
            ready = not skip and cast_on_target(
                previous, latest, elapsed, age, self.cast_latency
            )
            metrics = self.frame_metrics["cast"] = dict(
                latency=self.cast_latency,
                latency_source=self.cast_source,
                previous=previous,
                latest=latest,
                elapsed=elapsed,
                age=age,
                ready=ready,
                focus=verified - start,
                usual_focus=usual_focus,
                skip=skip,
                correction=corrected - at,
            )
            if not ready:
                return False
            started, finished = self._send_input("tap", x, y)
            metrics.update(late=started - corrected, adb=finished - started)
            direction = 1 if latest["needle"] > previous["needle"] else -1
            self._watch_stop(
                samples, decision.generation, started, direction, marker, cancelled, metrics
            )
        return True

    def _watch_stop(self, samples, generation, started, direction, marker, cancelled, metrics):
        # A tap is already on its way. Missing feedback must never cause a retry.
        trace = []
        metrics.update(stop_trace=trace, stop_latency=None, stop_source=None)
        # Reuse the normal post-tap wait. Do not delay the first grade check.
        deadline = min(self.after_input, started + MAX_CAST_LATENCY)
        while not cancelled():
            try:
                stamp, stream, crop = samples.get(timeout=max(0, deadline - time.monotonic()))
            except Empty:
                break
            if stream != generation:
                metrics["stop_rejected"] = "stream_change"
                return
            if stamp <= started:
                continue
            if stamp > deadline:
                break
            try:
                position = marker(crop)
            except cv2.error:
                metrics["stop_rejected"] = "tracking"
                return
            trace.append((stamp - started, position))
            if position == "hidden" and len(trace) >= 2 and trace[-2][1] == "hidden":
                break
        if cancelled():
            metrics["stop_rejected"] = "cancelled"
            return
        if self.source is None or self.source.frames.generation != generation:
            metrics["stop_rejected"] = "stream_change"
            return
        stop = needle_stop(trace, direction)
        if stop is None:
            metrics["stop_rejected"] = "unconfirmed"
            return
        self.cast_timing.observe(stop)
        metrics.update(
            stop_latency=stop.latency, stop_position=stop.position, stop_source=stop.source
        )

    def send_input(self, *args, cancelled=None):
        self._verify_input_focus()
        if self.mode != "adb":
            try:
                self._guard_input_frame()
            except StaleFrame:
                if cancelled is None:
                    raise
                return False
        if cancelled is not None and cancelled():
            return False
        self._send_input(*args)
        return True

    def _send_input(self, *args):
        started = time.monotonic()
        self.adb("shell", "input", *args)
        finished = time.monotonic()
        self.before_input = self.last
        self.after_input = finished + 0.15
        self.last = None
        return started, finished

    def gesture(self, start, end, duration):
        """Manual viewer coordinates already use native display pixels."""
        if end is None:
            self.adb("shell", "input", "tap", str(start.x), str(start.y))
        else:
            self.adb(
                "shell",
                "input",
                "swipe",
                str(start.x),
                str(start.y),
                str(end.x),
                str(end.y),
                str(duration),
            )

    def tap(self, point, hold, *, cancelled=None):
        if hold:  # Existing callers may request the legacy long roll.
            return self.hold(point, 1250, cancelled=cancelled)
        x, y = [str(n * 4) for n in point]
        return self.send_input("tap", x, y, cancelled=cancelled)

    def hold(self, point, duration_ms, *, cancelled):
        x, y = [str(n * 4) for n in point]
        return self.send_input("swipe", x, y, x, y, str(duration_ms), cancelled=cancelled)

    def reel(self, point, rates, sample, cancelled):
        """Keep a single touch down while fresh video confirms safe tension."""
        self._verify_input_focus()
        try:
            frames, decision = self._guard_input_frame()
        except StaleFrame:
            return None
        if cancelled():
            # None means no touch was sent. An empty list means no samples after DOWN.
            return None
        generation = decision.generation
        x, y = (int(n * 4) for n in point)
        # Run both events in the same Android shell. EOF, newline or the
        # on-device timeout releases the finger even if capture stops.
        command = (
            f"input motionevent DOWN {x} {y} && "
            f"{{ read -t 16 reply; input motionevent UP {x} {y}; }}"
        )
        args = [self.executable, "-s", self.serial, "shell", "-T", command]
        start = time.monotonic()
        process = subprocess.Popen(args, stdin=subprocess.PIPE)
        try:
            metrics = {}
            samples = self._watch_line(
                frames, generation, start, rates, sample, cancelled, metrics
            )
            if hasattr(self, "frame_metrics"):
                self.frame_metrics["reel"] = metrics
        finally:
            try:
                process.communicate(input=b"up\n", timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            self.before_input = self.last
            self.after_input = time.monotonic() + 0.05
            self.last = None
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, args)
        return samples

    @staticmethod
    def _watch_line(
        frames: FrameBuffer, generation, start, rates, sample, cancelled, metrics=None
    ):
        samples = []
        after = start
        skipped = 0
        reason = "cancel_or_timeout"
        while time.monotonic() - start < 15 and not cancelled():
            frame = frames.wait_update(after, 0.16)
            if frame is None or time.monotonic() - frame.timestamp > 0.15:
                reason = "stale"
                break
            if frame.generation != generation:
                # Never reuse the overwritten image or start a new gesture from it.
                # Require a fresh gauge on the same stream within the release margin.
                if time.monotonic() - after > 0.075 or not frames.only_overwrites_since(
                    generation, frame
                ):
                    reason = "stream_gap"
                    break
                skipped += frame.generation - generation
                generation = frame.generation
            after = frame.timestamp
            color, tension = sample(frame.image)
            samples.append((after, color, tension))
            if release_line(color, tension, rates, latency=0.13 + time.monotonic() - after):
                reason = "tension" if color and tension is not None else "tracking"
                break
        if metrics is not None:
            metrics.update(overwrites=skipped, reason=reason)
        return samples

    def scroll_chapters(self, direction, *, cancelled=None):
        start, end = {"earlier": (250, 555), "later": (555, 250)}[direction]
        return self.send_input(
            "swipe", "264", str(start * 4), "264", str(end * 4), "600", cancelled=cancelled
        )

    def scroll_stats(self, *, cancelled):
        return self.send_input(
            "swipe", "700", "1950", "700", "1190", "850", cancelled=cancelled
        )
