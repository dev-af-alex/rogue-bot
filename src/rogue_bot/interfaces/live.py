import asyncio
import logging

import anyio
from fastapi.responses import StreamingResponse

from rogue_bot.adapters.device.scrcpy import adb, adb_executable

viewer = asyncio.Lock()
log = logging.getLogger(__name__)


async def stream():
    from queue import Empty

    from rogue_bot.adapters.device import capture

    async with viewer:
        client = capture.Viewer()
        source = None
        try:
            serial = await adb(adb_executable() or "adb", "get-serialno")
            source = capture.acquire(serial, client)
            while source.running:
                try:
                    yield await anyio.to_thread.run_sync(client.queue.get, True, 0.25)
                except Empty:
                    continue
        except OSError, RuntimeError:
            log.warning("scrcpy stream ended", exc_info=True)
        finally:
            if source:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(capture.release, source, client)


def response():
    return StreamingResponse(
        stream(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
