"""Encode H.264 and frame identifiers for a local viewer."""

import logging
import os
import struct
import sys
import time
from dataclasses import replace
from fractions import Fraction

import av

log = logging.getLogger(__name__)


def stream_fps():
    return 30 if sys.platform == "win32" else 20


def encoder(name):
    codec = av.CodecContext.create(name, "w")
    codec.width, codec.height = 1272, 2772
    codec.pix_fmt = "yuv420p"
    codec.time_base = Fraction(1, stream_fps())
    codec.thread_count = 2
    if name == "h264_nvenc":
        codec.options = dict(
            preset="p2", tune="ull", rc="constqp", qp="23", bf="0", g="20", zerolatency="1"
        )
    else:
        codec.options = dict(preset="ultrafast", tune="zerolatency", crf="23", g="20")
    codec.open()
    return codec


def emulator_packets(frames, view=None):
    """Encode only while watched. Never make recognition wait for the viewer."""
    hardware = os.getenv("ROGUE_NVENC") == "1"
    codec = None
    after = time.monotonic()
    fps = stream_fps()
    last_slot = None
    pending = {}
    pts = 0
    while True:
        frame = frames.read(after)
        after = frame.timestamp
        # Use fixed time slots. Spacing from the last accepted frame halves
        # the output rate when the source runs just above the limit.
        slot = int(after * fps)
        if view and slot == last_slot:
            continue
        last_slot = slot
        image = av.VideoFrame.from_ndarray(frame.image, format="bgr24")
        image.pts = pts
        if view:
            if len(pending) >= 24:
                raise RuntimeError("Video encoder stalled")
            pending[pts] = replace(frame, image=None)
        pts += 1
        try:
            if codec is None:
                codec = encoder("h264_nvenc" if hardware else "libx264")
            packets = codec.encode(image)
        except av.FFmpegError, ValueError, OSError:
            if not hardware:
                raise
            log.warning("NVENC unavailable, switching live view to libx264", exc_info=True)
            hardware = False
            codec = encoder("libx264")
            packets = codec.encode(image)
        for packet in packets:
            prefix = b""
            if view:
                view.encoder = "NVENC" if hardware else "x264"
                # Hardware encoders can emit an earlier frame on a later call.
                shown = pending.pop(packet.pts, None)
                if shown is None:
                    raise RuntimeError("Unknown presentation timestamp")
                view.sent(shown)
                prefix = struct.pack(">I", shown.sequence)
            header = (packet.size + len(prefix)) | (0x80000000 if packet.is_keyframe else 0)
            yield struct.pack(">I", header) + prefix + bytes(packet)
