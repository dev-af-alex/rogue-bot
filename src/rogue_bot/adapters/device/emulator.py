"""Authenticated local Android Emulator screenshot stream. Time Attack uses a separate touch channel."""

import logging
import mmap
import os
import re
import secrets
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path

import cv2
import grpc
import numpy as np

from rogue_bot.adapters.device.screenshot_pb2 import Image, ImageFormat, ImageTransport
from rogue_bot.application.device_errors import TransportInterrupted
from rogue_bot.bootstrap.messages import Message
from rogue_bot.bootstrap.portable import adb_executable

log = logging.getLogger(__name__)
WIDTH, HEIGHT = 1272, 2772
MAX_OVERWRITES = 6
OVERWRITE_WINDOW = 0.25
RPC = "/android.emulation.control.EmulatorController/streamScreenshot"


def discovery_dir():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "Temp/avd/running"
    return Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".android") / "avd/running"


def verify_display_size(serial):
    # Explicit screenshot dimensions allow scaling. Input coordinates require native pixels.
    output = subprocess.check_output(
        [adb_executable() or "adb", "-s", serial, "shell", "wm", "size"],
        text=True,
        timeout=5,
    )
    sizes = re.findall(r"^(?:Physical|Override) size: (\d+)x(\d+)$", output, re.MULTILINE)
    if not sizes:
        raise RuntimeError(Message("grpc_device"))
    for width, height in sizes:
        if (int(width), int(height)) != (WIDTH, HEIGHT):
            raise RuntimeError(Message("frame_size", width=int(width), height=int(height)))


def endpoint(serial, *, check_size=False):
    match = re.fullmatch(r"emulator-(\d+)", serial)
    if not match:
        raise RuntimeError(Message("grpc_device"))
    port = match[1]
    result = subprocess.check_output(
        [adb_executable() or "adb", "-s", serial, "emu", "avd", "name"],
        text=True,
        timeout=5,
    )
    name = result.splitlines()[0].strip() if result else ""
    if os.getenv("ROGUE_MANAGED_AVD") == "1":
        from rogue_bot.adapters.device.managed import AVD, SERIAL

        if name != AVD or serial != SERIAL:
            raise RuntimeError(Message("grpc_device"))
    matches = []
    for path in discovery_dir().glob("pid_*.ini"):
        try:
            if path.is_symlink() or (os.name == "posix" and path.stat().st_uid != os.getuid()):
                continue
            settings = dict(
                line.split("=", 1)
                for line in path.read_text(encoding="utf-8").splitlines()
                if "=" in line
            )
            if (
                not name
                or settings.get("avd.name") != name
                or settings.get("port.serial") != port
                or settings.get("port.adb") != str(int(port) + 1)
            ):
                continue
            grpc_port = int(settings["grpc.port"])
            token = settings["grpc.token"]
            if re.fullmatch(r"[!-~]+", token) and 0 < grpc_port <= 65535:
                matches.append((grpc_port, token))
        except KeyError, ValueError, OSError:
            continue
    if len(matches) != 1:
        raise RuntimeError(Message("grpc_device"))
    if check_size:
        verify_display_size(serial)
    return matches[0]


class SharedMemoryError(Exception):
    """Retry over the same authenticated channel without a shared buffer."""


class FrameOverwritten(SharedMemoryError):
    """The producer started writing another frame during the copy."""


@contextmanager
def shared_buffer():
    size = WIDTH * HEIGHT * 4
    try:
        with ExitStack() as stack:
            if os.name == "nt":
                # Android Emulator's SharedMemory_win32.cpp prefixes non-file handles.
                handle = "rogue-" + secrets.token_hex(16)
                mapping = mmap.mmap(-1, size, tagname="SHM_" + handle)
            else:
                directory = stack.enter_context(
                    tempfile.TemporaryDirectory(prefix="rogue-frames-")
                )
                path = Path(directory) / "rgba"
                output = stack.enter_context(path.open("w+b"))
                output.truncate(size)
                handle = path.as_uri()
                mapping = mmap.mmap(output.fileno(), 0)
            buffer = stack.enter_context(mapping)
            request = ImageFormat(
                format=ImageFormat.RGBA8888,
                transport=ImageTransport(channel=ImageTransport.MMAP, handle=handle),
            )
            if os.name == "nt":
                # b/537802959: Emulator 37.1.11 caches a zero-sized region otherwise.
                request.width, request.height = WIDTH, HEIGHT
            yield request, buffer
    except OSError as exc:
        raise SharedMemoryError from exc


