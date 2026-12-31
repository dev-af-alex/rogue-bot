"""One device-bound video producer shared by the dashboard and the bot."""

import asyncio
import logging
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from queue import Full, Queue
from threading import Condition, Lock, Thread

import av
import cv2
import numpy as np

from rogue_bot.adapters.device import scrcpy
from rogue_bot.application.device_errors import TransportInterrupted
from rogue_bot.bootstrap.messages import Message, error_message

log = logging.getLogger(__name__)
MAX_AGE = 0.35


@dataclass(frozen=True)
class VideoFrame:
    image: np.ndarray
    sequence: int
    timestamp: float
    generation: int
    transport: str | None = None


def game_image(frame):
    # scrcpy rounds the major axis down to a multiple of eight.
    if frame.width != 1272 or frame.height not in (2768, 2772):
        raise RuntimeError(Message("frame_size", width=frame.width, height=frame.height))
    image = frame.to_ndarray(format="bgr24")
    if frame.height != 2772:
        image = cv2.resize(image, (1272, 2772), interpolation=cv2.INTER_LANCZOS4)
    return image


class StaleFrame(RuntimeError):
    """The decision expired before input was sent."""


class FrameBuffer:
    def __init__(self, transport=None):
        self.transport = transport
        self.overwrites = 0
        self.fallbacks = 0
        self.changed = Condition()
        self.latest = None
        self.samples = deque(maxlen=240)
        self.sequence = 0
        self.generation = 0
        self.last_stream_reset = 0
        self.error = None
        self.error_type = RuntimeError
        self._regions = []

    @contextmanager
    def watch_region(self, area):
        """Keep small timestamped crops while a synchronous input is in flight."""
        queue = Queue(maxsize=32)
        with self.changed:
            self._regions.append((area, queue))
        try:
            yield queue
        finally:
            with self.changed:
                self._regions.remove((area, queue))

    def set_transport(self, transport):
        with self.changed:
            if self.transport == "grpc-mmap" and transport == "grpc-rgb":
                self.fallbacks += 1
            self.transport = transport

    def reset(self, error=None, *, error_type=RuntimeError, overwritten=False):
        with self.changed:
            self.latest = None
            self.generation += 1
            if overwritten:
                # The stream continues. Keep timestamps for FPS, never the old decision.
                self.overwrites += 1
            else:
                self.samples.clear()
                self.last_stream_reset = self.generation
            self.error = error
            self.error_type = error_type
            self.changed.notify_all()

    def publish(self, image, timestamp):
        with self.changed:
            self.samples.append(timestamp)
            self.sequence += 1
            self.latest = VideoFrame(
                image, self.sequence, timestamp, self.generation, self.transport
            )
            for area, queue in self._regions:
                try:
                    queue.put_nowait((timestamp, self.generation, image[area].copy()))
                except Full:
                    # Preserve the earliest responses. Never stall the video producer.
                    pass
            self.changed.notify_all()

    def frame_timestamps(self):
        with self.changed:
            return tuple(self.samples)

    def diagnostics(self):
        with self.changed:
            if not self.latest:
                return None
            now = time.monotonic()
            return dict(
                transport=self.transport,
                resets=self.generation,
                overwrites=self.overwrites,
                fallbacks=self.fallbacks,
                fps=sum(ts > now - 1 for ts in self.samples),
                ms=max(0, round((now - self.latest.timestamp) * 1000)),
            )

    def read(self, after, timeout=12):
        with self.changed:

            def ready():
                return self.error or (
                    self.latest is not None
                    and self.latest.timestamp > max(after, time.monotonic() - MAX_AGE)
                )

            if not self.changed.wait_for(ready, timeout):
                raise TransportInterrupted(Message("no_frame"))
            if self.error:
                raise self.error_type(self.error)
            return self.latest

    def wait_update(self, after, timeout):
        """A wakeup hint only. Phone.frame still requires a fresh, verified frame."""
        with self.changed:
            if not self.changed.wait_for(
                lambda: self.error or (self.latest and self.latest.timestamp > after),
                timeout,
            ):
                return None
            if self.error:
                raise self.error_type(self.error)
            return self.latest

    def only_overwrites_since(self, generation, frame):
        """A new intact MMAP frame can continue observation of an existing hold."""
        with self.changed:
            return (
                self.transport == frame.transport == "grpc-mmap"
                and self.last_stream_reset <= generation < frame.generation == self.generation
                and not self.error
            )

    def guard(self, decision):
        with self.changed:
            now = time.monotonic()
            if (
                not decision
                or not self.latest
                or decision.generation != self.generation
                or now - self.latest.timestamp > MAX_AGE
                or now - decision.timestamp > 2
            ):
                raise StaleFrame(Message("stale_frame"))


