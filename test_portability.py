import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bot import lock_phone
from launcher import check_login, check_phone


class PortabilityTest(unittest.TestCase):
    def test_lock_excludes_another_run_and_releases_on_close(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "phone.lock"
            with lock_phone(path):
                with self.assertRaises(RuntimeError):
                    lock_phone(path)
            with lock_phone(path):
                pass

    @patch("launcher.subprocess.run")
    def test_needs_chatgpt_login(self, run):
        for result, text in [(1, "Not logged in"), (0, "Logged in using an API key")]:
            run.return_value = subprocess.CompletedProcess([], result, "", text)
            with self.assertRaises(RuntimeError):
                check_login()
        run.return_value = subprocess.CompletedProcess(
            [], 0, "", "Logged in using ChatGPT"
        )
        check_login()

    @patch("launcher.home_title")
    def test_preflight_never_taps(self, title):
        phone = Mock()
        title.return_value = None
        with self.assertRaises(RuntimeError):
            check_phone(phone)
        title.return_value = "2-100. Atlantis XXV"
        self.assertEqual(check_phone(phone), title.return_value)
        phone.tap.assert_not_called()
