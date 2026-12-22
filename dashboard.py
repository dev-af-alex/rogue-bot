"""Loopback launcher and monitor. Only a local, same-origin POST can start a series."""

import json
import sqlite3
import subprocess
import time
from contextlib import asynccontextmanager, closing
from dataclasses import asdict
from pathlib import Path
from threading import Lock, Thread

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

import live
from recording import Recorder, Retention
from bot import Run, log_failure
from modes import MODES, entry_screen
from phone import Phone
from portable import is_portable
from wizard import Wizard
from preflight import check_login, check_ocr


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: str
    frames: Retention = "context"
    context_seconds: int = Field(default=12, ge=1, le=60)
    join: bool = False
    local_only: bool = True
    runs: int = Field(default=1, ge=1, le=999)
    level: int = Field(default=82, ge=1, le=999)

    @field_validator("mode")
    @classmethod
    def known_mode(cls, value):
        if value not in MODES:
            raise ValueError("Invalid mode")
        return value


def check_phone(phone, level):
    view = entry_screen(phone.frame(), level)
    if not view:
        raise RuntimeError(
            "Открой Adventure или Star Challenge в английской версии игры."
        )
    return view


def validate_origin(request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        raise HTTPException(403)


class Controller:
    def __init__(self, root):
        self.root = root
        self.wizard = Wizard(root.parent) if is_portable() else None
        self.lock = Lock()
        self.folder = None
        self.status = "idle"
        self.error = None
        self.options = None
        self.recorder = None

    @property
    def active(self):
        return self.status in {"checking", "running", "stopping"}

    def start(self, options, *, resume_id=None, local_only=True, frames=None, context_seconds=None):
        with self.lock:
            if self.active:
                raise HTTPException(409, "Серия уже запущена.")
            if self.wizard:
                status = self.wizard.snapshot()
                if status["busy"] or not status["ready"] or not status["completed"]:
                    raise HTTPException(409, "Заверши настройку программы.")
            if resume_id is not None:
                folder = self.folder or latest_folder()
                if not folder or folder.name != resume_id or not (options := saved_options(folder)):
                    raise HTTPException(409, "Нет незавершённого забега.")
                options.local_only = local_only
                if frames is not None:
                    options.frames = frames
                if context_seconds is not None:
                    options.context_seconds = context_seconds
            else:
                folder = self.root / (
                    time.strftime("%Y%m%d-%H%M%S") + "-" + str(time.time_ns() % 1000000)
                )
                folder.mkdir(parents=True)
            (folder / "recording.json").write_text(
                options.model_dump_json(include={"frames", "context_seconds"}), encoding="utf-8"
            )
            self.folder = folder
            self.status = "checking"
            self.error = None
            self.options = options
            Thread(target=self._worker, args=(folder, options),
                   kwargs={"resume": resume_id is not None}, daemon=True).start()

    def _worker(self, folder, options, *, resume=False):
        run = phone = None
        error = None
        try:
            if not options.local_only:
                check_login()
            check_ocr()
            phone = Phone()
            if not resume and not options.join:
                check_phone(phone, options.level)
            with self.lock:
                if self.status == "stopping":
                    return
                self.status = "running"
            self.recorder = Recorder(options.frames, options.context_seconds)
            run = Run(
                folder,
                not options.local_only,
                options.runs,
                mode=options.mode,
                level=options.level,
                phone=phone,
                join=options.join and not resume,
                recorder=self.recorder,
            )
            if resume:
                menu = entry_screen(phone.frame(), options.level)
                if run.series.phase == "playing" and menu:
                    raise RuntimeError("Открой прерванный забег на телефоне.")
                if run.series.phase == "returning" and not menu:
                    raise RuntimeError("Открой меню после завершённого забега.")
                with self.lock:
                    if self.status == "stopping":
                        return
                    for flag in ("stop", "pause"):
                        (folder / flag).unlink(missing_ok=True)
            run.play()
        except Exception as exc:
            log_failure(folder, "play" if run else "startup", exc)
            if isinstance(exc, subprocess.SubprocessError):
                error = "Проверь подключение ADB, разрешение на телефоне и вход в Codex."
            elif isinstance(exc, FileNotFoundError):
                error = "Не найдены Codex CLI, Tesseract или ADB. Проверь установку."
            elif isinstance(exc, (RuntimeError, ValueError)):
                error = str(exc)
            else:
                error = f"Серия прервана ({type(exc).__name__}). Проверь errors.log."
        finally:
            if run:
                run.close()
            if phone:
                phone.close()
            with self.lock:
                self.recorder = None
                self.error = error
                self.status = (
                    "error"
                    if error
                    else ("stopped" if self.status == "stopping" else "done")
                )

    def stop(self):
        with self.lock:
            if self.active:
                (self.folder / "stop").touch()
                self.status = "stopping"

    def pause(self, paused):
        with self.lock:
            if self.status != "running":
                raise HTTPException(409, "Нет активного забега.")
            flag = self.folder / "pause"
            if paused:
                flag.touch()
            else:
                flag.unlink(missing_ok=True)

    def snapshot(self):
        with self.lock:
            return (
                dict(
                    progress=self.recorder.snapshot() if self.recorder and self.status == "running" else None,
                    status=self.status,
                    error=self.error,
                    active=self.active,
                    options=self.options,
                    paused=bool(self.folder and (self.folder / "pause").exists()),
                ),
                self.folder,
            )


control = Controller(Path("runs"))


@asynccontextmanager
async def lifespan(app):
    if control.wizard:
        control.wizard.begin("check")
    yield
    control.stop()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def latest_folder():
    latest = max(
        Path("runs").glob("*/run.db"), key=lambda p: p.stat().st_mtime_ns, default=None
    )
    return latest.parent if latest else None


def saved_options(folder):
    uri = (folder / "run.db").resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("""
                SELECT mode,level,requested,EXISTS(SELECT 1 FROM log WHERE action='join')
                FROM settings CROSS JOIN launches
                WHERE (SELECT action FROM log WHERE action IN
                    ('home','join','victory','defeat','done') ORDER BY rowid DESC LIMIT 1)
                    IN ('join','home','victory','defeat')
                ORDER BY launches.ts DESC LIMIT 1
            """).fetchone()
            if row:
                options = Options(mode=row[0], level=row[1], runs=row[2], join=bool(row[3]))
                config = folder / "recording.json"
                try:
                    settings = json.loads(config.read_text(encoding="utf-8"))
                    options = Options(**{**options.model_dump(), "frames": settings["frames"],
                                         "context_seconds": settings["context_seconds"]})
                except (KeyError, TypeError, OSError, ValueError):
                    pass
                return options
    except (sqlite3.Error, ValueError):
        return None


@app.get("/")
def index():
    return FileResponse(
        Path(__file__).with_name("index.html"),
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


@app.get("/modes")
def modes():
    return {name: asdict(mode) for name, mode in MODES.items()}


@app.get("/analytics")
def analytics(run: str = ""):
    from run_analytics import summarize

    # Windows launcher stores its journals in LocalAppData, CLI uses the checkout.
    extra = None if is_portable() else Path(__file__).with_name("runs")
    return summarize(control.root, run, extra=extra)


@app.get("/state")
def state():
    data, folder = control.snapshot()
    data["can_join"] = True
    folder = folder or latest_folder()
    data.update(history=[], frame=None, stats=None, run=folder.name if folder else None)
    if not folder or not (folder / "run.db").exists():
        return data
    if not data["active"]:
        data["saved"] = saved_options(folder)
    uri = (folder / "run.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        tables = {
            name
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if {"launches", "calls", "log"} <= tables:
            launch = db.execute(
                "SELECT requested FROM launches ORDER BY ts DESC LIMIT 1"
            ).fetchone()
            starts = db.execute(
                "SELECT count(*) FROM log WHERE action IN ('home','join')"
            ).fetchone()[0]
            calls = db.execute("SELECT count(*) FROM calls").fetchone()[0]
            if launch:
                data["stats"] = dict(starts=starts, limit=launch[0], calls=calls)
        if "log" in tables:
            rows = db.execute(
                "SELECT time(ts,'unixepoch','localtime'),view,action,frame FROM log ORDER BY ts DESC LIMIT 200"
            ).fetchall()
            data["history"] = [
                (ts, json.loads(view), action) for ts, view, action, _ in rows
            ]
            data["frame"] = rows[0][3] if rows else None
    return data


@app.post("/live")
async def video(request: Request):
    validate_origin(request)
    if live.viewer.locked():
        raise HTTPException(409, "Трансляция уже открыта в другой вкладке.")
    return live.response()


@app.post("/start")
def start(options: Options, request: Request):
    validate_origin(request)
    control.start(options)
    return {"ok": True}


@app.post("/resume/{run_id}")
def resume(
    run_id: str, request: Request, local_only: bool = True,
    frames: Retention | None = None,
    context_seconds: int | None = Query(None, ge=1, le=60),
):
    validate_origin(request)
    control.start(None, resume_id=run_id, local_only=local_only,
                  frames=frames, context_seconds=context_seconds)
    return {"ok": True}


@app.post("/pause/{paused}")
def pause(paused: bool, request: Request):
    validate_origin(request)
    control.pause(paused)
    return {"paused": paused}


@app.post("/stop")
def stop(request: Request):
    validate_origin(request)
    control.stop()
    return {"ok": True}


@app.get("/setup")
def setup_state():
    return control.wizard.snapshot() if control.wizard else {"enabled": False}


@app.post("/setup/{action}")
def setup_action(action: str, request: Request):
    validate_origin(request)
    with control.lock:
        if not control.wizard or action not in {
            "check",
            "login",
            "adb",
            "finish",
            "update",
        }:
            raise HTTPException(404)
        if control.active:
            raise HTTPException(409, "Дождись завершения забега.")
        try:
            if action == "finish":
                control.wizard.finish()
            else:
                control.wizard.begin(action)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
    return setup_state()
