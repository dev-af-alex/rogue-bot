"""Exercise the headless launcher using only a temporary fake Android SDK."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "linux", "Linux launcher")
class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.sdk = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.sdk / "platform-tools"
        self.bin.mkdir()
        for name in ("systemd-run", "sleep"):
            self.tool(name, "exit 0")
        self.tool(
            "adb",
            """
echo "$*" >> "$ANDROID_HOME/log"
case "$*" in
    devices) if [ -n "$RUNNING" ]; then echo "emulator-5554 device"; fi ;;
    *"emu avd name") echo "${RUNNING:-RogueLegend37}" ;;
    *"dumpsys window"*)
        focus=com.google.android.apps.nexuslauncher
        if [ "$(grep -c 'am start' "$ANDROID_HOME/log")" -ge 2 ]; then
            focus=com.pockethaven.roguelegend
        fi
        echo "mCurrentFocus=Window{u0 $focus/.Activity}"
        ;;
esac
""",
        )

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o700)

    def launch(self, running=""):
        return subprocess.run(
            ["bash", "tools/emulator.sh", "--avd-only"],
            env=dict(
                os.environ, ANDROID_HOME=str(self.sdk), ROGUE_GPU="swiftshader", RUNNING=running
            ),
            capture_output=True,
            timeout=5,
        )

    def test_return_to_launcher_after_cold_start_retries_once(self):
        self.assertEqual(self.launch().returncode, 0)
        log = (self.sdk / "log").read_text()
        self.assertLess(log.index("dumpsys window"), log.index("am start"))
        self.assertEqual(log.count("-s emulator-5554 shell am start"), 2)
        self.assertNotIn("shell input", log)

    def test_reuse_never_opens_game_and_foreign_avd_is_rejected(self):
        self.assertEqual(self.launch("RogueLegend37").returncode, 0)
        self.assertNotEqual(self.launch("Other").returncode, 0)
        self.assertNotIn("am start", (self.sdk / "log").read_text())

    def test_opening_panel_does_not_boot_the_avd(self):
        self.tool("uv", 'echo "$ROGUE_MANAGED_AVD $ANDROID_SERIAL $ROGUE_CAPTURE $*"')
        result = subprocess.run(
            ["bash", "tools/emulator.sh", "--no-browser"],
            env=dict(os.environ, ANDROID_HOME=str(self.sdk), ROGUE_GPU="swiftshader"),
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        self.assertIn(
            "1 emulator-5554 grpc run --locked rogue-panel --port 8766 --no-browser",
            result.stdout,
        )
        self.assertFalse((self.sdk / "log").exists())

    def test_existing_panel_does_not_require_gpu_or_sdk(self):
        self.tool("systemctl", 'echo "$*"; exit 0')
        self.tool("xdg-open", 'echo "$*"')
        self.tool("dpkg-query", "echo GPU; exit 1")
        self.tool("uv", "exit 1")
        result = subprocess.run(
            ["bash", "tools/emulator.sh"],
            env=dict(os.environ, ANDROID_HOME=str(self.sdk), ROGUE_GPU="host"),
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertNotIn("GPU", result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertIn("is-active --quiet rogue-panel-grpc", result.stdout)
        self.assertTrue(result.stdout.strip().endswith("http://127.0.0.1:8766"))
        self.assertFalse((self.sdk / "log").exists())
