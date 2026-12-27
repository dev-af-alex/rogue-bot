"""Lifecycle of the dedicated Linux AVD. Never select a device implicitly."""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from rogue_bot.adapters.device import capture, play_store
from rogue_bot.adapters.device.phone import GAME
from rogue_bot.bootstrap.config import defaults, install_dir
from rogue_bot.bootstrap.messages import Message
from rogue_bot.bootstrap.portable import adb_executable

SERIAL = "emulator-5554"
log = logging.getLogger(__name__)
AVD = "RogueLegend37"
UNIT = "roguelegend37-avd"
LAUNCHERS = ("com.google.android.apps.nexuslauncher/", "com.android.launcher3/")


def configured():
    if os.getenv("ROGUE_MANAGED_AVD") != "1":
        return None
    if not (
        sys.platform == "linux"
        and os.getenv("ANDROID_SERIAL") == SERIAL
        and defaults().capture.startswith("grpc")
    ):
        raise RuntimeError(Message("grpc_device"))
    return ManagedAVD()


def output(*args, timeout=6):
    return subprocess.check_output(
        args, text=True, timeout=timeout, stderr=subprocess.DEVNULL
    ).strip()


def unit_pid():
    return int(output("systemctl", "--user", "show", UNIT, "-p", "MainPID", "--value") or 0)


def owns_process(pid):
    if not pid:
        return False
    try:
        args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        return (
            args[args.index(b"-avd") + 1] == AVD.encode()
            and args[args.index(b"-port") + 1] == b"5554"
            and b"-no-window" in args
        )
    except OSError, ValueError, IndexError:
        return False


class ManagedAVD:
    def adb(self, *args, timeout=6):
        return output(adb_executable() or "adb", "-s", SERIAL, *args, timeout=timeout)

    def matches_avd(self):
        return self.adb("emu", "avd", "name").partition("\n")[0] == AVD

    def focus(self):
        return self.adb("shell", "dumpsys window | grep mCurrentFocus")

    def game_version(self):
        return play_store.game_version(self)

    def install_update(self, version, cancelled):
        play_store.install_update(self, version, cancelled)

    def launch_game(self):
        self.adb(
            "shell",
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-n",
            GAME + "com.pockethaven.pocketroll.GameActivity",
            timeout=20,
        )

    def inspect(self):
        devices = output(adb_executable() or "adb", "devices").splitlines()
        serial = next((row for row in devices if row.startswith(SERIAL + "\t")), None)
        if not serial:
            return "booting" if unit_pid() else "off"
        if serial.split() != [SERIAL, "device"]:
            return "booting" if unit_pid() else "unavailable"
        if not self.matches_avd():
            return "foreign"
        focus = self.focus()
        if play_store.GRANT in focus:
            return "permission"
        if GAME in focus:
            return "game"
        if any(name in focus for name in LAUNCHERS):
            return "home"
        if "Window{" not in focus:
            return "booting"
        return "other"

    def snapshot(self, details=False):
        state = self.inspect()
        if state == "permission":
            state = "other"
        info = dict(
            state=state, owned=state in {"game", "home", "other"} and owns_process(unit_pid())
        )
        if details and state in {"game", "home", "other"}:
            info["capture"] = capture.diagnostics(SERIAL)
            info["renderer"] = self.adb("shell", 'dumpsys SurfaceFlinger | grep "GLES:"')[:240]
            info["size"] = self.adb("shell", "wm", "size")[:80]
        return info

    def boot(self, cancelled):
        # A collected transient unit can retain its name after MainPID becomes 0.
        deadline = time.monotonic() + 20
        while (
            output("systemctl", "--user", "show", UNIT, "-p", "LoadState", "--value")
            != "not-found"
        ):
            if cancelled():
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(Message("avd_boot"))
            time.sleep(0.35)
        if cancelled():
            return
        with subprocess.Popen(
            ["bash", str(install_dir() / "tools/emulator.sh"), "--avd-only"],
        ) as process:
            deadline = time.monotonic() + 300
            try:
                while process.poll() is None:
                    if cancelled():
                        return
                    if time.monotonic() >= deadline:
                        raise RuntimeError(Message("avd_boot"))
                    time.sleep(0.25)
                if process.returncode:
                    log.warning("AVD launcher exited with status %s", process.returncode)
                    raise RuntimeError(Message("avd_boot"))
            finally:
                if process.poll() is None:
                    process.terminate()

    def ensure(self, cancelled, *, explicit=False):
        booted = False
        deadline = time.monotonic() + 65
        launches = 0
        denied = False
        while not cancelled() and time.monotonic() < deadline:
            state = self.inspect()
            if state == "game":
                return
            if state == "off" and not booted:
                self.boot(cancelled)
                booted = True
                deadline = time.monotonic() + 65
                continue
            if state == "foreign":
                raise RuntimeError(Message("grpc_device"))
            if state == "permission":
                if denied:
                    raise RuntimeError(Message("permission_prompt"))
                play_store.tap_verified(
                    self, play_store.GRANT, play_store.deny_button, cancelled
                )
                denied = True
                time.sleep(0.5)
                continue
            if state == "other" and not explicit:
                raise RuntimeError(Message("foreground"))
            if state in ("home", "other"):
                if launches >= 2:
                    break
                self.launch_game()
                launches += 1
                for _ in range(28):
                    if cancelled():
                        return
                    time.sleep(0.25)
            else:
                time.sleep(0.5)
        if not cancelled():
            raise RuntimeError(Message("avd_boot"))

    def shutdown(self):
        # Restrict power actions to our own service even if a manually started
        # AVD has the same serial and name.
        if not self.snapshot()["owned"]:
            raise RuntimeError(Message("avd_unowned"))
        # ADB can disconnect before the console acknowledges shutdown.
        # Never resend the command. Confirm disappearance independently.
        try:
            self.adb("emu", "kill")
        except subprocess.SubprocessError:
            pass
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            try:
                if not unit_pid() and self.inspect() == "off":
                    return
            except subprocess.SubprocessError:
                pass
            time.sleep(0.25)
        raise RuntimeError(Message("avd_shutdown"))
