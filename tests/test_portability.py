import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.application.controller import check_phone
from rogue_bot.bootstrap.preflight import check_login


class PortabilityTest(unittest.TestCase):
    def test_lock_excludes_another_run_and_releases_on_close(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "phone.lock"
            with lock_phone(path):
                with self.assertRaises(RuntimeError):
                    lock_phone(path)
            with lock_phone(path):
                pass

    def test_lock_between_processes(self):
        script = """import sys
from rogue_bot.adapters.device.lock import lock_phone
try:
    lock_phone(sys.argv[1]).close()
except RuntimeError:
    sys.exit(7)
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "phone.lock"

            def acquire():
                return subprocess.run(
                    [sys.executable, "-c", script, str(path)], timeout=10
                ).returncode

            with lock_phone(path):
                self.assertEqual(acquire(), 7)
            self.assertEqual(acquire(), 0)

    @patch("rogue_bot.bootstrap.preflight.subprocess.run")
    def test_codex_requires_chatgpt_login(self, run):
        for result, text in [(1, "Not logged in"), (0, "Logged in using an API key")]:
            run.return_value = subprocess.CompletedProcess([], result, "", text)
            with self.assertRaises(RuntimeError):
                check_login()
        run.return_value = subprocess.CompletedProcess([], 0, "", "Logged in using ChatGPT")
        check_login()

    @patch("rogue_bot.application.controller.entry_screen")
    def test_preflight_never_taps(self, title):
        phone = Mock()
        title.return_value = None
        with self.assertRaises(RuntimeError):
            check_phone(phone, 82)
        title.return_value = {"screen": "home", "mode": "adventure"}
        self.assertEqual(check_phone(phone, 82), title.return_value)
        phone.tap.assert_not_called()
