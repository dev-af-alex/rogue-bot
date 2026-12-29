import hashlib
import os
import runpy
import tempfile
import unittest
from importlib.metadata import distribution
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from rogue_bot.bootstrap import portable


class GrpcRootsTests(unittest.TestCase):
    def setUp(self):
        script = Path(__file__).resolve().parents[1] / "packaging/package_windows.py"
        self.check_public_file = runpy.run_path(str(script))["check_public_file"]
        relative = Path("grpc/_cython/_credentials/roots.pem")
        self.original = distribution("grpcio").locate_file(relative)
        self.lf_bundle = self.original.read_bytes().replace(b"\r\n", b"\n")
        self.archive_path = "_internal" / relative
        self.bundle = Path(self.enterContext(tempfile.TemporaryDirectory())) / "roots.pem"

    def test_accepts_installed_bundle_only_at_the_pyinstaller_path(self):
        self.check_public_file(self.original, self.archive_path)
        with self.assertRaises(RuntimeError):
            self.check_public_file(self.original, Path("roots.pem"))

    def test_accepts_both_lf_and_crlf_bundles(self):
        for ending in (b"\n", b"\r\n"):
            with self.subTest(ending=ending):
                self.bundle.write_bytes(self.lf_bundle.replace(b"\n", ending))
                self.check_public_file(self.bundle, self.archive_path)

    def test_rejects_modified_content(self):
        self.bundle.write_bytes(self.lf_bundle + b"extra")
        with self.assertRaises(RuntimeError):
            self.check_public_file(self.bundle, self.archive_path)

    def test_rejects_mixed_line_endings(self):
        self.bundle.write_bytes(self.lf_bundle.replace(b"\n", b"\r\n", 1))
        with self.assertRaises(RuntimeError):
            self.check_public_file(self.bundle, self.archive_path)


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
            portable.restore(self.zip, self.dest, {"../outside": self.expected[self.path]})
        self.assertFalse((self.root / "outside").exists())

    def test_stream_interruption_keeps_previous_tool_at_block_boundaries(self):
        target = self.root / "tool.exe"
        target.write_bytes(b"old")
        for length in (0, 2**20 - 1, 2**20, 2**20 + 1):
            stream = Mock()
            stream.read.side_effect = [b"x" * length, OSError("interrupted")]
            with self.subTest(length=length), self.assertRaises((OSError, RuntimeError)):
                portable.install_stream(stream, target, "0" * 64)
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(list(self.root.iterdir()), [target])

    def test_failed_download_keeps_existing_file(self):
        self.zip.write_bytes(b"previous")
        with patch("rogue_bot.bootstrap.portable.urlopen", return_value=self.zip.open("rb")):
            with self.assertRaises(RuntimeError):
                portable.download("https://example.org/archive", "0" * 64, self.zip)
        self.assertEqual(self.zip.read_bytes(), b"previous")

    def test_check_only_selected_serial(self):
        with (
            patch.dict(os.environ, ANDROID_SERIAL="emulator-5554"),
            patch.object(portable, "adb_executable", return_value="adb"),
            patch.object(portable.subprocess, "run") as devices,
        ):
            devices.return_value.stdout = b"phone\tdevice\nemulator-5554\tdevice\n"
            portable.check_device()
            devices.return_value.stdout = b"phone\tdevice\nemulator-55540\tdevice\n"
            with self.assertRaisesRegex(RuntimeError, "Connect the phone"):
                portable.check_device()

    def test_phone_states(self):
        for rows, expected in [
            ("", "Connect the phone"),
            ("test\tunauthorized", "authorize"),
            ("test\toffline", "Reconnect"),
            ("first\tdevice\nsecond\tdevice", "only one phone"),
        ]:
            with self.assertRaisesRegex(RuntimeError, expected):
                portable.require_one_device("List of devices attached\n" + rows)
        portable.require_one_device("List of devices attached\ntest\tdevice\n")


