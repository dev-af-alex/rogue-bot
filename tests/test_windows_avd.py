import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call, patch

from rogue_bot.adapters.device import managed
from rogue_bot.application.autonomy import Autonomy, PreparationCancelled
from rogue_bot.bootstrap import launcher, portable

if sys.platform == "win32":
    from rogue_bot.adapters.device import windows


@unittest.skipUnless(sys.platform == "win32", "Windows dashboard")
class WindowsPanelTest(unittest.TestCase):
    def test_panel_requests_high_qos_for_itself_before_serving(self):
        with (
            patch.object(sys, "argv", ["rogue-panel", "--no-browser"]),
            patch("rogue_bot.interfaces.dashboard.create_app"),
            patch("uvicorn.Server") as server,
            patch.object(windows, "kernel32") as kernel,
        ):
            kernel.OpenProcess.return_value = 1234
            kernel.SetProcessInformation.return_value = False
            with self.assertLogs(windows.__name__, level="WARNING"):
                launcher.launch()
            kernel.OpenProcess.assert_called_once_with(0x1200, False, os.getpid())
            kernel.CloseHandle.assert_called_once_with(1234)
            server.return_value.run.assert_called_once()


@unittest.skipUnless(sys.platform == "win32", "Windows emulator")
class WindowsAVDTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sdk = root / "Мой SDK"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "ANDROID_HOME": str(self.sdk),
                    "ROGUE_MANAGED_AVD": "1",
                    "ANDROID_SERIAL": managed.SERIAL,
                    "ROGUE_CAPTURE": "grpc",
                    "LOCALAPPDATA": str(root),
                },
            )
        )
        self.avd = managed.configured()
        self.assertIsInstance(self.avd, windows.WindowsAVD)
        self.sleep = self.enterContext(patch.object(managed.time, "sleep"))
        self.sockets = self.enterContext(patch.object(windows, "listeners", return_value=set()))
        self.start = self.enterContext(patch.object(subprocess, "Popen"))
        self.kernel = self.enterContext(patch.object(windows, "kernel32"))
        self.kernel.OpenProcess.return_value = 1234
        self.launcher = self.start.return_value
        self.launcher.poll.return_value = None
        self.launcher.pid = 17
        self.child = self.enterContext(patch.object(windows.psutil, "Process")).return_value
        self.child.pid = 18
        self.child.ppid.return_value = 17
        self.child.exe.return_value = str(
            self.sdk / "emulator/qemu/windows-x86_64/qemu-system-x86_64-headless.exe"
        )
        self.child.cmdline.return_value = [
            "qemu",
            "-avd",
            "RogueLegend37",
            "-port",
            "5554",
            "-grpc",
            "8554",
            "-grpc-use-token",
            "-no-window",
        ]
        self.child.is_running.return_value = True
        self.ports = {(5554, 18), (5555, 18), (8554, 18)}
        self.avd.emulator.parent.mkdir(parents=True)
        self.avd.emulator.touch()

    def test_requires_explicit_profile_and_serial(self):
        for field, value in (("ANDROID_SERIAL", "phone"), ("ROGUE_CAPTURE", "scrcpy")):
            with patch.dict(os.environ, {field: value}), self.assertRaises(RuntimeError):
                managed.configured()
        with patch.dict(os.environ, {"ROGUE_MANAGED_AVD": "0"}):
            self.assertIsNone(managed.configured())

    def test_sdk_lookup_and_missing_emulator(self):
        adb = self.sdk / "platform-tools/adb.exe"
        adb.parent.mkdir()
        adb.touch()
        with patch.object(portable, "install_dir", return_value=self.sdk.parent):
            self.assertEqual(portable.adb_executable(), str(adb))
        del os.environ["ANDROID_HOME"]
        self.assertEqual(portable.android_sdk(), self.sdk.parent / "Android/Sdk")
        self.avd.emulator.unlink()
        with self.assertRaises(RuntimeError) as error:
            self.avd.boot(lambda: False)
        self.assertEqual(error.exception.args[0].key, "avd_sdk")
        self.start.assert_not_called()

    def test_cold_boot_waits_for_android_and_reuses_running_game(self):
        self.sockets.side_effect = [set(), self.ports]
        with (
            patch.object(
                self.avd,
                "inspect",
                side_effect=[
                    "off",
                    subprocess.TimeoutExpired("adb", 6),
                    "booting",
                    "home",
                    "home",
                    "game",
                    "game",
                ],
            ),
            patch.object(self.avd, "adb") as adb,
        ):
            self.avd.ensure(lambda: False)
            self.avd.ensure(lambda: False)
        self.start.assert_called_once()
        args = self.start.call_args.args[0]
        self.assertEqual(args[0], str(self.sdk / "emulator/emulator.exe"))
        self.assertEqual(
            args[1:8],
            ["-avd", "RogueLegend37", "-port", "5554", "-grpc", "8554", "-grpc-use-token"],
        )
        self.assertIn("-no-window", args)
        adb.assert_called_once()
        self.assertIn("am", adb.call_args.args)

    def boot_args(self):
        self.sockets.side_effect = [set(), self.ports]
        with patch.object(self.avd, "inspect", return_value="home"):
            self.avd.boot(lambda: False)
        return self.start.call_args.args[0]

    def test_launch_reserves_more_guest_memory_for_scene_changes(self):
        args = self.boot_args()
        self.assertIn("-memory", args)
        self.assertEqual(args[args.index("-memory") + 1], "8192")
        self.assertEqual(args.count("-memory"), 1)

    def test_launch_uses_host_gpu_by_default(self):
        os.environ.pop("ROGUE_GPU", None)
        args = self.boot_args()
        self.assertEqual(args.count("-gpu"), 1)
        self.assertEqual(args[args.index("-gpu") + 1], "host")

    def test_launch_allows_swiftshader_fallback(self):
        os.environ["ROGUE_GPU"] = "swiftshader"
        args = self.boot_args()
        self.assertEqual(args.count("-gpu"), 1)
        self.assertEqual(args[args.index("-gpu") + 1], "swiftshader")
        self.assertNotIn("host", args)

    def test_invalid_gpu_never_starts_emulator(self):
        os.environ["ROGUE_GPU"] = "other"
        with self.assertRaises(RuntimeError) as error:
            self.avd.boot(lambda: False)
        self.assertEqual(error.exception.args[0].key, "avd_gpu")
        self.start.assert_not_called()

    def test_only_owned_qemu_gets_high_qos_and_keeps_timer_policy(self):
        def read_policy(handle, kind, output, size):
            self.assertEqual((handle, kind, size), (1234, 4, 12))
            output._obj.ControlMask = 5
            output._obj.StateMask = 5
            return True

        self.kernel.GetProcessInformation.side_effect = read_policy
        self.boot_args()
        self.kernel.OpenProcess.assert_called_once_with(0x1200, False, 18)
        handle, kind, data, size = self.kernel.SetProcessInformation.call_args.args
        self.assertEqual((handle, kind, size), (1234, 4, 12))
        policy = data._obj
        self.assertEqual((policy.Version, policy.ControlMask, policy.StateMask), (1, 5, 4))
        self.kernel.CloseHandle.assert_called_once_with(1234)

    def test_unsupported_qos_does_not_fail_boot_or_leak_handle(self):
        self.kernel.SetProcessInformation.return_value = False
        with self.assertLogs(windows.__name__, level="WARNING"):
            self.boot_args()
        self.kernel.CloseHandle.assert_called_once_with(1234)

    def test_exited_process_cannot_pass_qos_to_reused_pid(self):
        self.child.is_running.side_effect = [True, False]
        self.boot_args()
        self.kernel.SetProcessInformation.assert_not_called()
        self.kernel.CloseHandle.assert_called_once_with(1234)

    def test_cancel_after_android_boot_skips_qos(self):
        self.sockets.side_effect = [set(), self.ports]
        with patch.object(self.avd, "inspect", return_value="home"):
            self.avd.boot(lambda: self.child.is_running.called)
        self.kernel.OpenProcess.assert_not_called()

    def test_slow_game_load_allows_late_menu_without_input(self):
        phone = Mock(serial=managed.SERIAL, mode="grpc-rgb")
        automation = Autonomy(self.avd, lambda: False, Mock())
        with (
            patch("rogue_bot.application.autonomy.time") as clock,
            patch("rogue_bot.application.autonomy.entry_screen") as menu,
        ):
            clock.monotonic.side_effect = [0, 1, 105]
            menu.side_effect = [None, {"screen": "home"}]
            automation.prepare(phone, 82, playing=False)
        self.assertEqual(phone.frame.call_count, 2)
        phone.tap.assert_not_called()

    def test_stop_during_slow_load_cancels_before_next_frame(self):
        phone = Mock(serial=managed.SERIAL, mode="grpc-rgb")
        stop = Event()
        phone.frame.side_effect = stop.set
        automation = Autonomy(self.avd, stop.is_set, Mock())
        with (
            patch("rogue_bot.application.autonomy.entry_screen", return_value=None),
            self.assertRaises(PreparationCancelled),
        ):
            automation.prepare(phone, 82, playing=False)
        phone.frame.assert_called_once()
        phone.tap.assert_not_called()

    def test_setup_only_lists_profiles_and_requires_the_exact_name(self):
        with patch.object(subprocess, "check_output") as listing:
            listing.return_value = b"Pixel_7\r\nRogueLegend37-test\r\n"
            with self.assertRaises(RuntimeError) as error:
                self.avd.check_installation()
            self.assertEqual(error.exception.args[0].key, "avd_missing")
            listing.return_value = b"Pixel_7\r\nRogueLegend37\r\n"
            self.avd.check_installation()
            self.assertEqual(listing.call_args.args[0], [str(self.avd.emulator), "-list-avds"])
        self.start.assert_not_called()

    def test_cancel_before_and_during_boot_never_kills_or_opens_game(self):
        self.avd.boot(lambda: True)
        self.start.assert_not_called()
        with (
            patch.object(self.avd, "inspect", return_value="booting"),
            patch.object(self.avd, "adb") as adb,
        ):
            self.avd.boot(lambda: self.sleep.called)
        self.start.assert_called_once()
        self.launcher.terminate.assert_not_called()
        adb.assert_not_called()
        self.kernel.OpenProcess.assert_not_called()

    def test_timeout_and_early_process_exit(self):
        with (
            patch.object(managed.time, "monotonic", side_effect=[0, 301]),
            self.assertRaises(RuntimeError),
        ):
            self.avd.boot(lambda: False)
        self.launcher.poll.return_value = 1
        with self.assertRaises(RuntimeError):
            self.avd.boot(lambda: False)

    def test_device_states_and_details_never_start_capture(self):
        with (
            patch.object(managed, "output", return_value="emulator-5554\tdevice"),
            patch.object(self.avd, "adb") as adb,
            patch.object(managed.capture, "acquire") as acquire,
        ):
            for name in ("", "KO: emulator not running", "error: closed"):
                adb.return_value = name
                self.assertEqual(self.avd.snapshot(), dict(state="unavailable", owned=False))
            adb.side_effect = ["RogueLegend37\nOK", "0"]
            self.assertEqual(self.avd.inspect(), "booting")
            for package, state in (
                ("com.android.launcher3", "home"),
                ("com.pockethaven.roguelegend", "game"),
                ("com.android.settings", "other"),
            ):
                adb.side_effect = [
                    "RogueLegend37\nOK",
                    "1",
                    f"Window{{u0 {package}/.Activity}}",
                    "GLES: GPU",
                    "1272x2772",
                ]
                self.assertEqual(
                    self.avd.snapshot(True),
                    dict(
                        state=state,
                        owned=False,
                        renderer="GLES: GPU",
                        size="1272x2772",
                        capture=None,
                    ),
                )
            acquire.assert_not_called()
        self.start.assert_not_called()

    def test_phone_is_ignored_and_foreign_avd_only_gets_identity_query(self):
        with (
            patch.object(managed, "adb_executable", return_value="adb"),
            patch.object(managed, "output") as output,
        ):
            phone = "List of devices attached\nphone\tdevice"
            output.return_value = phone
            self.assertEqual(self.avd.inspect(), "off")
            output.return_value = phone + "\nemulator-5554\toffline"
            self.assertEqual(self.avd.inspect(), "unavailable")
            output.reset_mock()
            output.side_effect = [phone + "\nemulator-5554\tdevice", "Pixel_7\nOK"] * 2
            with self.assertRaises(RuntimeError):
                self.avd.ensure(lambda: False, explicit=True)
            with self.assertRaises(RuntimeError):
                self.avd.shutdown()
            self.assertEqual(
                output.call_args_list,
                [
                    call("adb", "devices"),
                    call("adb", "-s", "emulator-5554", "emu", "avd", "name", timeout=6),
                ]
                * 2,
            )
        self.start.assert_not_called()

    def test_same_name_does_not_authorize_power(self):
        self.sockets.return_value = self.ports
        with (
            patch.object(self.avd, "inspect", return_value="game"),
            patch.object(self.avd, "adb") as adb,
        ):
            with self.assertRaises(RuntimeError):
                self.avd.shutdown()
            self.avd.launcher = self.launcher
            self.assertTrue(self.avd.owned())
            for name, value in [
                ("ppid", 42),
                ("exe", "other.exe"),
                ("is_running", False),
                ("cmdline", ["-avd", "RogueLegend37", "-port"]),
            ]:
                with (
                    patch.object(self.child, name, return_value=value),
                    self.assertRaises(RuntimeError),
                ):
                    self.avd.shutdown()
            self.sockets.return_value = {(5554, 19), (5555, 18), (8554, 18)}
            with self.assertRaises(RuntimeError):
                self.avd.shutdown()
            adb.assert_not_called()

    def test_owner_is_checked_again_if_port_pid_changes_before_shutdown(self):
        self.avd.launcher = self.launcher
        changed = {(5554, 18), (5555, 18), (8554, 99)}
        self.sockets.side_effect = [self.ports, changed]
        with (
            patch.object(self.avd, "inspect", return_value="game"),
            patch.object(self.avd, "adb") as adb,
        ):
            self.assertTrue(self.avd.snapshot()["owned"])
            self.assertEqual(self.sockets.call_count, 1)
            with self.assertRaises(RuntimeError):
                self.avd.shutdown()
            self.assertEqual(self.sockets.call_count, 2)
            adb.assert_not_called()

    def test_shutdown_waits_for_process_ports_and_adb_after_single_kill(self):
        self.avd.launcher = self.launcher
        self.sockets.side_effect = [self.ports, {(5554, 18)}, set()]
        self.launcher.poll.side_effect = [None, None, None, 0, 0, 0]
        self.child.is_running.side_effect = [True, True, False, False]
        with (
            patch.object(self.avd, "inspect", side_effect=["home", "off"]),
            patch.object(self.avd, "adb") as adb,
        ):
            self.avd.shutdown()
        adb.assert_called_once_with("emu", "kill")
        self.assertEqual(self.sleep.call_count, 3)
