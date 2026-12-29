"""Exercise both front ends through the shared session factory with a fake phone."""

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.storage.history import (
    ResumeIssue,
    check_resume,
    save_recording,
    saved_options,
)
from rogue_bot.adapters.storage.journal import open_journal
from rogue_bot.application.controller import Controller
from rogue_bot.application.launch import activate_run
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Defaults, Options
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.interfaces import cli


class ActivityLaunchTest(unittest.TestCase):
    def wait_for_worker(self, control: Controller):
        thread = control.thread
        if thread is None:
            self.fail("Controller did not start a worker")
        thread.join(3)
        self.assertFalse(thread.is_alive(), "The series worker did not finish")

    def test_failed_join_activation_does_not_create_resumable_history(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "join"
        control = Controller(root)
        with (
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            patch("rogue_bot.application.launch.save_recording", side_effect=OSError("full")),
            patch.object(Run, "play") as play,
        ):
            control._worker(folder, Options(mode="adventure", join=True))
        play.assert_not_called()
        self.assertEqual(control.status, "error")
        self.assertIsNone(check_resume(folder).options)
        with closing(open_journal(folder / "run.db")) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM log").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM launches").fetchone())

    def test_failed_flag_removal_keeps_previous_settings_and_pause(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "pause").write_bytes(b"pause")
        (folder / "stop").mkdir()
        previous = Options(mode="adventure", frames="decisions")
        save_recording(folder, previous)
        original = (folder / "recording.json").read_bytes()
        with self.assertRaises(OSError):
            activate_run(folder, Options(mode="adventure"), resume=True, commit=Mock())
        self.assertEqual((folder / "recording.json").read_bytes(), original)
        self.assertEqual((folder / "pause").read_bytes(), b"pause")
        self.assertTrue((folder / "stop").is_dir())

    def test_failed_journal_launch_restores_settings_and_flags_on_resume(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "resume"
        with (
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.entry_screen", return_value=None),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            patch.object(Run, "play") as play,
        ):
            with closing(Run(folder, False, join=True, phone=Mock())):
                pass
            save_recording(folder, Options(mode="adventure", frames="decisions"))
            (folder / "pause").touch()
            (folder / "stop").touch()
            control = Controller(root)
            with patch(
                "rogue_bot.adapters.storage.journal.launch", side_effect=OSError("full")
            ):
                control._worker(folder, Options(mode="adventure", frames="all"), resume=True)
        play.assert_not_called()
        self.assertEqual(control.status, "error")
        self.assertEqual(saved_options(folder).frames, "decisions")
        self.assertTrue((folder / "pause").is_file())
        self.assertTrue((folder / "stop").is_file())

    def test_resume_rechecks_exchange_permission_under_lock_before_preparation(self):
        for managed in (False, True):
            with self.subTest(managed=managed), tempfile.TemporaryDirectory() as path:
                root = Path(path)
                folder = root / "fishing"
                folder.mkdir()
                with closing(open_journal(folder / "run.db")) as db, db:
                    db.execute("INSERT INTO settings VALUES (1,'fishing',82)")
                    db.execute("INSERT INTO launches VALUES (0,1,NULL)")
                    db.execute("INSERT INTO log VALUES (1,'1.png','{}','aim',0)")
                save_recording(folder, Options(mode="fishing", release_rare=True))
                device = Mock() if managed else None
                control = Controller(root, device=device)
                with patch("rogue_bot.application.controller.Thread") as thread:
                    control.resume(
                        folder.name, frames="all", context_seconds=21, local_only=False
                    )
                worker = thread.call_args.kwargs
                # Another CLI process finished before the worker acquired phone.lock.
                with closing(lock_phone(root / "phone.lock")):
                    save_recording(folder, Options(mode="fishing", release_rare=False))

                def check_while_locked(path):
                    with self.assertRaises(RuntimeError):
                        lock_phone(root / "phone.lock")
                    return check_resume(path)

                with (
                    patch("rogue_bot.application.controller.data_dir", return_value=root),
                    patch(
                        "rogue_bot.application.controller.check_resume",
                        side_effect=check_while_locked,
                    ) as recheck,
                    patch("rogue_bot.application.controller.check_components") as preflight,
                    patch("rogue_bot.application.controller.Phone") as phone,
                    patch("rogue_bot.application.controller.create_run") as factory,
                ):
                    worker["target"](*worker["args"], **worker["kwargs"])
                recheck.assert_called_once_with(folder)
                preflight.assert_not_called()
                if device:
                    device.ensure.assert_not_called()
                phone.assert_not_called()
                factory.assert_not_called()
                self.assertEqual(control.status, "error")
                self.assertEqual(control.error, Message("resume_changed").payload())
                self.assertFalse(saved_options(folder).release_rare)
                lock_phone(root / "phone.lock").close()

    def test_confirmed_campaign_accepts_launch_overrides_without_persisting_codex(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "campaign"
        folder.mkdir()
        with closing(open_journal(folder / "run.db")) as db, db:
            db.execute("INSERT INTO settings VALUES (1,'elite',82)")
            db.execute("INSERT INTO launches VALUES (0,1,2)")
            db.execute("INSERT INTO log VALUES (1,'1.png','{}','home',0)")
        save_recording(folder, Options(mode="elite", frames="decisions"))
        with (
            patch("rogue_bot.application.controller.data_dir", return_value=root),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.create_run") as factory,
        ):
            control = Controller(root)
            control.resume(folder.name, frames="context", context_seconds=21, local_only=False)
            self.wait_for_worker(control)
            self.assertEqual(control.status, "done", control.error)
            effective = factory.call_args.args[1]
            self.assertEqual(effective.frames, "context")
            self.assertEqual(effective.context_seconds, 21)
            self.assertFalse(effective.local_only)
            self.assertEqual(
                saved_options(folder), effective.model_copy(update={"local_only": True})
            )
        lock_phone(root / "phone.lock").close()

    def test_failed_recording_write_preserves_resume_flags(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("pause", "stop"):
            (folder / name).touch()
        with patch.object(Path, "replace", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                activate_run(folder, Options(mode="adventure"), resume=True, commit=Mock())
        self.assertEqual({path.name for path in folder.iterdir()}, {"pause", "stop"})

    def test_recording_is_replaced_only_after_successful_resume_checks(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("rogue_bot.application.controller.data_dir", return_value=root))
        folder = root / "failed"
        folder.mkdir()
        original = Options(mode="adventure", frames="decisions")
        save_recording(folder, original)
        with (
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            closing(Run(folder, False, join=True, phone=Mock())),
        ):
            control = Controller(root)
            control.resume(folder.name, frames="all")
            self.wait_for_worker(control)
            self.assertEqual(control.status, "error")
            self.assertEqual(control.error, Message("lock").payload())
            self.assertEqual(saved_options(folder).frames, "decisions")

        with (
            patch("rogue_bot.application.controller.Phone"),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch(
                "rogue_bot.application.controller.entry_screen", return_value={"screen": "home"}
            ),
        ):
            control.resume(folder.name, frames="all")
            self.wait_for_worker(control)
            self.assertEqual(control.error, Message("resume_run").payload())
            self.assertEqual(saved_options(folder).frames, "decisions")

    def test_unavailable_settings_do_not_authorize_codex_or_exchange(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with closing(open_journal(folder / "run.db")) as db, db:
            db.execute("INSERT INTO settings VALUES (1,'fishing',82)")
            db.execute("INSERT INTO launches VALUES (0,1,NULL)")
            db.execute("INSERT INTO log VALUES (1,'1.png','{}','aim',0)")
        path = folder / "recording.json"
        self.assertEqual(check_resume(folder).issue, ResumeIssue.MISSING_RECORDING)
        for contents in ("{", "null", '{"release_rare":true,"local_only":false}'):
            path.write_text(contents, encoding="utf-8")
            result = check_resume(folder)
            self.assertEqual(result.issue, ResumeIssue.INVALID_RECORDING)
            self.assertEqual(result.options, Options(mode="fishing"))
        before = set(folder.iterdir())
        with patch.object(Path, "replace", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                save_recording(folder, Options(mode="fishing"))
        self.assertEqual(path.read_text(encoding="utf-8"), contents)
        self.assertEqual(set(folder.iterdir()), before)

    def test_cli_and_panel_preserve_only_recording_and_exchange_settings(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("rogue_bot.application.controller.data_dir", return_value=root))
        folder = root / "fishing"
        phone = Mock(mode="grpc-rgb", serial="emulator-5554")
        observed = []

        def capture(run):
            observed.append((run.recorder.mode, run.series.context.exchange is not None))

        cli_args = [
            "rogue-bot",
            "--mode",
            "fishing",
            "--capture",
            "grpc-rgb",
            "--run",
            str(folder),
        ]
        with (
            patch("rogue_bot.bootstrap.config.data_dir", return_value=root),
            patch.object(cli, "Phone", return_value=phone),
            patch.object(cli, "check_components"),
            patch("rogue_bot.application.controller.Phone", return_value=phone),
            patch("rogue_bot.application.controller.check_components"),
            patch(
                "rogue_bot.application.controller.fishing.detect",
                return_value={"screen": "lake"},
            ),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch.object(Run, "play", capture),
        ):
            with patch("sys.argv", cli_args + ["--release-rare", "--frames", "all"]):
                cli.main()
            with closing(open_journal(folder / "run.db")) as db, db:
                db.execute(
                    """INSERT INTO log VALUES (1,'1.png','{"screen":"lake","cost":1}','aim',1)"""
                )
            self.assertTrue(saved_options(folder).release_rare)
            self.assertEqual(saved_options(folder).frames, "all")
            panel = Controller(root)
            panel.resume(folder.name, frames="decisions", local_only=False)
            self.wait_for_worker(panel)
            self.assertEqual(panel.status, "done", panel.error)
            if panel.options is None:
                self.fail("Resumed run did not retain its options")
            self.assertTrue(panel.options.local_only)
            self.assertEqual(saved_options(folder).frames, "decisions")
            with patch(
                "sys.argv", cli_args + ["--frames", "context", "--context-seconds", "20"]
            ):
                cli.main()
            self.assertEqual(observed, [("all", True), ("decisions", True), ("context", False)])
            self.assertEqual(
                json.loads((folder / "recording.json").read_text()),
                {"frames": "context", "context_seconds": 20, "release_rare": False},
            )
            phone.tap.assert_not_called()
            phone.cast.assert_not_called()

    def test_cli_and_panel_construct_identical_activities_without_input(self):
        for mode, expected in (
            ("adventure", CampaignActivity),
            ("elite", CampaignActivity),
            ("fishing", FishingActivity),
            ("daily", DailyActivity),
        ):
            phone = Mock(mode="grpc-rgb", serial="emulator-5554")
            observed = []
            recording = []

            def check(run):
                observed.append(run.game.activity)
                recording.append((run.recorder.mode, run.recorder.seconds))
                self.assertIs(run.game.activity, run.series)

            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as folder,
                patch.object(
                    cli,
                    "defaults",
                    return_value=Defaults(
                        capture="grpc-rgb", frames="context", context_seconds=19
                    ),
                ),
                patch.object(cli, "Phone", return_value=phone),
                patch.object(cli, "check_components"),
                patch("rogue_bot.application.controller.Phone", return_value=phone),
                patch("rogue_bot.application.controller.check_components"),
                patch(
                    "rogue_bot.application.controller.check_phone",
                    return_value={"screen": "home"},
                ),
                patch(
                    "rogue_bot.application.controller.fishing.detect",
                    return_value={"screen": "lake"},
                ),
                patch("rogue_bot.application.session.lock_phone"),
                patch("rogue_bot.application.controller.entry_screen", return_value=None),
                patch.object(Run, "play", check),
                patch(
                    "sys.argv",
                    ["rogue-bot", "--mode", mode, "--run", str(Path(folder) / "cli")],
                ),
            ):
                cli.main()
                panel = Controller(Path(folder))
                options = Options(mode=mode, frames="context", context_seconds=19)
                panel._worker(Path(folder) / "panel", options)
                cli.main()
                panel._worker(Path(folder) / "panel", options, resume=True)
                self.assertEqual(len(observed), 4)
                self.assertEqual(recording, [("context", 19)] * 4)
                self.assertEqual(observed[2:], observed[:2])
                self.assertIsInstance(observed[0], expected)
                self.assertEqual(observed[0], observed[1])
                self.assertIsNot(observed[0], observed[1])
                self.assertEqual(observed[0].mode, mode)
                phone.tap.assert_not_called()
                phone.cast.assert_not_called()
                self.assertEqual(phone.close.call_count, 4)
