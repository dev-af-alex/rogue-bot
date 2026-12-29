"""Exercise both front ends through the shared session factory with a fake phone."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.application.controller import Controller
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Defaults, Options
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.interfaces import cli


class ActivityLaunchTest(unittest.TestCase):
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
