"""Coordinate the active series independently of HTTP."""

import subprocess
import time
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Event, Lock, Thread

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.managed import BaseAVD
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage.build import BuildHistory
from rogue_bot.adapters.storage.history import ResumeCheck, check_resume, latest_folder
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import fishing
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.application.autonomy import Autonomy, PreparationCancelled
from rogue_bot.application.build import ScanCancelled, scan
from rogue_bot.application.inventory import scan_inventory
from rogue_bot.application.launch import activate_run, close_on_failure, owned
from rogue_bot.application.manual import ManualControl, SessionConflict
from rogue_bot.application.session import Run, log_failure
from rogue_bot.bootstrap.config import Options, Retention, data_dir, defaults
from rogue_bot.bootstrap.messages import Message, panel_error
from rogue_bot.bootstrap.portable import is_portable, prepare_tools
from rogue_bot.bootstrap.preflight import check_login, check_ocr
from rogue_bot.bootstrap.wizard import Wizard
from rogue_bot.domain.modes import MODES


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
    if options.join and resume:
        # A previous join is already in the journal. Never apply it twice.
        options = options.model_copy(update={"join": False})
    run = Run(
        folder,
        options=options,
        phone=phone,
        recorder=recorder,
        device_lock=device_lock,
        defer_launch=True,
    )
    with close_on_failure(run):
        if resume and options.mode != "fishing":
            verify_resume(run, phone, options.level, autonomy)
        return run


def verify_resume(run, phone, level, autonomy):
    if autonomy:
        autonomy.prepare(phone, level, playing=run.series.phase == "playing", run=run)
        return
    menu = entry_screen(phone.frame(), level)
    if run.series.phase == "playing" and menu:
        raise RuntimeError(Message("resume_run"))
    if run.series.phase == "returning" and not menu:
        raise RuntimeError(Message("resume_menu"))


def failure_message(exc):
    if isinstance(exc, subprocess.SubprocessError):
        return Message("connection").payload()
    if isinstance(exc, FileNotFoundError):
        return Message("missing", file=str(exc.filename or "Rogue Bot")).payload()
    if isinstance(exc, (RuntimeError, ValueError)):
        return panel_error(exc)
    return Message("interrupted", type=type(exc).__name__).payload()


