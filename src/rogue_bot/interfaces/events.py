"""One shared snapshot for the dashboard's read-only event streams."""

import asyncio
import json
import time

from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool

from rogue_bot.adapters.storage.history import HistoryCache

SAMPLE_SECONDS = 0.25
HEARTBEAT_SECONDS = 10


def visible_state(data):
    # The panel only displays decisions and fishing grades in the 200-row window.
    data.pop("frame", None)
    data["history"] = [row for row in data["history"] if row[2] or row[1].get("grade")]
    return data


def changed(before, after):
    # Ordinary frames and the passage of time alone do not require a redraw.
    def key(data):
        progress = data.get("progress")
        if progress and not progress.get("warning"):
            progress = progress["state"]
        return {**data, "cursor": None, "progress": progress}

    return before is None or key(before) != key(after)


class StateFeed:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.cache = HistoryCache()
        self.lock = asyncio.Lock()
        self.latest = None
        self.version = 0
        self.next_sample = 0

    async def sample(self):
        async with self.lock:
            if time.monotonic() >= self.next_sample:
                data = visible_state(await run_in_threadpool(self.snapshot, self.cache))
                if changed(self.latest, data):
                    self.version += 1
                self.latest = data
                self.next_sample = time.monotonic() + SAMPLE_SECONDS
            return self.version, self.latest

    async def stream(self):
        # Each connection begins with a complete snapshot, even after a restart
        # or missed events. A slow reader skips directly to the latest version.
        previous = None
        version = None
        heartbeat = 0
        while True:
            current, data = await self.sample()
            if current != version:
                payload = data.copy()
                if (
                    previous is not None
                    and previous["run"] == data["run"]
                    and previous["history"] == data["history"]
                ):
                    del payload["history"]
                body = json.dumps(
                    jsonable_encoder(payload), ensure_ascii=False, separators=(",", ":")
                )
                yield f"id: {current}\ndata: {body}\n\n"
                previous, version = data, current
                heartbeat = time.monotonic() + HEARTBEAT_SECONDS
            elif time.monotonic() >= heartbeat:
                yield "event: ping\ndata: {}\n\n"
                heartbeat = time.monotonic() + HEARTBEAT_SECONDS
            await asyncio.sleep(max(0, self.next_sample - time.monotonic()))
