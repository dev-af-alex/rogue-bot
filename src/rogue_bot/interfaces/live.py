"""Serialize one HTTP viewer and release the stream on disconnect."""

import asyncio
import logging
from contextlib import ExitStack
from queue import Empty

import anyio
from fastapi.responses import StreamingResponse

from rogue_bot.adapters.device import capture
from rogue_bot.adapters.device.scrcpy import adb, adb_executable
from rogue_bot.adapters.device.video import emulator_packets
from rogue_bot.adapters.device.video import encoder as encoder
from rogue_bot.application.manual import View
from rogue_bot.bootstrap.config import defaults

viewer = asyncio.Lock()
log = logging.getLogger(__name__)


async def stream(control=None, view=None):
    async with viewer:
        mode = defaults().capture
        client = None if mode.startswith("grpc") else capture.Viewer()
        resources = ExitStack()
        try:
            serial = await adb(adb_executable() or "adb", "get-serialno")
            source = resources.enter_context(
                capture.subscription(serial, client, mode=mode if client is None else "scrcpy")
            )
            if client is None:
                if view:
                    view.source = source
                    resources.callback(control.detach, view)
                    await anyio.to_thread.run_sync(control.attach, view)
                    packets = emulator_packets(source.frames, view)
                else:
                    packets = emulator_packets(source.frames)
                while source.running:
                    yield await anyio.to_thread.run_sync(next, packets, abandon_on_cancel=True)
                return
            while source.running:
                try:
                    yield await anyio.to_thread.run_sync(client.queue.get, True, 0.25)
                except Empty:
                    continue
        except OSError, RuntimeError:
            log.warning("Video stream ended", exc_info=True)
        finally:
            # Release the source even when detaching the manual viewer fails.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(resources.close)


def response(control):
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    view = View() if defaults().capture.startswith("grpc") else None
    if view:
        headers["X-Rogue-View"] = view.token
    return StreamingResponse(
        stream(control, view), media_type="application/octet-stream", headers=headers
    )
