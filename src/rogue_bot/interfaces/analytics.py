"""Keep large journal scans and JSON encoding off the video capture interpreter."""

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from threading import Lock

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from rogue_bot.application.analytics import AnalyticsCache

_cache = AnalyticsCache()


def _report(root, run):
    return JSONResponse(jsonable_encoder(_cache.summarize(root, run))).body


class AnalyticsWorker:
    def __init__(self):
        self.lock = Lock()
        self.pool = None

    def close(self):
        with self.lock:
            if self.pool is not None:
                self.pool.shutdown(cancel_futures=True)
                self.pool = None

    def response(self, root, run):
        # Spawn lazily. Never fork a running capture thread or inherit its locks.
        with self.lock:
            if self.pool is None:
                self.pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
            try:
                payload = self.pool.submit(_report, root, run).result()
            except BrokenProcessPool as exc:
                self.pool.shutdown(cancel_futures=True)
                self.pool = None
                raise HTTPException(503) from exc
        return Response(payload, media_type="application/json")
