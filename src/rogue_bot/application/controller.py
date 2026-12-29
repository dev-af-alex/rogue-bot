"""Coordinate the active series independently of HTTP."""

import subprocess
import time
from contextlib import closing
from threading import Event, Lock, Thread

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage.history import latest_folder, saved_options
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import fishing
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.application.autonomy import Autonomy, PreparationCancelled
from rogue_bot.application.session import Run, log_failure
from rogue_bot.bootstrap.config import data_dir, defaults
from rogue_bot.bootstrap.messages import Message, panel_error
from rogue_bot.bootstrap.portable import is_portable, prepare_tools
from rogue_bot.bootstrap.preflight import check_login, check_ocr
from rogue_bot.bootstrap.wizard import Wizard


class SessionConflict(RuntimeError):
    """The requested transition is unavailable in this state."""


def check_components(options, *, portable=False):
    if not options.local_only:
        if portable:
            prepare_tools(codex=True)
        check_login()
    check_ocr()


def check_phone(phone, level):
    # The close hint can fade out on the first frame of an animated promotion.
    for _ in range(4 if phone.mode in ("grpc", "grpc-rgb") else 1):
        if view := entry_screen(phone.frame(), level):
            return view
    raise RuntimeError(Message("entry_screen"))


def create_run(folder, options, phone, recorder, *, resume, autonomy=None, device_lock=None):
    if options.mode == "fishing":
        if phone.mode not in ("scrcpy", "grpc", "grpc-rgb"):
            raise RuntimeError(Message("fishing_capture"))
        if not resume and not fishing.detect(phone.frame(), "initial"):
            raise RuntimeError(Message("fishing_entry"))
    elif autonomy and not resume:
        autonomy.prepare(
            phone, options.level, playing=options.join, allow_update=not options.join
        )
    elif not resume and not options.join:
        check_phone(phone, options.level)
    run = Run(
        folder,
        not options.local_only,
        options.runs,
        mode=options.mode,
        level=options.level,
        phone=phone,
        join=options.join and not resume,
        recorder=recorder,
        **({"device_lock": device_lock} if device_lock else {}),
        **({"release_rare": True} if options.release_rare else {}),
    )
    try:
        if not resume or options.mode == "fishing":
            return run
        if autonomy:
            autonomy.prepare(
                phone, options.level, playing=run.series.phase == "playing", run=run
            )
            return run
        menu = entry_screen(phone.frame(), options.level)
        if run.series.phase == "playing" and menu:
            raise RuntimeError(Message("resume_run"))
        if run.series.phase == "returning" and not menu:
            raise RuntimeError(Message("resume_menu"))

        return run
    except BaseException:
        run.close()
        raise