class SetupTests(unittest.TestCase):
    def test_managed_setup_checks_installed_avd_without_boot_or_connected_device(self):
        from unittest.mock import Mock

        from rogue_bot.application.controller import Controller

        with (
            tempfile.TemporaryDirectory() as folder,
            patch("rogue_bot.application.controller.is_portable", return_value=True),
            patch("rogue_bot.bootstrap.wizard.prepare_tools"),
            patch("rogue_bot.bootstrap.wizard.check_video"),
            patch("rogue_bot.bootstrap.wizard.check_ocr"),
            patch("rogue_bot.bootstrap.wizard.prepare_adb", return_value=True),
            patch("rogue_bot.bootstrap.wizard.check_device") as connected,
        ):
            device = Mock()
            root = Path(folder) / "series"
            wizard = Controller(root, device=device).wizard
            wizard.inspect("check")
            connected.assert_not_called()
            device.check_installation.assert_called_once_with()
            device.ensure.assert_not_called()
            self.assertTrue(wizard.ready)
            self.assertTrue(wizard.snapshot()["managed"])
            self.assertNotIn("device", wizard.state)
            wizard.finish()
            phone = Controller(root).wizard
            self.assertFalse(phone.completed)
            connected.side_effect = RuntimeError("offline")
            with self.assertRaises(RuntimeError):
                phone.inspect("check")
            self.assertFalse(phone.ready)
            device.check_installation.side_effect = RuntimeError("missing")
            with self.assertRaises(RuntimeError):
                wizard.inspect("check")
            self.assertFalse(wizard.ready)

    def test_wizard_preserves_error_key_for_localization(self):
        from rogue_bot.bootstrap.wizard import Wizard

        with tempfile.TemporaryDirectory() as folder:
            wizard = Wizard(Path(folder))
            with self.assertRaisesRegex(RuntimeError, "authorize USB debugging") as raised:
                portable.require_one_device("test\tunauthorized")
            with patch.object(wizard, "inspect", side_effect=raised.exception):
                wizard._worker("check")
            self.assertEqual(wizard.error, {"key": "errors.unauthorized", "params": {}})

    def test_requires_explicit_consent_to_download_adb(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(portable, "adb_executable", return_value=None),
            patch("rogue_bot.bootstrap.portable.download") as download,
            patch("rogue_bot.bootstrap.portable.data_dir", return_value=Path(folder)),
        ):
            self.assertFalse(portable.prepare_adb())
            download.assert_not_called()

    def test_background_check_does_not_start_login(self):
        from rogue_bot.bootstrap.wizard import Wizard

        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.bootstrap.wizard.prepare_tools"),
            patch("rogue_bot.bootstrap.wizard.check_ocr"),
            patch("rogue_bot.bootstrap.wizard.check_cli"),
            patch(
                "rogue_bot.bootstrap.wizard.check_login", side_effect=RuntimeError()
            ) as wizard_login,
            patch("rogue_bot.bootstrap.wizard.prepare_adb", return_value=False),
            patch("rogue_bot.bootstrap.wizard.sign_in") as login,
        ):
            wizard = Wizard(Path(d))
            wizard.inspect("check")
            self.assertFalse(wizard.ready)
            self.assertNotIn("login", wizard.state)
            wizard_login.assert_not_called()
            login.assert_not_called()
            self.assertFalse(wizard.state["adb"])

    def test_wizard_remembers_completion_only_when_ready(self):
        from rogue_bot.bootstrap.wizard import Wizard

        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.bootstrap.wizard.prepare_tools"),
            patch("rogue_bot.bootstrap.wizard.check_ocr"),
            patch("rogue_bot.bootstrap.wizard.check_cli"),
            patch("rogue_bot.bootstrap.wizard.check_login"),
            patch("rogue_bot.bootstrap.wizard.prepare_adb", return_value=True),
            patch("rogue_bot.bootstrap.wizard.check_device"),
        ):
            wizard = Wizard(Path(d))
            self.assertFalse(wizard.completed)
            wizard.inspect("check")
            self.assertTrue(wizard.ready)
            wizard.finish()
            self.assertTrue(Wizard(Path(d)).completed)

    def test_setup_blocks_game_until_confirmed(self):
        from rogue_bot.application.controller import Controller, SessionConflict
        from rogue_bot.bootstrap.config import Options

        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.is_portable", return_value=True),
            patch("rogue_bot.application.controller.Thread") as thread,
        ):
            controller = Controller(Path(d) / "series")
            with self.assertRaises(SessionConflict):
                controller.start(Options(mode="elite"))
            thread.assert_not_called()
            with self.assertRaises(RuntimeError):
                controller.wizard.finish()

    def test_device_commands_require_setup_before_launch_but_allow_shutdown(self):
        from unittest.mock import Mock

        from rogue_bot.application.controller import Controller, SessionConflict

        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.is_portable", return_value=True),
            patch("rogue_bot.application.controller.Thread") as thread,
        ):
            controller = Controller(Path(d) / "series", device=Mock())
            for action in ("start", "restart"):
                with self.assertRaises(SessionConflict):
                    controller.device_command(action)
            thread.assert_not_called()
            controller.device_command("stop")
            thread.assert_called_once()

    def test_only_same_origin_can_launch_login(self):
        from starlette.requests import Request

        from rogue_bot.interfaces.dashboard import HTTPException, setup_action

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
        with self.assertRaises(HTTPException) as caught:
            setup_action("login", request)
        self.assertEqual(caught.exception.status_code, 403)

    def test_signed_out_client_cannot_be_mistaken_for_chatgpt_login(self):
        from unittest.mock import Mock

        from rogue_bot.bootstrap.preflight import check_login

        with (
            patch(
                "rogue_bot.bootstrap.preflight.subprocess.run",
                return_value=Mock(returncode=0, stdout="Not logged in. Use ChatGPT", stderr=""),
            ),
            self.assertRaises(RuntimeError),
        ):
            check_login()
