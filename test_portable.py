import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import portable


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.zip = self.root / "tools.zip"
        self.dest = self.root / "Папка с пробелами"
        self.path = "bin/codex.exe"
        self.expected = {self.path: hashlib.sha256(b"official").hexdigest()}

    def archive(self, name, content):
        with ZipFile(self.zip, "w") as archive:
            archive.writestr(name, content)

    def test_extract_and_repair_only_verified_files(self):
        self.archive(self.path, b"official")
        portable.restore(self.zip, self.dest, self.expected)
        exe = self.dest / self.path
        self.assertEqual(exe.read_bytes(), b"official")
        exe.write_bytes(b"corrupted")
        portable.restore(self.zip, self.dest, self.expected)
        self.assertEqual(exe.read_bytes(), b"official")

    def test_corrupted_payload_is_never_installed(self):
        self.archive(self.path, b"other")
        with self.assertRaises(RuntimeError):
            portable.restore(self.zip, self.dest, self.expected)
        self.assertFalse((self.dest / self.path).exists())

    def test_reject_paths_outside_destination(self):
        self.archive("../outside", b"official")
        with self.assertRaises(ValueError):
            portable.restore(
                self.zip, self.dest, {"../outside": self.expected[self.path]}
            )
        self.assertFalse((self.root / "outside").exists())

    def test_failed_download_keeps_existing_file(self):
        self.zip.write_bytes(b"previous")
        with patch("portable.urlopen", return_value=self.zip.open("rb")):
            with self.assertRaises(RuntimeError):
                portable.download("https://example.org/archive", "0" * 64, self.zip)
        self.assertEqual(self.zip.read_bytes(), b"previous")

    def test_phone_states(self):
        for rows, expected in [
            ("", "Подключи"),
            ("test\tunauthorized", "подтверди"),
            ("test\toffline", "Переподключи"),
            ("first\tdevice\nsecond\tdevice", "один"),
        ]:
            with self.assertRaisesRegex(RuntimeError, expected):
                portable.require_one_device("List of devices attached\n" + rows)
        portable.require_one_device("List of devices attached\ntest\tdevice\n")


class SetupTests(unittest.TestCase):
    def test_requires_explicit_consent_to_download_adb(self):
        with tempfile.TemporaryDirectory() as folder, patch(
            "portable.shutil.which", return_value=None
        ), patch("portable.download") as download, patch(
            "portable.Path.cwd", return_value=Path(folder)
        ):
            self.assertFalse(portable.prepare_adb())
            download.assert_not_called()

    def test_background_check_does_not_start_login(self):
        from wizard import Wizard

        with tempfile.TemporaryDirectory() as d, patch("wizard.prepare_tools"), patch(
            "wizard.check_ocr"
        ), patch("wizard.check_cli"), patch(
            "wizard.check_login", side_effect=RuntimeError()
        ), patch(
            "wizard.prepare_adb", return_value=False
        ), patch(
            "wizard.sign_in"
        ) as login:
            wizard = Wizard(Path(d))
            wizard.inspect("check")
            self.assertFalse(wizard.ready)
            self.assertFalse(wizard.state["login"])
            login.assert_not_called()
            self.assertFalse(wizard.state["adb"])

    def test_wizard_remembers_completion_only_when_ready(self):
        from wizard import Wizard

        with tempfile.TemporaryDirectory() as d, patch("wizard.prepare_tools"), patch(
            "wizard.check_ocr"
        ), patch("wizard.check_cli"), patch("wizard.check_login"), patch(
            "wizard.prepare_adb", return_value=True
        ), patch(
            "wizard.check_device"
        ):
            wizard = Wizard(Path(d))
            self.assertFalse(wizard.completed)
            wizard.inspect("check")
            self.assertTrue(wizard.ready)
            wizard.finish()
            self.assertTrue(Wizard(Path(d)).completed)

    def test_setup_blocks_game_until_confirmed(self):
        from dashboard import Controller, Options, HTTPException

        with tempfile.TemporaryDirectory() as d, patch(
            "dashboard.is_portable", return_value=True
        ), patch("dashboard.Thread") as thread:
            controller = Controller(Path(d) / "runs")
            with self.assertRaises(HTTPException):
                controller.start(Options(mode="elite"))
            thread.assert_not_called()
            with self.assertRaises(RuntimeError):
                controller.wizard.finish()

    def test_only_same_origin_can_launch_login(self):
        from dashboard import HTTPException, setup_action
        from starlette.requests import Request

        request = Request(
            {
                "type": "http",
                "scheme": "http",
                "path": "/setup/login",
                "headers": [
                    (b"host", b"127.0.0.1:8765"),
                    (b"origin", b"https://example.org"),
                ],
            }
        )
        with patch("dashboard.control") as control, self.assertRaises(
            HTTPException
        ) as caught:
            setup_action("login", request)
        self.assertEqual(caught.exception.status_code, 403)
        control.wizard.begin.assert_not_called()

    def test_signed_out_client_cannot_be_mistaken_for_chatgpt_login(self):
        from preflight import check_login
        from unittest.mock import Mock

        with patch(
            "preflight.subprocess.run",
            return_value=Mock(
                returncode=0, stdout="Not logged in. Use ChatGPT", stderr=""
            ),
        ), self.assertRaises(RuntimeError):
            check_login()