class Controller:
    def __init__(self, root, *, device=None):
        self.root = root
        self.wizard = None
        if is_portable():
            self.wizard = Wizard(
                root.parent, check_avd=device.check_installation if device else None
            )
        self.lock = Lock()
        self.thread = None
        self.folder = None
        self.status = "idle"
        self.error = None
        self.options = None
        self.recorder = None
        self.view = None
        self.parked = False
        self.device = device
        self.device_action = self.device_error = None
        self.cancel_open = Event()
        self.shutdown_after = False
        self.recoveries = 0

    def _require_setup(self):
        if self.wizard:
            status = self.wizard.snapshot()
            if status["busy"] or not status["ready"] or not status["completed"]:
                raise SessionConflict(Message("finish_setup"))

    def device_command(self, action):
        with self.lock:
            if not self.device or self.active or self.device_action or self.view:
                raise SessionConflict(Message("avd_busy"))
            if action != "stop":
                self._require_setup()
            self.device_action = action
            self.cancel_open.clear()
            self.device_error = None
            self.thread = Thread(target=self._device_worker, args=(action,), daemon=True)
            self.thread.start()

    def _device_worker(self, action):
        error = None

        def opening(status, attempts):
            with self.lock:
                self.device_action = "updating" if status == "updating" else "checking"

        try:
            with closing(lock_phone(data_dir() / "phone.lock")):
                if action in ("stop", "restart"):
                    self.device.shutdown()
                if action in ("start", "restart"):
                    cancelled = self.cancel_open.is_set
                    self.device.ensure(cancelled, explicit=True)
                    opening("checking", 0)
                    with closing(Phone()) as phone:
                        Autonomy(self.device, cancelled, opening).prepare(
                            phone, defaults().level, playing=False, allow_update=True
                        )
        except RuntimeError as exc:
            error = panel_error(exc)
        except OSError, subprocess.SubprocessError:
            error = Message("connection").payload()
        finally:
            with self.lock:
                self.device_error = None if self.cancel_open.is_set() else error
                self.device_action = None

    def _report(self, status, attempts):
        with self.lock:
            if self.status != "stopping":
                self.status = status
                self.recoveries = attempts

    def _pause_wait(self):
        # A pause file requests a handover. Only the worker can confirm it has
        # finished the current gesture, including lifting a held fishing line.
        while True:
            with self.lock:
                self.parked = (
                    self.status == "running"
                    and not (self.folder / "stop").exists()
                    and ((self.folder / "pause").exists() or self.manual)
                )
                if not self.parked:
                    return
            time.sleep(0.1)

    @property
    def manual(self):
        return bool(self.view and self.view.manual)

    def attach(self, view):
        with self.lock:
            if (
                self.device_action in {"start", "stop", "restart"}
                or self.status == "powering_off"
            ):
                raise SessionConflict(Message("avd_busy"))
            self.view = view

    def detach(self, view):
        with self.lock:
            if self.view is view:
                view.disable()
                self.view = None

    def handover(self, token, enabled):
        with self.lock:
            if not self.view or self.view.token != token:
                raise SessionConflict(Message("no_stream"))
            if not enabled:
                self.view.disable()
                return
            if self.device_action or (self.active and self.status != "running"):
                raise SessionConflict(Message("manual_wait"))
            if self.active:
                (self.folder / "pause").touch()
            self.view.enable(self.active)

    def gesture(self, token, gesture):
        # Hold the same lock as resume, stop, disconnect and the pause loop.
        with self.lock:
            if not self.manual or self.view.token != token:
                raise SessionConflict(Message("no_stream"))
            if self.active and (not self.parked or self.status != "running"):
                raise SessionConflict(Message("manual_wait"))
            self.view.send(gesture, device=None if self.active else self.device)

    @property
    def active(self):
        return self.status in {
            "checking",
            "updating",
            "running",
            "recovering",
            "powering_off",
            "stopping",
        }

    def start(
        self,
        options,
        *,
        resume_id=None,
        local_only=True,
        frames=None,
        context_seconds=None,
        shutdown=False,
    ):
        with self.lock:
            if self.manual:
                raise SessionConflict(Message("manual_active"))
            if self.device_action or (shutdown and not self.device):
                raise SessionConflict(Message("avd_busy"))
            if self.active:
                raise SessionConflict(Message("active"))
            self._require_setup()
            if resume_id is not None:
                folder = self.folder or latest_folder(self.root)
                if (
                    not folder
                    or folder.name != resume_id
                    or not (options := saved_options(folder))
                ):
                    raise SessionConflict(Message("no_saved"))
                options.local_only = options.mode in {"daily", "fishing"} or local_only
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
                options.model_dump_json(include={"frames", "context_seconds", "release_rare"}),
                encoding="utf-8",
            )
            self.folder = folder
            self.shutdown_after = shutdown
            self.recoveries = 0
            self.device_error = None
            self.status = "checking"
            self.error = None
            self.options = options
            self.thread = Thread(
                target=self._worker,
                args=(folder, options),
                kwargs={"resume": resume_id is not None},
                daemon=True,
            )
            self.thread.start()

    def _worker(self, folder, options, *, resume=False):
        run = phone = device_lock = autonomy = None
        error = None
        try:
            if self.device:
                device_lock = lock_phone(data_dir() / "phone.lock")
            check_components(options, portable=bool(self.wizard))
            if self.device:

                def cancelled():
                    return self.status == "stopping" or (
                        not resume and (folder / "stop").exists()
                    )

                self.device.ensure(cancelled)
                if cancelled():
                    raise PreparationCancelled
                autonomy = Autonomy(self.device, cancelled, self._report)
            phone = Phone()
            with self.lock:
                if self.status == "stopping":
                    return
            self.recorder = Recorder(options.frames, options.context_seconds)
            run = create_run(
                folder,
                options,
                phone,
                self.recorder,
                resume=resume,
                autonomy=autonomy,
                device_lock=device_lock,
            )
            with self.lock:
                if self.status == "stopping":
                    return
                self.status = "running"
                if resume:
                    for flag in ("stop", "pause"):
                        (folder / flag).unlink(missing_ok=True)
            run.pause_wait = self._pause_wait
            if autonomy:
                autonomy.cancelled = lambda: (folder / "stop").exists()
                run.recover = autonomy.recover
            run.play()
            if self.shutdown_after and run.series.phase == "done":
                with self.lock:
                    if self.status == "stopping" or self.manual:
                        return
                    self.status = "powering_off"
                phone.close()
                try:
                    self.device.shutdown()
                except RuntimeError as exc:
                    self.device_error = panel_error(exc)
                except OSError, subprocess.SubprocessError:
                    self.device_error = Message("avd_shutdown").payload()
        except PreparationCancelled:
            with self.lock:
                self.status = "stopping"
        except Exception as exc:
            if self.status == "stopping":
                return
            log_failure(folder, "play" if run else "startup", exc)
            if isinstance(exc, subprocess.SubprocessError):
                error = Message("connection").payload()
            elif isinstance(exc, FileNotFoundError):
                error = Message("missing", file=str(exc.filename or "Rogue Bot")).payload()
            elif isinstance(exc, (RuntimeError, ValueError)):
                error = panel_error(exc)
            else:
                error = Message("interrupted", type=type(exc).__name__).payload()
        finally:
            if run:
                run.close()
            if phone:
                phone.close()
            if device_lock:
                device_lock.close()
            with self.lock:
                if self.manual:
                    self.view.disable()
                self.parked = False
                self.recorder = None
                self.error = error
                self.status = (
                    "error" if error else ("stopped" if self.status == "stopping" else "done")
                )

    def stop(self):
        with self.lock:
            if self.device_action in {"checking", "updating"}:
                self.cancel_open.set()
                return
            if self.manual:
                self.view.disable()
            if self.active and self.status != "powering_off":
                (self.folder / "stop").touch()
                self.status = "stopping"

    def pause(self, paused):
        with self.lock:
            if self.status != "running":
                raise SessionConflict(Message("no_active"))
            flag = self.folder / "pause"
            if paused:
                flag.touch()
            else:
                if self.manual:
                    self.view.disable()
                flag.unlink(missing_ok=True)

    def snapshot(self):
        with self.lock:
            return (
                dict(
                    progress=self.recorder.snapshot()
                    if self.recorder and self.status == "running"
                    else None,
                    status=self.status,
                    managed=bool(self.device),
                    viewing=self.view is not None,
                    device_action=self.device_action,
                    device_error=self.device_error,
                    shutdown=self.shutdown_after,
                    recoveries=self.recoveries,
                    error=self.error,
                    active=self.active,
                    manual=self.manual,
                    manual_ready=self.manual and (not self.active or self.parked),
                    encoder=self.view.encoder if self.view else None,
                    options=self.options,
                    paused=bool(self.folder and (self.folder / "pause").exists()),
                ),
                self.folder,
            )
