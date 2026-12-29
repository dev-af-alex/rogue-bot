"""Keep large journal scans and JSON encoding off the video capture interpreter."""

import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from threading import Lock

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response

from rogue_bot.application.analytics import AnalyticsCache, aggregate

_cache = AnalyticsCache()


def _reports(root):
    views = _cache.reports(root)
    default = views[""]
    payloads = {key: JSONResponse(view).body for key, view in views.items()}
    bundle = JSONResponse(views).body
    empty = aggregate([], default["series"], default["chapters"], default["skipped"])
    return bundle, payloads, JSONResponse(empty).body


class AnalyticsWorker:
    def __init__(self):
        self.lock = Lock()
        self.pool = None
        self.snapshot = None
        self.revision = None
        self.updated = ""

    def close(self):
        with self.lock:
            if self.pool is not None:
                self.pool.shutdown(cancel_futures=True)
                self.pool = None
                self.snapshot = None

    def response(self, root, run, revision, *, views=False):
        # Spawn lazily. Never fork a running capture thread or inherit its locks.
        with self.lock:
            if self.pool is None:
                self.pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
            try:
                if self.snapshot is None or self.revision != revision:
                    self.snapshot = self.pool.submit(_reports, root).result()
                    self.revision = revision
                    self.updated = str(int(time.time() * 1000))
                bundle, payloads, empty = self.snapshot
                payload = bundle if views else payloads.get(run, empty)
                updated = self.updated
            except BrokenProcessPool as exc:
                self.pool.shutdown(cancel_futures=True)
                self.pool = None
                raise HTTPException(503) from exc
        return Response(
            payload,
            media_type="application/json",
            headers={"X-Analytics-Updated": updated, "Cache-Control": "no-store"},
        )