class SharedFrameReader:
    """Keep one private RGBA snapshot per stream. Only the BGR result escapes."""

    def __init__(self, buffer):
        self.buffer = buffer
        self.pixels = bytearray(WIDTH * HEIGHT * 4)
        self.target = memoryview(self.pixels)
        self.rgba = np.frombuffer(self.pixels, np.uint8).reshape(HEIGHT, WIDTH, 4)

    def read(self):
        # bytearray compares directly with the mapping via the buffer protocol.
        # Verify every byte before OpenCV releases the GIL, without a second copy.
        self.target[:] = self.buffer
        if self.pixels != self.buffer:
            raise FrameOverwritten
        # Some Windows builds return metadata but leave the mapping all zero.
        # A nonzero alpha proves it was written, even on a black display.
        if not self.pixels[3] and not self.rgba.any():
            raise SharedMemoryError
        return cv2.cvtColor(self.rgba, cv2.COLOR_RGBA2BGR)


def decode(message, reader):
    fmt = message.format
    if (fmt.width, fmt.height) != (WIDTH, HEIGHT):
        raise RuntimeError(Message("frame_size", width=fmt.width, height=fmt.height))
    if reader is None:
        payload = message.image
        if fmt.format != ImageFormat.RGB888 or len(payload) != WIDTH * HEIGHT * 3:
            raise RuntimeError(Message("grpc_invalid"))
        pixels = np.frombuffer(payload, np.uint8).reshape(HEIGHT, WIDTH, 3)
        return cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)
    if fmt.format != ImageFormat.RGBA8888 or message.image:
        raise SharedMemoryError
    return reader.read()


def receive(channel, token, frames, shared):
    stream = channel.unary_stream(
        RPC,
        request_serializer=ImageFormat.SerializeToString,
        response_deserializer=Image.FromString,
    )
    inline = nullcontext((ImageFormat(format=ImageFormat.RGB888), None))
    with shared_buffer() if shared else inline as (request, buffer):
        reader = SharedFrameReader(buffer) if buffer is not None else None
        call = stream(request, metadata=(("authorization", "Bearer " + token),))
        last_seq = None
        overwrites = 0
        try:
            for message in call:
                # The emulator timestamps frames before copying, in Unix microseconds.
                age = time.time() - message.timestamp_us / 1_000_000
                timestamp = time.monotonic() - age
                if (
                    age < 0
                    or not message.timestamp_us
                    or (last_seq is not None and message.seq <= last_seq)
                ):
                    raise RuntimeError(Message("grpc_invalid"))
                last_seq = message.seq
                try:
                    image = decode(message, reader)
                except FrameOverwritten:
                    # A brief scheduling delay can corrupt adjacent reads. Invalidate
                    # the old decision immediately and wait for a new message.
                    frames.reset(overwritten=True)
                    if not overwrites:
                        deadline = time.monotonic() + OVERWRITE_WINDOW
                        log.warning(
                            "Discarded overwritten emulator frame; waiting for a fresh one"
                        )
                    overwrites += 1
                    if overwrites >= MAX_OVERWRITES or time.monotonic() >= deadline:
                        raise
                    continue
                overwrites = 0
                frames.publish(image, timestamp)
        finally:
            call.cancel()
    raise TransportInterrupted(Message("stream_lost"))


def rpc_status(error: grpc.RpcError) -> grpc.StatusCode:
    # Not every RpcError is also a Call. Only trusted status names may reach logs.
    code = getattr(error, "code", None)
    status = code() if callable(code) else None
    return status if isinstance(status, grpc.StatusCode) else grpc.StatusCode.UNKNOWN


def produce(source):
    port, token = endpoint(source.serial, check_size=os.name == "nt" and source.mode == "grpc")
    with grpc.insecure_channel(
        f"127.0.0.1:{port}",
        options=[
            ("grpc.max_receive_message_length", 16 * 1024**2),
            ("grpc.enable_http_proxy", 0),
        ],
    ) as channel:
        source.channel = channel
        transports = (True, False) if source.mode == "grpc" else (False,)
        for shared in transports:
            if not source.running:
                return
            source.frames.set_transport("grpc-mmap" if shared else "grpc-rgb")
            try:
                return receive(channel, token, source.frames, shared)
            except grpc.RpcError as exc:
                status = rpc_status(exc)
                if not shared or status not in (
                    grpc.StatusCode.INVALID_ARGUMENT,
                    grpc.StatusCode.FAILED_PRECONDITION,
                    grpc.StatusCode.UNIMPLEMENTED,
                ):
                    # The server's error details can include authentication metadata.
                    if status in (
                        grpc.StatusCode.UNAVAILABLE,
                        grpc.StatusCode.CANCELLED,
                        grpc.StatusCode.DEADLINE_EXCEEDED,
                    ):
                        raise TransportInterrupted(status.name) from None
                    raise RuntimeError(status.name) from None
            except SharedMemoryError:
                pass
            source.frames.reset()
            log.warning(
                "Emulator shared memory unavailable or changed during read; using gRPC RGB"
            )
