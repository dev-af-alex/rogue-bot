import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from rogue_bot.application.controller import Controller, SessionConflict, check_phone
from rogue_bot.bootstrap.config import Options
from rogue_bot.bootstrap.messages import Message
from rogue_bot.interfaces.dashboard import validate_origin


class DashboardTest(unittest.TestCase):
    def test_device_status_only_needs_a_snapshot(self):
        from rogue_bot.interfaces.dashboard import read_device_status

        class StatusOnly:
            def snapshot(self, details: bool = False) -> dict[str, object]:
                return {"state": "game", "owned": True, "details": details}

        self.assertEqual(
            read_device_status(StatusOnly(), False),
            {"state": "game", "owned": True, "details": False},
        )
        self.assertTrue(read_device_status(StatusOnly(), True)["details"])

    def test_thread_creation_failure_does_not_leave_controller_busy(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.Thread") as thread,
        ):
            control = Controller(Path(d), device=Mock())
            thread.return_value.start.side_effect = RuntimeError("thread unavailable")
            with self.assertRaises(RuntimeError):
                control.start(Options(mode="adventure"))
            self.assertFalse(control.active)
            with self.assertRaises(RuntimeError):
                control.device_command("start")
            self.assertIsNone(control.device_action)

    def test_cleanup_error_after_cancelled_preparation_is_reported(self):
        from rogue_bot.application.autonomy import PreparationCancelled

        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone") as phone,
            patch(
                "rogue_bot.application.controller.create_run", side_effect=PreparationCancelled
            ),
        ):
            folder = Path(d)
            control = Controller(folder)
            phone.return_value.close.side_effect = OSError("phone failed to close")
            control._worker(folder, Options(mode="adventure"))
            self.assertEqual(control.status, "error")
            self.assertIn("phone failed to close", (folder / "errors.log").read_text())

    def test_worker_closes_all_resources_and_finishes_after_cleanup_failure(self):
        for failing in ("run", "phone", "lock", "manual"):
            with (
                self.subTest(failing=failing),
                tempfile.TemporaryDirectory() as d,
                patch("rogue_bot.application.controller.lock_phone") as lock,
                patch("rogue_bot.application.controller.check_components"),
                patch("rogue_bot.application.controller.Phone") as phone,
                patch("rogue_bot.application.controller.create_run") as factory,
            ):
                folder = Path(d)
                control = Controller(folder, device=Mock())
                control.status = "checking"
                control.attach(view := Mock(manual=True))
                view.disable.side_effect = lambda: setattr(view, "manual", False)
                cleanup = {
                    "run": factory.return_value.close,
                    "phone": phone.return_value.close,
                    "lock": lock.return_value.close,
                    "manual": view.disable,
                }
                cleanup[failing].side_effect = OSError("cleanup failed")
                control._worker(folder, Options(mode="adventure"))
                for release in cleanup.values():
                    release.assert_called_once()
                self.assertEqual(control.status, "error")
                self.assertFalse(control.active)
                self.assertFalse(control.manual)
                self.assertIsNone(control.recorder)
                self.assertIn("cleanup failed", (folder / "errors.log").read_text())

    def test_play_error_is_preserved_when_cleanup_also_fails(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone") as phone,
            patch("rogue_bot.application.controller.create_run") as factory,
        ):
            folder = Path(d)
            control = Controller(folder)
            factory.return_value.play.side_effect = RuntimeError(Message("foreground"))
            factory.return_value.close.side_effect = OSError("journal close failed")
            phone.return_value.close.side_effect = OSError("phone close failed")
            control._worker(folder, Options(mode="adventure"))
            self.assertEqual(control.error, Message("foreground").payload())
            log = (folder / "errors.log").read_text(encoding="utf-8")
            self.assertIn("journal close failed", log)
            self.assertIn("phone close failed", log)

    def test_emulator_rechecks_animated_notice_before_rejecting_entry(self):
        phone = Mock(mode="grpc")
        notice = {"screen": "notice"}
        with patch("rogue_bot.application.controller.entry_screen", side_effect=[None, notice]):
            self.assertEqual(check_phone(phone, 82), notice)
        self.assertEqual(phone.frame.call_count, 2)
        with patch("rogue_bot.application.controller.entry_screen", return_value=None):
            with self.assertRaises(RuntimeError):
                check_phone(phone, 82)
        phone.tap.assert_not_called()

    def test_new_folder_replaces_history_even_at_same_rowid(self):
        from contextlib import closing

        from rogue_bot.adapters.storage import journal
        from rogue_bot.interfaces.dashboard import state

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            controller = Controller(root)
            request = Mock()
            request.app.state.control = controller
            for name in ("first", "next"):
                folder = controller.folder = root / name
                folder.mkdir()
                with closing(journal.open_journal(folder / "run.db")) as db:
                    journal.bind_series(db, "adventure", 82, 1)
                    journal.launch(db, 1, False)
                    with db:
                        db.execute(
                            "INSERT INTO log VALUES (0,?,'{}','home',0)", (name + ".png",)
                        )
                    snapshot = state(request)
                    self.assertEqual(
                        (snapshot["run"], snapshot["frame"]), (name, name + ".png")
                    )
                    self.assertTrue(snapshot["saved"].local_only)
                    journal.begin_input(db, "pending.png", "camp")
                    self.assertIsNone(state(request)["saved"])
            with self.assertRaises(SessionConflict):
                controller.resume("first")

    def test_local_default_on_start_and_resume(self):
        for resume in (False, True):
            with (
                self.subTest(resume=resume),
                tempfile.TemporaryDirectory() as d,
                patch("rogue_bot.application.controller.check_login") as login,
                patch("rogue_bot.application.controller.check_ocr"),
                patch("rogue_bot.application.controller.Phone"),
                patch(
                    "rogue_bot.application.controller.entry_screen",
                    return_value=None if resume else {"screen": "home"},
                ),
                patch("rogue_bot.application.controller.Run") as run,
            ):
                run.return_value.series.phase = "playing"
                controller = Controller(Path(d))
                controller._worker(Path(d), Options(mode="elite"), resume=resume)
                login.assert_not_called()
                self.assertTrue(run.call_args.kwargs["options"].local_only)
                run.return_value.play.assert_called_once()

    def test_failures_logged_before_journal_and_during_play(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.check_login") as login,
            patch("rogue_bot.application.controller.check_ocr"),
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_phone"),
            patch("rogue_bot.application.controller.Run") as run,
        ):
            folder = Path(d)
            controller = Controller(folder)
            login.side_effect = [RuntimeError(Message("codex_login")), None]
            run.return_value.play.side_effect = RuntimeError("No transition")
            for stage, reason, key in [
                (
                    "startup",
                    "Run codex login",
                    "errors.codex_login",
                ),
                ("play", "No transition", "errors.technical"),
            ]:
                controller._worker(folder, Options(mode="adventure", local_only=False))
                self.assertEqual(controller.status, "error")
                if controller.error is None:
                    self.fail(f"No error reported for {stage}")
                self.assertEqual(controller.error["key"], key)
                log = (folder / "errors.log").read_text(encoding="utf-8")
                self.assertIn(stage, log)
                self.assertIn(reason, log)
            self.assertEqual(log.count("Traceback"), 2)
            run.return_value.close.assert_called_once()

    def test_validate_params(self):
        for params in [
            dict(mode="unknown"),
            dict(mode="elite", runs=0),
            dict(mode="elite", level=-1),
            dict(mode="elite", energy=5),
            dict(mode="elite", runs=True),
        ]:
            with self.assertRaises(ValidationError):
                Options.model_validate(params)
        self.assertEqual(Options(mode="elite").level, 82)

    def test_no_cross_origin_commands(self):
        for origin in [b"https://untrusted.example", b""]:
            with self.assertRaises(HTTPException):
                validate_origin(
                    Request(
                        {
                            "type": "http",
                            "scheme": "http",
                            "path": "/",
                            "headers": [
                                (b"host", b"127.0.0.1:8765"),
                                (b"origin", origin),
                            ],
                        }
                    )
                )

    def test_only_one_series_with_stop_during_startup(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.Thread") as thread,
        ):
            controller = Controller(Path(d))
            controller.start(Options(mode="elite"))
            with self.assertRaises(SessionConflict):
                controller.start(Options(mode="adventure"))
            controller.stop()
            if controller.folder is None:
                self.fail("Controller did not allocate a series folder")
            self.assertTrue((controller.folder / "stop").exists())
            thread.return_value.start.assert_called_once()

    def test_worker_starts_requested_mode_and_releases_phone(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("rogue_bot.application.controller.check_login"),
            patch("rogue_bot.application.controller.check_ocr"),
            patch("rogue_bot.application.controller.Phone") as phone,
            patch(
                "rogue_bot.application.controller.entry_screen",
                return_value={"screen": "home", "mode": "adventure"},
            ),
            patch("rogue_bot.application.controller.Run") as run,
        ):
            controller = Controller(Path(d))
            controller._worker(
                Path(d), Options(mode="elite", level=82, runs=3, local_only=False)
            )
            run.assert_called_once_with(
                Path(d),
                options=Options(mode="elite", level=82, runs=3, local_only=False),
                phone=phone.return_value,
                recorder=ANY,
                device_lock=None,
                defer_launch=True,
            )
            run.return_value.play.assert_called_once()
            run.return_value.close.assert_called_once()
            self.assertEqual(controller.status, "done")

    def test_pause_resume_and_stop(self):
        with tempfile.TemporaryDirectory() as d:
            controller = Controller(Path(d))
            controller.folder = Path(d)
            controller.status = "running"
            controller.pause(True)
            self.assertTrue(controller.snapshot()[0]["paused"])
            controller.pause(False)
            self.assertFalse(controller.snapshot()[0]["paused"])
            controller.stop()
            self.assertEqual(controller.status, "stopping")
            self.assertTrue((controller.folder / "stop").exists())