class Controller:
    def __init__(self, root: Path, *, device: BaseAVD | None = None):
        self.root = root
        self.builds = BuildHistory(root.parent / "builds.db")
        self.build_error = None
        self.build_revision = 0
        self.inventory_count = 0
        self.wizard = None
        if is_portable():
            if device is not None and not hasattr(device, "check_installation"):
                raise RuntimeError(Message("avd_sdk"))
            self.wizard = Wizard(
                root.parent, check_avd=device.check_installation if device else None
            )
        self.lock = Lock()
        self.thread = None
        self.folder: Path | None = None
        self.status = "idle"
        self.error = None
        self.options: Options | None = None
        self.recorder = None
        self.input_control = ManualControl()
        self.device = device
        self.device_action = self.device_error = None
        self.cancel_open = Event()
        self.shutdown_after = False
        self.recoveries = 0
        self._fishing_stream = None
        self._fishing_samples = ()

    def _require_setup(self):
        if self.wizard:
            status = self.wizard.snapshot()
            if status["busy"] or not status["ready"] or not status["completed"]:
                raise SessionConflict(Message("finish_setup"))

    def _series_folder(self) -> Path:
        if self.folder is None:
            raise SessionConflict(Message("no_active"))
        return self.folder

    def refresh_build(self, *, inventory=False):
        with self.lock:
            self._require_idle(False)
            self.cancel_open.clear()
            self.build_error = None
            self.inventory_count = 0
            self.device_action = "inventory" if inventory else "stats"
            try:
                self.thread = Thread(target=self._build_worker, args=(inventory,), daemon=True)
                self.thread.start()
            except Exception:
                self.device_action = None
                raise

    def _count_inventory(self):
        with self.lock:
            self.inventory_count += 1

    def _build_worker(self, inventory):
        error = None
        try:
            # Lossless ADB frames keep small decimal points and adjacent digits separate.
            with closing(lock_phone(data_dir() / "phone.lock")), closing(Phone("adb")) as phone:
                if inventory:
                    result = scan_inventory(phone, self.cancel_open, self._count_inventory)
                    if not self.cancel_open.is_set():
                        self.builds.save_inventory(phone.serial, "Shuriken", result)
                else:
                    rows = scan(phone, self.cancel_open)
                    if not self.cancel_open.is_set():
                        self.builds.save(phone.serial, "Shuriken", rows)
        except ScanCancelled:
            pass
        except Exception as exc:
            error = failure_message(exc)
        finally:
            with self.lock:
                self.build_error = error
                self.build_revision += 1
                self.device_action = None

    def device_command(self, action):
        with self.lock:
            if not self.device or self.active or self.device_action or self.input_control.view:
                raise SessionConflict(Message("avd_busy"))
            if action != "stop":
                self._require_setup()
            self.device_action = action
            self.cancel_open.clear()
            self.device_error = None
            try:
                self.thread = Thread(target=self._device_worker, args=(action,), daemon=True)
                self.thread.start()
            except Exception as exc:
                self.device_action = None
                self.device_error = failure_message(exc)
                raise

    def _device_worker(self, action):
        error = None

        def opening(status, attempts):
            with self.lock:
                self.device_action = "updating" if status == "updating" else "checking"

        try:
            if self.device is None:
                raise SessionConflict(Message("avd_busy"))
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
        while True:
            with self.lock:
                if not self.input_control.wait_for_resume(self.folder, self.status):
                    return
            time.sleep(0.1)

    @property
    def manual(self):
        return self.input_control.enabled

    def attach(self, view):
        with self.lock:
            if (
                self.device_action in {"start", "stop", "restart"}
                or self.status == "powering_off"
            ):
                raise SessionConflict(Message("avd_busy"))
            self.input_control.attach(view)

    def detach(self, view):
        with self.lock:
            self.input_control.detach(view)

    def handover(self, token, enabled):
        with self.lock:
            view = self.input_control.require_view(token)
            if not enabled:
                self.input_control.revoke()
                return
            if self.device_action or (self.active and self.status != "running"):
                raise SessionConflict(Message("manual_wait"))
            if self.active:
                (self._series_folder() / "pause").touch()
            view.enable(self.active)

    def gesture(self, token, gesture):
        with self.lock:
            if self.active and self.status != "running":
                raise SessionConflict(Message("manual_wait"))
            self.input_control.send(token, gesture, active=self.active, device=self.device)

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

    def _require_idle(self, shutdown):
        if self.manual:
            raise SessionConflict(Message("manual_active"))
        if self.device_action or (shutdown and not self.device):
            raise SessionConflict(Message("avd_busy"))
        if self.active:
            raise SessionConflict(Message("active"))
        self._require_setup()

    def start(self, options: Options, *, shutdown=False):
        with self.lock:
            self._require_idle(shutdown)
            folder = self.root / (
                time.strftime("%Y%m%d-%H%M%S") + "-" + str(time.time_ns() % 1000000)
            )
            folder.mkdir(parents=True)
            self._launch(folder, options, shutdown=shutdown)

    def resume(
        self,
        run_id: str,
        *,
        local_only=True,
        frames: Retention | None = None,
        context_seconds: int | None = None,
        shutdown=False,
    ):
        with self.lock:
            self._require_idle(shutdown)
            folder = self.folder or latest_folder(self.root)
            if not folder or folder.name != run_id:
                raise SessionConflict(Message("no_saved"))
            saved = check_resume(folder)
            if not saved.options:
                raise SessionConflict(Message("no_saved"))
            options = saved.options
            effective = options.model_dump()
            effective["local_only"] = not MODES[options.mode].supports_codex or local_only
            if frames is not None:
                effective["frames"] = frames
            if context_seconds is not None:
                effective["context_seconds"] = context_seconds
            self._launch(folder, Options(**effective), expected=saved, shutdown=shutdown)

    def _launch(self, folder, options, *, shutdown, expected: ResumeCheck | None = None):
        self.folder = folder
        self.shutdown_after = shutdown
        self.recoveries = 0
        self.device_error = None
        self.status = "checking"
        self.error = None
        self.options = options
        try:
            self.thread = Thread(
                target=self._worker,
                args=(folder, options),
                kwargs={"resume": expected is not None, "expected": expected},
                daemon=True,
            )
            self.thread.start()
        except Exception as exc:
            self.status = "error"
            self.error = failure_message(exc)
            raise

    def _prepare_device(self, folder: Path, resume: bool) -> Autonomy | None:
        if self.device is None:
            return None

        def cancelled():
            return self.status == "stopping" or (not resume and (folder / "stop").exists())

        self.device.ensure(cancelled)
        if cancelled():
            raise PreparationCancelled
        return Autonomy(self.device, cancelled, self._report)

    def _open_session(self, stack, folder, options, resume, device_lock):
        autonomy = self._prepare_device(folder, resume)
        phone = stack.enter_context(owned(Phone()))
        with self.lock:
            if self.status == "stopping":
                raise PreparationCancelled
        recorder = Recorder(options.frames, options.context_seconds)
        run = stack.enter_context(
            owned(
                create_run(
                    folder,
                    options,
                    phone,
                    recorder,
                    resume=resume,
                    autonomy=autonomy,
                    device_lock=device_lock,
                )
            )
        )
        if options.mode == "fishing" and phone.last is not None:
            self._reuse_cast_samples(phone)
        else:
            self._fishing_stream = None
            self._fishing_samples = ()
        run.pause_wait = self._pause_wait
        if autonomy:
            autonomy.cancelled = lambda: (folder / "stop").exists()
            run.recover = autonomy.recover
        with self.lock:
            if self.status == "stopping":
                raise PreparationCancelled
            activate_run(folder, options, resume=resume, commit=run.commit_launch)
            self.recorder = recorder
            self.status = "running"
        return run

    def _reuse_cast_samples(self, phone):
        # A series of one can still use the preceding series' measured stops.
        # Retain only the bounded observations, never a phone or a video frame.
        stream = (phone.serial, phone.last.transport or phone.mode)
        if stream == self._fishing_stream:
            phone.cast_timing.recent.extend(self._fishing_samples)
        self._fishing_stream = stream
        self._fishing_samples = phone.cast_timing.recent

    def _power_off(self):
        with self.lock:
            if self.device is None or self.status == "stopping" or self.manual:
                return
            self.status = "powering_off"
        try:
            self.device.shutdown()
        except RuntimeError as exc:
            self.device_error = panel_error(exc)
        except OSError, subprocess.SubprocessError:
            self.device_error = Message("avd_shutdown").payload()

    def _worker(self, folder, options, *, resume=False, expected: ResumeCheck | None = None):
        failure = None
        stage = "startup"
        try:
            with ExitStack() as devices:
                device_lock = None
                if self.device or expected is not None:
                    device_lock = devices.enter_context(
                        owned(lock_phone(data_dir() / "phone.lock"))
                    )
                # Compare the saved state before applying this launch's overrides.
                # A CLI session could have changed permissions while we waited.
                if expected is not None and check_resume(folder) != expected:
                    raise SessionConflict(Message("resume_changed"))
                check_components(options, portable=bool(self.wizard))
                with ExitStack() as session:
                    run = self._open_session(session, folder, options, resume, device_lock)
                    stage = "play"
                    run.play()
                    finished = run.series.phase == "done"
                    stage = "cleanup"
                if self.shutdown_after and finished:
                    self._power_off()
        except Exception as exc:
            if isinstance(exc, PreparationCancelled):
                with self.lock:
                    self.status = "stopping"
            # A cancelled startup is expected, but cleanup errors attached by
            # close_on_failure must remain visible even after a stop request.
            if (
                self.status != "stopping"
                or stage != "startup"
                or getattr(exc, "__notes__", None)
            ):
                failure = exc
        finally:
            self._finish_worker(folder, stage, failure)

    def _finish_worker(self, folder, stage, failure):
        with self.lock:
            try:
                self.input_control.revoke()
            except Exception as exc:
                if failure is None:
                    failure = exc
                else:
                    failure.add_note(f"Error releasing manual input: {exc}")
            finally:
                self.input_control.parked = False
                self.recorder = None
                self.status = (
                    "error" if failure else ("stopped" if self.status == "stopping" else "done")
                )
                self.error = failure_message(failure) if failure else None
        if failure is not None:
            log_failure(folder, stage, failure)

    def stop(self):
        with self.lock:
            if self.device_action in {"checking", "updating", "stats", "inventory"}:
                self.cancel_open.set()
                return
            if self.active and self.status != "powering_off":
                (self._series_folder() / "stop").touch()
                self.status = "stopping"
            self.input_control.revoke()

    def pause(self, paused):
        with self.lock:
            if self.status != "running":
                raise SessionConflict(Message("no_active"))
            flag = self._series_folder() / "pause"
            if paused:
                flag.touch()
            else:
                self.input_control.revoke()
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
                    viewing=self.input_control.view is not None,
                    device_action=self.device_action,
                    build_error=self.build_error,
                    build_revision=self.build_revision,
                    inventory_count=self.inventory_count,
                    device_error=self.device_error,
                    shutdown=self.shutdown_after,
                    recoveries=self.recoveries,
                    error=self.error,
                    active=self.active,
                    manual=self.manual,
                    manual_ready=self.input_control.ready(self.active),
                    encoder=self.input_control.view.encoder
                    if self.input_control.view
                    else None,
                    options=self.options,
                    paused=bool(self.folder and (self.folder / "pause").exists()),
                ),
                self.folder,
            )
