"""ADB access bound to a single phone with Rogue Legend in the foreground."""

import gzip
import shutil
import subprocess
import zlib

import cv2
import numpy as np

GAME = "com.pockethaven.roguelegend/"


PORTABLE_ADB = None


def adb_executable():
    return PORTABLE_ADB or shutil.which("adb")


class Phone:
    def __init__(self):
        self.compress = True
        self.executable = adb_executable()
        if not self.executable:
            raise RuntimeError("ADB not found. Install Android SDK Platform-Tools.")
        self.serial = subprocess.check_output(
            [self.executable, "get-serialno"], timeout=12, text=True
        ).strip()

    def adb(self, *args):
        return subprocess.check_output(
            [self.executable, "-s", self.serial, *args], timeout=12
        )

    def verify(self):
        focus = self.adb("shell", "dumpsys window | grep mCurrentFocus").decode()
        if GAME not in focus:
            raise RuntimeError("Rogue Legend not in foreground")

    def frame(self):
        self.verify()
        raw = self.raw_capture()
        if len(raw) == 1272 * 2772 * 4 + 16 and tuple(np.frombuffer(raw, "<u4", 3)) == (
            1272,
            2772,
            1,
        ):
            rgba = np.frombuffer(raw, np.uint8, offset=16).reshape(2772, 1272, 4)
            return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
        png = self.adb("exec-out", "screencap", "-p")
        frame = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if frame is None or frame.shape[:2] != (2772, 1272):
            raise RuntimeError("Expected 1272x2772 portrait screenshot")
        return frame

    def raw_capture(self):
        if self.compress:
            try:
                data = self.adb("exec-out", "screencap | gzip -1")
                raw = gzip.decompress(data)
                if len(raw) == 1272 * 2772 * 4 + 16:
                    return raw
            except (gzip.BadGzipFile, EOFError, zlib.error, subprocess.SubprocessError):
                pass
            # Some Android builds lack gzip. Retry on the same device only.
            self.compress = False
            self.verify()
        return self.adb("exec-out", "screencap")

    def tap(self, point, hold):
        self.verify()
        x, y = [str(n * 4) for n in point]
        args = ["swipe", x, y, x, y, "1250"] if hold else ["tap", x, y]
        self.adb("shell", "input", *args)

    def scroll_chapters(self, direction):
        self.verify()
        start, end = {"earlier": (250, 555), "later": (555, 250)}[direction]
        self.adb(
            "shell", "input", "swipe", "264", str(start * 4), "264", str(end * 4), "600"
        )
