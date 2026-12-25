import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.application.replay import replay
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.wizard import Wizard


class Contracts(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ, {"XDG_DATA_HOME": str(self.root), "LOCALAPPDATA": str(self.root)}
            )
        )

    def test_local_setup_needs_no_login(self):
        setup = Wizard(self.root)
        setup.state = dict(ocr=True, adb=True, device=True, login=False)
        self.assertTrue(setup.ready)
        setup.finish()
        self.assertTrue(setup.completed)

    def test_headless_capture_does_not_import_web(self):
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import rogue_bot.adapters.device.capture,sys; assert 'fastapi' not in sys.modules",
            ],
            check=True,
        )

    def test_runs_limit(self):
        with self.assertRaises(ValueError):
            Run(self.root, False, 1000, phone=Mock()).close()

    def test_only_one_controller_across_folders(self):
        from contextlib import chdir, closing

        first = self.root / "one"
        second = self.root / "two"
        first.mkdir()
        second.mkdir()
        with chdir(first), closing(Run(first, False, phone=Mock())):
            with chdir(second), self.assertRaises(RuntimeError):
                Run(second, False, phone=Mock()).close()
        Run(second, False, phone=Mock()).close()

    def test_retention_and_replay(self):
        from contextlib import closing

        from rogue_bot.adapters.storage.recording import Recorder

        phone = Mock()
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        for mode in ("context", "decisions", "all"):
            folder = self.root / mode
            with closing(Run(folder, False, phone=phone, recorder=Recorder(mode))) as run:
                with patch.object(run, "recognize", return_value={"screen": "wait"}):
                    run.step()
            counts = replay(folder)
            self.assertEqual(counts["omitted"], int(mode != "all"))
            self.assertEqual(counts["observations"], 1)

    def test_interrupted_tap_cannot_be_retried_on_restart(self):
        from contextlib import closing

        from rogue_bot.adapters.storage.history import saved_options

        phone = Mock()
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        phone.tap.side_effect = TimeoutError("no response")
        with (
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            closing(Run(self.root, False, join=True, phone=phone)) as run,
        ):
            with (
                patch(
                    "rogue_bot.application.recognition.local", return_value={"screen": "camp"}
                ),
                self.assertRaises(TimeoutError),
            ):
                run.step()
        self.assertIsNone(saved_options(self.root))
        with self.assertRaisesRegex(RuntimeError, "outcome of the last command is unknown"):
            Run(self.root, False, phone=phone)
        phone.tap.assert_called_once()
        Run(self.root / "another", False, phone=phone).close()

    def test_pause_between_verification_and_input(self):
        from contextlib import closing

        from rogue_bot.adapters.storage import journal

        phone = Mock()
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        begin = journal.begin_input

        def pause(*args):
            begin(*args)
            (self.root / "pause").touch()

        with closing(Run(self.root, False, phone=phone)) as run:
            run.series.phase = "playing"
            with (
                patch(
                    "rogue_bot.application.recognition.local", return_value={"screen": "camp"}
                ),
                patch.object(journal, "begin_input", side_effect=pause),
            ):
                run.step()
            self.assertEqual(run.db.execute("SELECT COUNT(*) FROM inputs").fetchone()[0], 0)
        phone.tap.assert_not_called()

    def test_cancellation_during_focus_check_does_not_send_or_confirm(self):
        from contextlib import closing

        from rogue_bot.adapters.device.phone import Phone
        from rogue_bot.application.actions import InputResult

        phone = Phone.__new__(Phone)
        phone.mode = "grpc"
        phone.serial = "test"
        phone.source = Mock()
        phone.last = Mock(generation=1)
        phone.adb = Mock()
        for action in ("home", "later", "reel"):
            folder = self.root / action
            phone.adb.reset_mock()
            phone.verify = Mock(side_effect=lambda: (folder / "pause").touch())
            mode = "fishing" if action == "reel" else "adventure"
            with (
                self.subTest(action=action),
                closing(Run(folder, False, phone=phone, mode=mode)) as run,
            ):
                result = run.executor.send(
                    phone, run.series, "first.png", {}, action, (1, 2), cast_at=None
                )
                phone.verify.assert_called_once()
                phone.adb.assert_not_called()
                self.assertIs(result, InputResult.CANCELLED)
                self.assertEqual(run.db.execute("SELECT COUNT(*) FROM inputs").fetchone()[0], 0)

    def test_config_precedence_and_no_persistent_opt_in(self):
        from rogue_bot.bootstrap.config import data_dir, defaults

        data_dir().mkdir()
        config = data_dir() / "config.toml"
        config.write_text('runs=2\nframes="all"\n')
        with patch.dict(os.environ, ROGUE_RUNS="3"):
            self.assertEqual(defaults().runs, 3)
            self.assertEqual(defaults(runs=4).runs, 4)
            self.assertEqual(defaults().frames, "all")
        config.write_text("local_only=false\n")
        with self.assertRaisesRegex(ValueError, "config.toml"):
            defaults()

    def test_incompatible_schema_is_rejected_without_writing(self):
        import sqlite3
        from contextlib import closing

        path = self.root / "run.db"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE log(ts,frame,view,action)")
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Incompatible journal"):
            Run(self.root, False, phone=Mock())
        self.assertEqual(path.read_bytes(), original)

    def test_damaged_and_lost_images_preserve_decision_replay(self):
        from contextlib import closing

        phone = Mock()
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        with (
            patch("rogue_bot.application.session.entry_screen", return_value=None),
            closing(Run(self.root, False, join=True, phone=phone)) as run,
        ):
            with patch(
                "rogue_bot.application.recognition.local", return_value={"screen": "camp"}
            ):
                run.step()
            self.assertIsNotNone(run.db.execute("SELECT completed FROM inputs").fetchone()[0])
            image = run.path
        image.write_bytes(b"damaged")
        counts = replay(self.root, check_ocr=True)
        self.assertEqual((counts["damaged"], counts["matched"]), (1, 1))
        image.unlink()
        self.assertEqual(replay(self.root)["missing"], 1)

    def test_domain_imports_use_only_standard_library(self):
        import ast

        import rogue_bot.domain

        root = Path(rogue_bot.domain.__file__).parent
        for path in root.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                imports = []
                if isinstance(node, ast.ImportFrom):
                    imports = [node.module]
                if isinstance(node, ast.Import):
                    imports = [item.name for item in node.names]
                for module in imports:
                    self.assertTrue(
                        module.split(".")[0] in sys.stdlib_module_names
                        or module.startswith("rogue_bot.domain"),
                        (path, module),
                    )
