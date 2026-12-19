"""Loopback-only monitor for the most recent bot session."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

app = FastAPI(docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def current():
    db = max(
        Path("runs").glob("*/run.db"),
        key=lambda path: max(
            file.stat().st_mtime_ns
            for file in path.parent.glob("run.db*")
            if file.is_file()
        ),
        default=None,
    )
    if db is None:
        raise HTTPException(404, "Нет забегов")
    return db.parent


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/state")
def state():
    folder = current()
    with closing(sqlite3.connect(f"file:{folder}/run.db?mode=ro", uri=True)) as db:
        stats = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='launches'").fetchone():
            launch = db.execute(
                "SELECT requested FROM launches ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            starts = db.execute(
                "SELECT count(*) FROM log WHERE action='home'"
            ).fetchone()[0]
            calls = db.execute("SELECT count(*) FROM calls").fetchone()[0]
            if launch:
                stats = dict(starts=starts, limit=launch[0], calls=calls)
        rows = db.execute(
            "SELECT time(ts,'unixepoch','localtime'),view,action FROM log ORDER BY ts DESC LIMIT 200"
        ).fetchall()
    return dict(
        run=folder.name,
        stats=stats,
        paused=(folder / "pause").exists(),
        frame=max(folder.glob("*.png"), default=Path("empty")).name,
        history=[(ts, json.loads(view), action) for ts, view, action in rows],
    )


@app.get("/frame")
def frame():
    latest = max(current().glob("*.png"), default=None)
    if not latest:
        raise HTTPException(404)
    return FileResponse(latest)


@app.post("/pause/{paused}")
def pause(paused: bool, request: Request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        raise HTTPException(403)
    flag = current() / "pause"
    if paused:
        flag.touch()
    else:
        flag.unlink(missing_ok=True)
    return {"paused": paused}
