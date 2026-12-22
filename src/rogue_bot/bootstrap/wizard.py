"""Portable setup runs in the background and never sends input to the phone."""

import subprocess
from threading import Lock, Thread
from zipfile import BadZipFile

from rogue_bot.adapters.codex import codex_environment, codex_executable
from rogue_bot.bootstrap.messages import panel_error
from rogue_bot.bootstrap.portable import (
    VERSION,
    check_device,
    latest_version,
    prepare_adb,
    prepare_tools,
)
from rogue_bot.bootstrap.preflight import check_login, check_ocr, check_video


def check_cli():
    subprocess.run(
        [codex_executable(), "--version"],
        env=codex_environment(),
        capture_output=True,
        timeout=20,
        check=True,
    )


def sign_in():
    # Let the official client own OAuth and credentials. No callback or tokens
    # pass through the local dashboard.
    subprocess.run(
        [codex_executable(), "login"],
        env=codex_environment(),
        stdin=subprocess.DEVNULL,
        timeout=300,
        check=True,
    )


class Wizard:
    def __init__(self, data):
        self.marker = data / "setup-complete"
        self.lock = Lock()
        self.busy = False
        self.state = {}
        self.error = None
        self.latest = None

    @property
    def completed(self):
        return self.marker.is_file()

    @property
    def ready(self):
        return all(self.state.get(k) for k in ("ocr", "adb", "device"))

    def snapshot(self):
        with self.lock:
            return dict(
                enabled=True,
                version=VERSION,
                latest=self.latest,
                busy=self.busy,
                completed=self.completed,
                ready=self.ready,
                error=self.error,
                **self.state,
            )

    def finish(self):
        with self.lock:
            if self.busy or not self.ready:
                raise RuntimeError("Сначала заверши настройку.")
            self.marker.touch()

    def begin(self, action):
        with self.lock:
            if self.busy:
                raise RuntimeError("Проверка уже запущена.")
            self.busy = True
            self.error = None
            Thread(target=self._worker, args=(action,), daemon=True).start()

    def _worker(self, action):
        try:
            if action == "update":
                latest = latest_version()
                with self.lock:
                    self.latest = latest
            else:
                self.inspect(action)
        except RuntimeError as exc:
            self.error = panel_error(exc)
        except OSError, ValueError, BadZipFile, KeyError, subprocess.SubprocessError:
            self.error = {
                "login": "Не удалось войти. Повтори вход в браузере.",
                "adb": "Не удалось установить ADB. Проверь доступ к dl.google.com и повтори.",
                "update": "GitHub недоступен. Попробуй проверить обновления позже.",
            }.get(action, "Проверь, что ZIP распакован целиком, и повтори проверку.")
        finally:
            with self.lock:
                self.busy = False

    def inspect(self, action):
        if action == "login":
            prepare_tools(codex=True)
            check_cli()
            try:
                check_login()
            except RuntimeError:
                sign_in()
                check_login()
            self._mark("login")
            return
        with self.lock:
            self.state = {}
        prepare_tools()
        check_video()
        check_ocr()
        self._mark("ocr")
        adb = prepare_adb(accepted=action == "adb")
        self._mark("adb", adb)
        if adb:
            try:
                check_device()
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError(
                    "ADB не отвечает. Переподключи телефон и повтори проверку."
                ) from exc
            self._mark("device")

    def _mark(self, key, value=True):
        with self.lock:
            self.state[key] = value
