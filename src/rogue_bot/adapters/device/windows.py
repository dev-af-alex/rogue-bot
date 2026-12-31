"""Power control for a headless Android Emulator started by this panel."""

import ctypes
import logging
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import override

from rogue_bot.adapters.device.managed import AVD, GRPC_PORT, PORT, BaseAVD
from rogue_bot.bootstrap.messages import Message
from rogue_bot.bootstrap.portable import android_sdk

if sys.platform == "win32":
    from ctypes import WinDLL, WinError, get_last_error
    from subprocess import CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW

    import psutil
else:
    raise ImportError("Managed Windows AVDs require Windows")

PORTS = {PORT, PORT + 1, GRPC_PORT}
log = logging.getLogger(__name__)

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_POWER_THROTTLING = 4
EXECUTION_SPEED = 1


class PowerThrottlingState(ctypes.Structure):
    _fields_ = [
        ("Version", wintypes.DWORD),
        ("ControlMask", wintypes.DWORD),
        ("StateMask", wintypes.DWORD),
    ]


kernel32 = WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetProcessInformation.argtypes = kernel32.SetProcessInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.POINTER(PowerThrottlingState),
    wintypes.DWORD,
]


def request_high_qos(process=None):
    """Request HighQoS for the current panel or its verified QEMU child."""
    handle = None
    try:
        if process is None:
            process = psutil.Process()
        handle = kernel32.OpenProcess(
            PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, process.pid
        )
        if not handle:
            raise WinError(get_last_error())
        # Verify process identity again after opening the handle in case of PID reuse.
        if not process.is_running():
            return
        policy = PowerThrottlingState(Version=1)
        args = (handle, PROCESS_POWER_THROTTLING, ctypes.byref(policy), ctypes.sizeof(policy))
        if not kernel32.GetProcessInformation(*args):
            raise WinError(get_last_error())
        policy.ControlMask |= EXECUTION_SPEED
        policy.StateMask &= ~EXECUTION_SPEED
        if not kernel32.SetProcessInformation(*args):
            raise WinError(get_last_error())
    except OSError, psutil.Error:
        log.warning("Could not request HighQoS for %s", process, exc_info=True)
    finally:
        if handle:
            kernel32.CloseHandle(handle)


def listeners():
    return {
        (conn.laddr.port, conn.pid)
        for conn in psutil.net_connections(kind="tcp")
        if conn.status == psutil.CONN_LISTEN and conn.laddr.port in PORTS
    }


class WindowsAVD(BaseAVD):
    # SwiftShader can take over 90 seconds to reach the menu after Android gains focus.
    game_screen_timeout = 150

    def __init__(self):
        self.emulator = android_sdk() / "emulator" / "emulator.exe"
        self.launcher = None
        self.qemu = None

    def running(self):
        return self.launcher is not None and self.launcher.poll() is None

    def check_installation(self):
        if not self.emulator.is_file():
            raise RuntimeError(Message("avd_sdk"))
        try:
            names = subprocess.check_output(
                [str(self.emulator), "-list-avds"],
                timeout=15,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError, subprocess.SubprocessError:
            raise RuntimeError(Message("avd_sdk")) from None
        if AVD.encode() not in names.splitlines():
            raise RuntimeError(Message("avd_missing", name=AVD))

    @override
    def disconnected(self, listed):
        if self.running():
            return "booting"
        return "unavailable" if listed or listeners() else "off"

    @override
    def owned(self):
        # emulator.exe stays alive while its QEMU child owns all three ports.
        # Do not adopt a process on a subsequent panel launch.
        launcher = self.launcher
        if launcher is None or not self.running():
            return False
        try:
            sockets = listeners()
            owners = {pid for _, pid in sockets}
            if len(owners) != 1 or {port for port, _ in sockets} != PORTS:
                return False
            pid = owners.pop()
            if not pid:
                return False
            child = psutil.Process(pid)
            expected = (
                self.emulator.parent / "qemu/windows-x86_64/qemu-system-x86_64-headless.exe"
            )
            if child.ppid() != launcher.pid or Path(child.exe()) != expected:
                return False
            args = child.cmdline()
            for flag, value in (("-avd", AVD), ("-port", str(PORT)), ("-grpc", str(GRPC_PORT))):
                if args.count(flag) != 1 or args[args.index(flag) + 1] != value:
                    return False
            if "-no-window" not in args or "-grpc-use-token" not in args:
                return False
            if not self.running() or not child.is_running():
                return False
            self.qemu = child
            return True
        except psutil.Error, OSError, IndexError:
            return False

    @override
    def stopped(self):
        return (
            not self.running()
            and (self.qemu is None or not self.qemu.is_running())
            and not listeners()
        )

    @override
    def boot(self, cancelled):
        if cancelled():
            return
        if not self.emulator.is_file():
            raise RuntimeError(Message("avd_sdk"))
        if not self.stopped():
            raise RuntimeError(Message("avd_busy"))
        gpu = os.getenv("ROGUE_GPU") or "host"
        if gpu not in ("host", "swiftshader"):
            raise RuntimeError(Message("avd_gpu"))
        args = [
            str(self.emulator),
            "-avd",
            AVD,
            "-port",
            str(PORT),
            "-grpc",
            str(GRPC_PORT),
            "-grpc-use-token",
            "-memory",
            "8192",
            "-gpu",
            gpu,
            "-no-snapshot",
            "-no-audio",
            "-no-metrics",
            "-no-window",
        ]
        self.launcher = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        deadline = time.monotonic() + 300
        while not cancelled() and time.monotonic() < deadline:
            if not self.running():
                break
            try:
                state = self.inspect()
            except subprocess.SubprocessError:
                # ADB comes online before Android's window service is ready.
                state = "booting"
            if state == "foreign":
                raise RuntimeError(Message("grpc_device"))
            if state in {"home", "game", "other"} and self.owned():
                if not cancelled():
                    request_high_qos(self.qemu)
                return
            time.sleep(0.5)
        if not cancelled():
            raise RuntimeError(Message("avd_boot"))