class Viewer:
    """Never block the decoder on a slow client. Resume at the next IDR."""

    def __init__(self):
        self.queue = Queue(maxsize=12)
        self.wait_key = True

    def send(self, packet):
        if self.wait_key and not packet[0] & 128:
            return
        try:
            self.queue.put_nowait(packet)
            self.wait_key = False
        except Full:
            self.wait_key = True


class Decoder:
    def __init__(self, frames):
        self.frames = frames
        self.codec = av.CodecContext.create("h264", "r")
        self.codec.thread_type = "SLICE"
        self.codec.thread_count = 2
        self.offset = float("inf")

    def push(self, pts, packet, publish):
        # Estimate the device-to-host clock offset from the shortest observed
        # transport delay. Backlogged packets retain their original age.
        self.offset = min(self.offset, time.monotonic() - pts)
        data = av.Packet(packet[4:])
        data.pts = round(pts * 1_000_000)
        for frame in self.codec.decode(data):
            if publish and frame.pts is not None:
                self.frames.publish(game_image(frame), frame.pts / 1_000_000 + self.offset)


class Source:
    def __init__(self, serial, mode="scrcpy"):
        self.serial = serial
        self.mode = mode
        self.frames = FrameBuffer(mode)
        self.viewer = None
        self.readers = 0
        self.running = True
        self.connection = None
        self.channel = None
        self.thread = Thread(target=self.run, name=mode, daemon=True)

    def stop(self):
        self.running = False
        try:
            if self.channel is not None:
                self.channel.close()
            connection = self.connection
            if connection:
                loop, writer = connection
                try:
                    loop.call_soon_threadsafe(writer.close)
                except RuntimeError:
                    pass  # The worker already closed its loop.
        finally:
            self.thread.join(timeout=4)

    def run(self):
        try:
            if self.mode == "scrcpy":
                asyncio.run(self.produce())
            else:
                from rogue_bot.adapters.device import emulator

                emulator.produce(self)
        except Exception as exc:
            if self.running:
                log.exception("%s unavailable", self.mode)
                key = "scrcpy_error" if self.mode == "scrcpy" else "grpc_error"
                # Keep the diagnostic localizable and the transport category separate.
                interrupted = self.mode != "scrcpy" and isinstance(exc, TransportInterrupted)
                self.frames.reset(
                    Message(key, error=error_message(exc)),
                    error_type=TransportInterrupted if interrupted else RuntimeError,
                )
        finally:
            self.running = False

    async def produce(self):
        path = scrcpy.server_path()
        failures = 0
        while self.running:
            try:
                decoder = Decoder(self.frames)
                async with scrcpy.session(path, self.serial) as connection:
                    self.connection = asyncio.get_running_loop(), connection.writer
                    try:
                        if not self.running:
                            return
                        async for pts, packet in scrcpy.timed_packets(connection.reader):
                            if not self.running:
                                return
                            viewer = self.viewer
                            if viewer:
                                viewer.send(packet)
                            decoder.push(pts, packet, self.readers > 0)
                            failures = 0
                    finally:
                        self.connection = None
                        self.frames.reset()
            except (OSError, EOFError, ValueError, av.FFmpegError) as exc:
                if not self.running:
                    return
                failures += 1
                if failures >= 3:
                    raise TransportInterrupted(Message("stream_lost")) from exc
                log.warning("Reconnecting scrcpy: %s", exc)
                await asyncio.sleep(0.5)


_lock = Lock()
_source = None


def diagnostics(serial):
    with _lock:
        if _source and _source.serial == serial and _source.running:
            return _source.frames.diagnostics()
    return None


def acquire(serial, viewer=None, *, mode="scrcpy"):
    global _source
    with _lock:
        source = _source or Source(serial, mode)
        if source.serial != serial or source.mode != mode:
            raise RuntimeError(Message("stream_device"))
        if viewer:
            if source.viewer is not None:
                raise RuntimeError(Message("stream_busy"))
            source.viewer = viewer
        else:
            source.readers += 1
        if _source is None:
            source.thread.start()
            _source = source
        return source


@contextmanager
def subscription(serial, viewer=None, *, mode="scrcpy"):
    """Release the exact source borrowed even after a concurrent retirement."""
    source = acquire(serial, viewer, mode=mode)
    try:
        yield source
    finally:
        release(source, viewer)


def retire(source):
    global _source
    with _lock:
        if source is _source:
            _source = None
            try:
                source.stop()
            finally:
                source.frames.reset(Message("stream_lost"), error_type=TransportInterrupted)


def release(source, viewer=None):
    global _source
    with _lock:
        if viewer:
            if source.viewer is not viewer:
                return
            source.viewer = None
        else:
            source.readers -= 1
            if not source.readers:
                source.frames.reset()
        if not source.readers and not source.viewer and source is _source:
            _source = None
            source.stop()
