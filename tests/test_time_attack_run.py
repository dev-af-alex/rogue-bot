import json
import os
import signal
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.domain.time_attack import Arena
from tools import wukong_time_attack as cli


class TimeAttackRunTest(unittest.TestCase):
    def simulate(self, stop_at=None, *, lose_screen=False, end=370, options=()):
        phone = Mock(serial="emulator-5554")
        drag = Mock()
        drag.move.return_value = True
        now = 0
        handlers = {}

        def frame():
            nonlocal now
            now += 1
            phone.last.timestamp = now
            if now == stop_at:
                handlers[signal.SIGTERM](signal.SIGTERM, None)
            return now

        phone.frame.side_effect = frame
        with (
            TemporaryDirectory() as root,
            patch.object(
                sys, "argv", ["wukong_time_attack.py", "--serial", phone.serial, *options]
            ),
            patch.dict(os.environ),
            patch.object(cli, "data_dir", return_value=Path(root)),
            patch.object(cli, "Phone", return_value=phone),
            patch.object(cli, "drag_session") as session,
            patch.object(cli.signal, "signal", side_effect=handlers.__setitem__),
            patch.object(cli, "monotonic", side_effect=lambda: now),
            patch("rogue_bot.application.time_attack.monotonic", side_effect=lambda: now),
            patch.object(vision, "ready", return_value=True),
            patch.object(
                vision,
                "observe",
                side_effect=lambda t, **kw: Arena((159, 525)) if t < end else None,
            ) as observe,
            patch.object(vision, "skills", return_value=None),
            patch.object(vision, "supplies", return_value=False),
            patch.object(vision, "result", return_value=None if lose_screen else "6:07.0"),
            patch.object(cli.TrainingLog, "sample"),
            redirect_stdout(StringIO()),
        ):
            session.return_value.__enter__.return_value = drag
            cli.main()
            self.assertEqual(
                observe.call_args.kwargs["frost_filter"], "--frost-filter" in options
            )
            summary = next(Path(root).glob("time-attack/*/summary.json"))
            self.config = json.loads(summary.with_name("metadata.json").read_text())["config"]
            self.assertTrue(drag.release.called)
            return json.loads(summary.read_text()), drag.move.call_count

    def test_continues_after_five_minutes_until_result(self):
        summary, moves = self.simulate()
        self.assertGreater(moves, 360)
        self.assertEqual(summary["result"], "6:07.0")
        self.assertEqual(summary["stop_reason"], "result")

    def test_external_stop_releases_without_retry(self):
        summary, moves = self.simulate(stop_at=302)
        self.assertEqual(moves, 298)
        self.assertEqual(summary["stop_reason"], "SIGTERM")
        self.assertFalse(self.config["wave_exits"])
        self.assertFalse(self.config["swipe_guard"])
        self.assertNotIn("frost_filter", self.config)
        self.assertEqual(self.config["tempo"], "current")
        self.assertEqual(self.config["skills"], "current")

    def test_first_two_and_survival_are_recorded_and_release_on_stop(self):
        summary, moves = self.simulate(
            stop_at=12, options=("--tempo", "first-two", "--skills", "survival")
        )
        self.assertEqual(self.config["tempo"], "first-two")
        self.assertEqual(self.config["skills"], "survival")
        self.assertEqual(moves, 8)
        self.assertEqual(summary["stop_reason"], "SIGTERM")

    def test_frost_filter_is_recorded_and_allows_release_on_stop(self):
        summary, moves = self.simulate(stop_at=12, options=("--frost-filter",))
        self.assertTrue(self.config["frost_filter"])
        self.assertEqual(moves, 8)
        self.assertEqual(summary["stop_reason"], "SIGTERM")

    def test_wave_exits_are_recorded_and_release_on_stop(self):
        summary, moves = self.simulate(
            stop_at=302, options=("--wave-exits", "--blink", "--swipe-guard")
        )
        self.assertTrue(self.config["swipe_guard"])
        self.assertTrue(self.config["wave_exits"])
        self.assertTrue(self.config["blink"])
        self.assertFalse(self.config["exits"])
        self.assertEqual(moves, 298)
        self.assertEqual(summary["stop_reason"], "SIGTERM")

    def test_missing_arena_has_its_own_stop_reason(self):
        summary, moves = self.simulate(lose_screen=True, end=302)
        self.assertEqual(moves, 298)
        self.assertEqual(summary["stop_reason"], "screen_timeout")

    def test_deadline_still_stops_input_at_fifteen_minutes(self):
        summary, moves = self.simulate(end=1000)
        self.assertEqual(moves, 896)
        self.assertEqual(summary["stop_reason"], "deadline")

    @unittest.skipUnless(sys.platform == "linux", "Linux user services")
    def test_service_has_no_retry_and_keeps_arguments(self):
        with TemporaryDirectory() as root:
            fake = Path(root) / "systemd-run"
            fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
            fake.chmod(0o700)
            args = ["--boss-model", "Thunder Owl King", "weights with spaces.npz"]
            command = subprocess.check_output(
                ["bash", "tools/wukong_time_attack.sh", *args],
                env={**os.environ, "PATH": root + os.pathsep + os.environ["PATH"]},
                text=True,
            ).splitlines()
            self.assertIn("--user", command)
            self.assertIn("--collect", command)
            self.assertIn("--property=RuntimeMaxSec=960", command)
            self.assertIn("--property=Restart=no", command)
            self.assertEqual(command[-3:], args)
