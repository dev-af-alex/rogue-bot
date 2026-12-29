import subprocess
import time
import unittest
from itertools import count
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device import managed
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.storage import journal
from rogue_bot.application.autonomy import Autonomy
from rogue_bot.application.controller import Controller, SessionConflict
from rogue_bot.application.device_errors import TransportInterrupted
from rogue_bot.bootstrap.config import Options
from rogue_bot.bootstrap.messages import Message
from tests.support import make_session


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.run_bot = run = make_session(self)
        self.device = Mock(game_screen_timeout=managed.ManagedAVD.game_screen_timeout)
        self.report = Mock()
        self.automation = Autonomy(self.device, lambda: False, self.report)
        run.recover = self.automation.recover
        run.phone.source = None
        run.phone.serial = managed.SERIAL
        run.phone.mode = "grpc"
        self.menu = self.enterContext(
            patch(
                "rogue_bot.application.autonomy.entry_screen", return_value={"screen": "home"}
            )
        )

    def test_disconnect_rechecks_state_in_same_run(self):
        run = self.run_bot
        run.series.phase = "playing"
        run.series.attempt.skills.add("Test")
        self.menu.return_value = None

        def step():
            if not self.automation.attempts:
                raise TransportInterrupted(Message("grpc_error", error="UNAVAILABLE"))
            run.series.phase = "done"

        with (
            patch.object(run, "step", side_effect=step),
            patch("rogue_bot.application.autonomy.local", return_value={"screen": "skills"}),
        ):
            run.play()
        self.device.ensure.assert_called_once()
        run.phone.close.assert_called_once()
        self.assertEqual(run.series.attempt.skills, {"Test"})
        self.assertEqual(run.db.execute("SELECT COUNT(*) FROM launches").fetchone()[0], 1)
        run.phone.tap.assert_not_called()

    def test_recovery_requires_no_pending_receipt_at_each_boundary(self):
        from tests.support import Clock

        run = self.run_bot
        clock = Clock(10)
        run.clock = clock
        run.budget.deadline = 300
        run.series.phase = "playing"
        run.budget.last_action = 5
        dropped = TransportInterrupted(Message("stream_lost"))

        def lose_after_verification(*args, **kwargs):
            clock.advance(2)
            journal.begin_input(run.db, "tap.png", "camp")
            raise dropped

        with patch.object(self.automation, "wait_screen", side_effect=lose_after_verification):
            with self.assertRaises(RuntimeError) as error:
                self.automation.recover(run, dropped)
        self.assertEqual(error.exception.args[0].key, "input_unknown")
        self.assertEqual(self.automation.attempts, 1)
        self.assertEqual((run.budget.deadline, run.budget.last_action), (300, 5))
        self.assertTrue(journal.input_pending(run.db))
        with self.assertRaises(RuntimeError):
            self.automation.recover(run, dropped)
        self.device.ensure.assert_called_once()
        run.phone.tap.assert_not_called()

    def test_never_retry_uncertain_input(self):
        run = self.run_bot
        journal.begin_input(run.db, "start", "home")
        with (
            patch.object(run, "step", side_effect=subprocess.TimeoutExpired("adb", 3)),
            self.assertRaises(RuntimeError) as error,
        ):
            run.play()
        self.assertEqual(error.exception.args[0].key, "input_unknown")
        self.device.ensure.assert_not_called()

    def test_managed_lock_covers_preflight_recovery_and_optional_shutdown(self):
        root = self.run_bot.folder
        path = root / "phone.lock"
        controller = Controller(root, device=self.device)
        controller.shutdown_after = True
        phone = self.run_bot.phone
        seen = []

        def verify_lock(*args, **kwargs):
            with self.assertRaises(RuntimeError):
                with lock_phone(path):
                    pass
            seen.append(controller.status)

        def step(run):
            if not controller.recoveries:
                run.series.completed = 3
                run.series.phase = "returning"
                run.series.attempt.skills.add("Test")
                run.budget.deadline = 1e12
                raise TransportInterrupted(Message("grpc_error", error="UNAVAILABLE"))
            self.assertEqual(run.series.completed, 3)
            self.assertEqual(run.series.attempt.skills, {"Test"})
            self.assertEqual(run.budget.deadline, 1e12)
            run.series.phase = "done"

        self.device.ensure.side_effect = self.device.shutdown.side_effect = verify_lock
        with (
            patch("rogue_bot.application.controller.data_dir", return_value=root),
            patch("rogue_bot.application.controller.check_components", side_effect=verify_lock),
            patch("rogue_bot.application.controller.Phone", return_value=phone),
            patch("rogue_bot.application.session.Run.step", step),
        ):
            for mode in ("adventure", "elite"):
                seen.clear()
                controller.status = "checking"
                controller.recoveries = 0
                controller.folder = root / mode
                controller._worker(controller.folder, Options(mode=mode, runs=4))
                self.assertEqual(controller.status, "done", controller.error)
                self.assertEqual(seen, ["checking", "checking", "recovering", "powering_off"])
                with lock_phone(path), journal.reader(controller.folder) as db:
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM launches").fetchone(), (1,)
                    )
                    self.assertFalse(journal.input_pending(db))
        phone.tap.assert_not_called()

    def test_fishing_requires_manual_recovery(self):
        self.run_bot.series.mode = "fishing"
        with self.assertRaises(RuntimeError):
            self.automation.recover(self.run_bot, TransportInterrupted(Message("stream_lost")))
        self.device.ensure.assert_not_called()
        self.run_bot.phone.tap.assert_not_called()

    def test_ten_adventures_end_in_one_journal_before_power_off(self):
        root = self.run_bot.folder
        phone = self.run_bot.phone
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        controller = Controller(root, device=self.device)
        controller.folder = root / "ten"
        controller.shutdown_after = True
        clock = Mock(wraps=time)
        clock.monotonic.side_effect = count(step=3).__next__
        home = {"screen": "home", "mode": "adventure"}

        def verify_shutdown():
            with journal.reader(controller.folder) as db:
                actions = [action for _, action in journal.actions(db)]
                self.assertEqual(actions, ["home", "victory"] * 10 + ["done"])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM inputs").fetchone(), (20,))
                self.assertFalse(journal.input_pending(db))
                self.assertEqual(
                    db.execute("SELECT requested FROM launches").fetchall(), [(10,)]
                )

        self.device.shutdown.side_effect = verify_shutdown
        with (
            patch("rogue_bot.application.controller.data_dir", return_value=root),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone", return_value=phone),
            patch("rogue_bot.application.session.time", clock),
            patch("rogue_bot.application.recognition.entry_screen", return_value=home),
            patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=home),
            patch(
                "rogue_bot.application.recognition.local", return_value={"screen": "victory"}
            ),
            patch("rogue_bot.application.planning.continue_point", return_value=(159, 575)),
            patch("rogue_bot.application.session_journal.print"),
        ):
            controller._worker(controller.folder, Options(mode="adventure", runs=10))
        self.assertEqual(controller.status, "done", controller.error)
        self.assertEqual(phone.tap.call_count, 20)
        self.device.shutdown.assert_called_once_with()

    def test_failure_leaves_game_open_and_pending_input_blocks_replay(self):
        root = self.run_bot.folder
        controller = Controller(root, device=self.device)
        controller.folder = root / "failed"
        controller.shutdown_after = True

        def interrupted(run):
            journal.begin_input(run.db, "uncertain.png", "home")
            raise subprocess.TimeoutExpired("adb", 1)

        with (
            patch("rogue_bot.application.controller.data_dir", return_value=root),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone", return_value=self.run_bot.phone),
            patch("rogue_bot.application.session.Run.step", interrupted),
        ):
            controller._worker(controller.folder, Options(mode="adventure"))
        self.assertEqual(controller.error, Message("input_unknown").payload())
        self.assertEqual(self.device.ensure.call_count, 1)
        self.device.shutdown.assert_not_called()
        with lock_phone(root / "phone.lock"), journal.reader(controller.folder) as db:
            self.assertTrue(journal.input_pending(db))

    def test_cancel_during_recovery_never_reopens_a_stream(self):
        self.automation.cancelled = lambda: self.device.ensure.called
        self.automation.recover(self.run_bot, TransportInterrupted(Message("stream_lost")))
        self.run_bot.phone.frame.assert_not_called()
        self.report.assert_called_once_with("recovering", 1)

    def test_recovery_closes_verified_notice_and_still_requires_the_same_run(self):
        run = self.run_bot
        run.series.phase = "playing"
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        notice = {"screen": "notice", "footer_y": 623}
        self.menu.side_effect = [notice, {"screen": "home"}]
        with (
            patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=notice),
            patch("rogue_bot.application.autonomy.time.sleep"),
            self.assertRaises(RuntimeError) as error,
        ):
            run.recover(run, TransportInterrupted(Message("foreground")))
        self.assertEqual(error.exception.args[0].key, "resume_run")
        run.phone.tap.assert_called_once_with(
            (159, 623), False, cancelled=run.executor.cancelled
        )
        self.assertEqual(list(journal.actions(run.db)), [(notice, "close_notice")])
        self.assertFalse(journal.input_pending(run.db))
        self.assertEqual(run.series.phase, "playing")

    def test_recovery_cancels_stale_notice_then_accepts_actual_board(self):
        run = self.run_bot
        run.series.phase = "playing"
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        self.menu.side_effect = [{"screen": "notice"}, None]
        with (
            patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=None),
            patch("rogue_bot.application.autonomy.time.sleep"),
            patch("rogue_bot.application.autonomy.local", return_value={"screen": "roll"}),
        ):
            run.recover(run, TransportInterrupted(Message("foreground")))
        run.phone.tap.assert_not_called()
        self.assertFalse(journal.input_pending(run.db))

    def test_lost_notice_receipt_blocks_another_reconnect(self):
        run = self.run_bot
        run.series.phase = "playing"
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        run.phone.tap.side_effect = subprocess.TimeoutExpired("adb", 3)
        self.menu.return_value = {"screen": "notice"}
        with (
            patch(
                "rogue_bot.adapters.vision.verification.entry_screen",
                return_value=self.menu.return_value,
            ),
            self.assertRaises(RuntimeError) as error,
        ):
            run.recover(run, TransportInterrupted(Message("foreground")))
        self.assertEqual(error.exception.args[0].key, "input_unknown")
        self.assertTrue(journal.input_pending(run.db))
        run.phone.tap.assert_called_once()
        self.device.ensure.assert_called_once()

    def test_never_start_again_after_return_to_menu(self):
        run = self.run_bot
        run.series.phase = "playing"
        with self.assertRaises(RuntimeError) as error:
            run.recover(run, TransportInterrupted(Message("foreground")))
        self.assertEqual(error.exception.args[0].key, "resume_run")
        run.phone.tap.assert_not_called()

    def test_linux_menu_wait_still_ends_at_75_seconds(self):
        phone = self.run_bot.phone
        self.menu.side_effect = [None, {"screen": "home"}]
        with (
            patch("rogue_bot.application.autonomy.time") as clock,
            self.assertRaises(RuntimeError) as error,
        ):
            clock.monotonic.side_effect = [0, 74, 75]
            self.automation.wait_screen(phone, 82, playing=False)
        self.assertEqual(error.exception.args[0].key, "entry_screen")
        phone.frame.assert_called_once()
        phone.tap.assert_not_called()

    def test_blank_wait_does_not_confirm_a_playing_run(self):
        self.menu.return_value = None
        with (
            patch("rogue_bot.application.autonomy.time.sleep"),
            patch(
                "rogue_bot.application.autonomy.local",
                side_effect=[{"screen": "wait"}, {"screen": "home"}],
            ),
            self.assertRaises(RuntimeError) as error,
        ):
            self.automation.wait_screen(self.run_bot.phone, 82, playing=True)
        self.assertEqual(error.exception.args[0].key, "resume_run")

    def test_localized_error_does_not_authorize_recovery(self):
        for diagnostic in (Message("grpc_error", error="UNAVAILABLE"), Message("foreground")):
            with self.subTest(diagnostic=diagnostic), self.assertRaises(RuntimeError):
                self.automation.recover(self.run_bot, RuntimeError(diagnostic))
        self.device.ensure.assert_not_called()

    def test_bounded_and_only_for_transport_errors(self):
        run = self.run_bot
        for reason in [
            Message("no_transition", action="home"),
            Message("grpc_error", error="UNAUTHENTICATED"),
            Message("elite_cost"),
        ]:
            with self.assertRaises(RuntimeError):
                run.recover(run, RuntimeError(reason))
        self.device.ensure.assert_not_called()
        with (
            patch.object(run, "step", side_effect=TransportInterrupted(Message("no_frame"))),
            self.assertRaises(RuntimeError),
        ):
            run.play()
        self.assertEqual(self.device.ensure.call_count, 2)

    def test_start_then_shutdown_only_after_done(self):
        run = self.run_bot
        controller = Controller(run.folder)
        controller.device = self.device
        controller.shutdown_after = True
        with (
            patch("rogue_bot.application.controller.lock_phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.create_run", return_value=run),
        ):
            for phase in ["playing", "done"]:
                run.series.phase = phase
                with patch.object(run, "play"), patch.object(run, "close"):
                    controller._worker(run.folder, Options(mode="adventure"))
                self.assertEqual(self.device.shutdown.call_count, int(phase == "done"))
        self.assertEqual(self.device.ensure.call_count, 2)

    def test_block_power_during_series_or_view(self):
        c = Controller(self.run_bot.folder)
        c.device = self.device
        c.status = "recovering"
        with self.assertRaises(SessionConflict):
            c.device_command("stop")
        c.status = "idle"
        c.attach(Mock(manual=False))
        with self.assertRaises(SessionConflict):
            c.device_command("restart")

    def test_foreign_avd_never_receives_commands(self):
        avd = managed.ManagedAVD()
        with (
            patch.object(avd, "inspect", return_value="foreign"),
            patch.object(avd, "adb") as adb,
        ):
            with self.assertRaises(RuntimeError):
                avd.ensure(lambda: False)
            with self.assertRaises(RuntimeError):
                avd.shutdown()
            adb.assert_not_called()

    def test_disconnect_during_shutdown_requires_confirmation(self):
        avd = managed.ManagedAVD()
        with (
            patch.object(avd, "snapshot", return_value={"owned": True}),
            patch.object(
                avd, "adb", side_effect=subprocess.CalledProcessError(1, "adb")
            ) as adb,
            patch("rogue_bot.adapters.device.managed.unit_pid", return_value=0),
            patch.object(
                avd, "inspect", side_effect=[subprocess.CalledProcessError(1, "adb"), "off"]
            ),
            patch("rogue_bot.adapters.device.managed.time.sleep"),
        ):
            avd.shutdown()
            adb.assert_called_once_with("emu", "kill")

    def test_stop_during_boot_never_creates_a_game_session(self):
        controller = Controller(self.run_bot.folder)
        controller.device = self.device
        controller.folder = self.run_bot.folder
        controller.status = "checking"
        self.device.ensure.side_effect = lambda cancelled: controller.stop()
        with (
            patch("rogue_bot.application.controller.lock_phone") as lock,
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone") as phone,
        ):
            controller._worker(controller.folder, Options(mode="adventure"))
            phone.assert_not_called()
            lock.return_value.close.assert_called_once()
        self.assertEqual(controller.status, "stopped")
        self.device.shutdown.assert_not_called()

    def test_cancellation_during_readiness_must_not_record_join(self):
        from rogue_bot.application.controller import create_run

        run = self.run_bot
        self.automation.cancelled = lambda: True
        with patch("rogue_bot.application.controller.Run") as factory:
            with self.assertRaises(RuntimeError):
                create_run(
                    run.folder,
                    Options(mode="adventure", join=True),
                    run.phone,
                    run.recorder,
                    resume=False,
                    autonomy=self.automation,
                )
            factory.assert_not_called()
        run.phone.frame.assert_not_called()

    def test_new_reader_survives_old_viewer_disconnecting(self):
        from rogue_bot.adapters.device import capture

        with patch.object(capture, "Thread") as thread, patch.object(capture, "_source", None):
            thread.return_value.ident = 1
            old = capture.acquire(managed.SERIAL, mode="grpc")
            viewer = capture.acquire(managed.SERIAL, mode="grpc")
            old.frames.publish(None, 1)
            capture.retire(old)
            self.assertFalse(old.running)
            self.assertIsNone(old.frames.latest)
            capture.release(old)
            current = capture.acquire(managed.SERIAL, mode="grpc")
            capture.release(viewer)
            self.assertIs(capture._source, current)
            self.assertTrue(current.running)
            capture.release(current)

    def test_diagnostics_do_not_start_capture_and_reset_on_reconnect(self):
        from rogue_bot.adapters.device import capture

        with patch.object(capture, "_source", None):
            self.assertIsNone(capture.diagnostics(managed.SERIAL))
        source = capture.Source(managed.SERIAL, "grpc")
        with (
            patch.object(capture, "_source", source),
            patch.object(capture.time, "monotonic", return_value=3),
        ):
            for ts in [1.1, 2.1, 2.975]:
                source.frames.publish(None, ts)
            self.assertEqual(
                capture.diagnostics(managed.SERIAL),
                dict(fps=2, ms=25, transport="grpc", resets=0, overwrites=0, fallbacks=0),
            )
            source.frames.reset()
            self.assertIsNone(capture.diagnostics(managed.SERIAL))


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.avd = managed.ManagedAVD()
        self.adb = self.enterContext(patch.object(self.avd, "adb"))
        self.sleep = self.enterContext(patch.object(managed.time, "sleep"))
        self.boot = self.enterContext(patch.object(self.avd, "boot"))

    def test_wait_for_android_without_sending_to_offline_device(self):
        with (
            patch.object(
                managed,
                "output",
                return_value="List of devices attached\nemulator-5554\toffline",
            ),
            patch.object(managed, "unit_pid", return_value=31),
        ):
            self.assertEqual(self.avd.inspect(), "booting")
        self.adb.assert_not_called()

    def test_boot_only_once_after_disconnected_process_finishes(self):
        with patch.object(self.avd, "inspect", side_effect=["booting", "off", "game"]):
            self.avd.ensure(lambda: False)
        self.boot.assert_called_once()
        self.adb.assert_not_called()

    def test_reopen_only_from_android_home(self):
        with patch.object(self.avd, "inspect", side_effect=["home", "home", "game"]):
            self.avd.ensure(lambda: False)
        self.assertIn("am", self.adb.call_args.args)
        self.assertNotIn("input", self.adb.call_args.args)
        self.adb.reset_mock()
        with (
            patch.object(self.avd, "inspect", return_value="other"),
            self.assertRaises(RuntimeError),
        ):
            self.avd.ensure(lambda: False)
        self.adb.assert_not_called()

    def test_no_shutdown_of_unmanaged_device(self):
        with (
            patch.object(self.avd, "inspect", return_value="game"),
            patch.object(managed, "unit_pid", return_value=0),
            self.assertRaises(RuntimeError),
        ):
            self.avd.shutdown()
        self.adb.assert_not_called()

    def test_cancellation_during_inspection_prevents_launch(self):
        with patch.object(self.avd, "inspect", return_value="home") as inspect:
            self.avd.ensure(lambda: inspect.called)
        self.adb.assert_not_called()

    def test_wait_for_service_unload_before_reusing_name(self):
        avd = managed.ManagedAVD()
        with (
            patch.object(
                managed, "output", side_effect=["loaded", "loaded", "not-found"]
            ) as state,
            patch.object(managed.subprocess, "Popen") as start,
        ):
            process = start.return_value.__enter__.return_value
            process.poll.return_value = 0
            process.returncode = 0
            avd.boot(lambda: False)
            self.assertEqual(state.call_count, 3)
            start.assert_called_once()
