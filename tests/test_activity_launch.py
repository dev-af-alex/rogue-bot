"""Exercise both front ends through the shared session factory with a fake phone."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.application.controller import Controller
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Defaults, Options
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.interfaces import cli


class ActivityLaunchTest(unittest.TestCase):
    def test_cli_and_panel_construct_identical_activities_without_input(self):
        for mode, expected in (
            ("adventure", CampaignActivity),
            ("elite", CampaignActivity),
            ("fishing", FishingActivity),
        ):
            phone = Mock(mode="grpc-rgb", serial="emulator-5554")
            observed = []

            def check(run):
                observed.append(run.game.activity)
                self.assertIs(run.game.activity, run.series)

            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as folder,
                patch.dict(os.environ, ROGUE_ACCOUNT_ID=""),
                patch.object(cli, "defaults", return_value=Defaults(capture="grpc-rgb")),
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
                patch.object(Run, "play", check),
                patch(
                    "sys.argv",
                    ["rogue-bot", "--mode", mode, "--run", str(Path(folder) / "cli")],
                ),
            ):
                cli.main()
                Controller(Path(folder))._worker(Path(folder) / "panel", Options(mode=mode))
                self.assertEqual(len(observed), 2)
                self.assertIsInstance(observed[0], expected)
                self.assertEqual(observed[0], observed[1])
                self.assertIsNot(observed[0], observed[1])
                self.assertEqual(observed[0].mode, mode)
                phone.tap.assert_not_called()
                phone.cast.assert_not_called()
                self.assertEqual(phone.close.call_count, 2)
