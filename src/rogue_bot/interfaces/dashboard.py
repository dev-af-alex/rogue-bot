"""Loopback HTTP boundary for the local dashboard."""

import json
import sqlite3
import subprocess
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Literal, Protocol

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from rogue_bot.adapters.catalog import build_catalog
from rogue_bot.adapters.device import managed
from rogue_bot.adapters.storage.history import (
    analytics_revision,
    check_resume,
    latest_folder,
    recent,
)
from rogue_bot.application.controller import Controller, SessionConflict
from rogue_bot.application.manual import Gesture
from rogue_bot.bootstrap.config import Options, Retention, defaults, series_root
from rogue_bot.bootstrap.messages import CATALOGS, Message, panel_error
from rogue_bot.domain.build import shuriken_hit, stat_names
from rogue_bot.domain.modes import MODES
from rogue_bot.domain.planner import import_build
from rogue_bot.interfaces import live
from rogue_bot.interfaces.analytics import AnalyticsWorker
from rogue_bot.interfaces.events import StateFeed

router = APIRouter()


def validate_origin(request: Request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/"):
        raise HTTPException(403)


commands = APIRouter(dependencies=[Depends(validate_origin)])


@router.get("/")
def index():
    return FileResponse(
        Path(__file__).with_name("index.html"),
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


@router.get("/locales")
def locales():
    return CATALOGS


@router.get("/modes")
def modes():
    return {name: asdict(mode) for name, mode in MODES.items()}


@router.get("/analytics")
def analytics(request: Request, run: str = "", views: bool = False):
    control = request.app.state.control
    snapshot, folder = control.snapshot()
    try:
        revision = analytics_revision(folder or latest_folder(control.root), snapshot["status"])
    except sqlite3.Error, ValueError, OSError:
        # The worker can skip a broken journal and still show the other series.
        revision = object()
    return request.app.state.analytics.response(control.root, run, revision, views=views)


@router.get("/state")
def state(request: Request):
    return panel_state(request.app.state.control)


def panel_state(control, cache=None):
    data, folder = control.snapshot()
    folder = folder or latest_folder(control.root)
    data.update(history=[], frame=None, stats=None, run=folder.name if folder else None)
    if not folder or not (folder / "run.db").exists():
        return data

    def load():
        result = recent(folder, cache=cache)
        if not data["active"]:
            saved = check_resume(folder)
            result["saved"] = saved.options
            result["resume_issue"] = saved.issue
        return result

    try:
        data.update(cache.read(folder, data["active"], load) if cache else load())
    except sqlite3.Error, ValueError:
        data["saved"] = None
        if not data["active"]:
            data["error"] = data.get("error") or Message("history").payload()
    return data


@router.get("/events")
async def events(request: Request):
    if "origin" in request.headers:
        validate_origin(request)
    return StreamingResponse(
        request.app.state.feed.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class DeviceStatus(Protocol):
    def snapshot(self, details: bool = False) -> dict[str, object]: ...


@router.get("/device")
def device_status(request: Request, details: bool = False):
    device = request.app.state.control.device
    if not device:
        raise HTTPException(404)
    return read_device_status(device, details)


def read_device_status(device: DeviceStatus, details: bool) -> dict[str, object]:
    status: dict[str, object]
    try:
        status = device.snapshot(details)
    except OSError, subprocess.SubprocessError, RuntimeError, ValueError:
        status = {"state": "unavailable", "owned": False}
    if details:
        status = {**status, "name": managed.AVD, "serial": managed.SERIAL}
    return status


@commands.post("/device/{action}")
def device_command(action: Literal["start", "stop", "restart"], request: Request):
    request.app.state.control.device_command(action)
    return {"ok": True}


@commands.post("/live")
async def video(request: Request):
    if live.viewer.locked():
        raise HTTPException(409, Message("stream_busy").payload())
    return live.response(request.app.state.control)


@commands.post("/manual/{enabled}")
def manual(enabled: bool, request: Request, x_rogue_view: str = Header()):
    control = request.app.state.control
    try:
        control.handover(x_rogue_view, enabled)
    except RuntimeError as exc:
        raise HTTPException(409, panel_error(exc)) from exc
    return {"ok": True}


@commands.post("/gesture")
def gesture(action: Gesture, request: Request, x_rogue_view: str = Header()):
    try:
        request.app.state.control.gesture(x_rogue_view, action)
    except RuntimeError as exc:
        raise HTTPException(409, panel_error(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(409, Message("connection").payload()) from exc
    return {"ok": True}


@router.get("/build")
def current_build(request: Request):
    try:
        snapshot = request.app.state.control.builds.latest(build="Shuriken")
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(503, Message("build_storage").payload()) from exc
    if snapshot:
        stats = {row["name"]: row["value"] for row in snapshot["stats"]}
        snapshot["hit"] = shuriken_hit(stats, build_catalog())
        snapshot["unobserved"] = sorted(stat_names(build_catalog()) - stats.keys())
    return snapshot


@commands.post("/build")
def refresh_build(request: Request):
    request.app.state.control.refresh_build()
    return {"ok": True}


@router.get("/inventory")
def current_inventory(request: Request):
    try:
        return request.app.state.control.builds.latest_inventory(build="Shuriken")
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise HTTPException(503, Message("build_storage").payload()) from exc


@commands.post("/inventory")
def refresh_inventory(request: Request):
    request.app.state.control.refresh_build(inventory=True)
    return {"ok": True}


@router.get("/planner")
def current_planner(
    request: Request, source: Literal["planner", "hq"] | None = None, uid: str | None = None
):
    try:
        snapshot = request.app.state.control.builds.latest_planner(source, uid)
        return JSONResponse(snapshot, headers={"Cache-Control": "no-store"})
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise HTTPException(503, Message("build_storage").payload()) from exc


@commands.post("/planner/import")
async def planner_import(request: Request, save: bool = False):
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415, Message("planner_file").payload())
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 8 * 1024 * 1024:
            raise HTTPException(413, Message("planner_file").payload())
        body.extend(chunk)

    def decode():
        try:
            result = import_build(json.loads(body), build_catalog())
            if save:
                result = request.app.state.control.builds.save_planner(result)
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except (
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            IndexError,
            OverflowError,
            RecursionError,
        ) as exc:
            raise HTTPException(422, Message("planner_file").payload()) from exc
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, Message("build_storage").payload()) from exc

    return await run_in_threadpool(decode)


@commands.post("/build/cancel")
def cancel_build(request: Request):
    control = request.app.state.control
    with control.lock:
        if control.device_action in ("stats", "inventory"):
            control.cancel_open.set()
    return {"ok": True}


@commands.post("/start")
def start(options: Options, request: Request, shutdown: bool = False):
    request.app.state.control.start(options, shutdown=shutdown)
    return {"ok": True}


@commands.post("/resume/{run_id}")
def resume(
    run_id: str,
    request: Request,
    shutdown: bool = False,
    local_only: bool = True,
    frames: Retention | None = None,
    context_seconds: int | None = Query(None, ge=1, le=60),
):
    request.app.state.control.resume(
        run_id,
        shutdown=shutdown,
        local_only=local_only,
        frames=frames,
        context_seconds=context_seconds,
    )
    return {"ok": True}


@commands.post("/pause/{paused}")
def pause(paused: bool, request: Request):
    request.app.state.control.pause(paused)
    return {"paused": paused}


@commands.post("/stop")
def stop(request: Request):
    request.app.state.control.stop()
    return {"ok": True}


@router.get("/setup")
def setup_state(request: Request):
    control = request.app.state.control
    return control.wizard.snapshot() if control.wizard else {"enabled": False}


@commands.post("/setup/{action}")
def setup_action(action: str, request: Request):
    control = request.app.state.control
    with control.lock:
        if not control.wizard or action not in {
            "check",
            "login",
            "adb",
            "finish",
            "update",
        }:
            raise HTTPException(404)
        if control.active or control.device_action:
            raise HTTPException(409, Message("wait").payload())
        try:
            if action == "finish":
                control.wizard.finish()
            else:
                control.wizard.begin(action)
        except RuntimeError as exc:
            raise HTTPException(409, panel_error(exc)) from exc
    return setup_state(request)


@router.get("/defaults")
def panel_defaults():
    return defaults().model_dump(
        include={"language", "level", "runs", "frames", "context_seconds", "capture"}
    )


def create_app(controller=None):
    control = controller or Controller(series_root(), device=managed.configured())

    @asynccontextmanager
    async def lifespan(app):
        if control.wizard:
            control.wizard.begin("check")
        try:
            yield
        finally:
            control.stop()
            if control.thread:
                control.thread.join(timeout=5)
            app.state.analytics.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    app.state.control = control
    app.state.feed = StateFeed(lambda cache: panel_state(control, cache))
    app.state.analytics = AnalyticsWorker()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(SessionConflict)
    async def conflict(request, exc):
        return JSONResponse(status_code=409, content={"detail": panel_error(exc)})

    app.include_router(router)
    app.include_router(commands)
    app.mount(
        "/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static"
    )
    return app
