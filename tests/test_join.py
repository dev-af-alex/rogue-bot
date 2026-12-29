import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.storage.history import saved_options
from rogue_bot.application.analytics import summarize
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Options
from tests.support import simulated_phone


class JoinTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "game"
        self.phone = simulated_phone()
        self.phone.frame.return_value = np.zeros((2772, 1272, 3), dtype=np.uint8)
        self.enterContext(
            patch("rogue_bot.application.session.lock_phone", return_value=Mock())
        )
        self.entry = self.enterContext(
            patch("rogue_bot.application.session.entry_screen", return_value=None)
        )

    def test_menu_rejected(self):
        self.entry.return_value = {"screen": "home"}
        with self.assertRaises(RuntimeError):
            Run(self.folder, False, join=True, phone=self.phone)
        self.phone.tap.assert_not_called()

    def test_unknown_frames_do_not_contact_codex(self):
        with (
            closing(Run(self.folder, False, phone=self.phone, join=True)) as run,
            patch("rogue_bot.application.recognition.local", return_value=None),
            patch("rogue_bot.application.recognition.inspect_game") as model,
        ):
            run.clock = Mock(side_effect=range(10))
            run.snap = None
            for _ in range(6):
                view = run.recognize(self.phone.frame())
            self.assertEqual(view["screen"], "unknown")
            model.assert_not_called()
            self.assertEqual(run.db.execute("SELECT count(*) FROM calls").fetchone()[0], 0)

    def test_attach_restore_and_finish_without_new_start(self):
        with closing(Run(self.folder, False, phone=self.phone, join=True)) as run:
            self.assertEqual(run.series.phase, "playing")
            self.assertIsNone(run.series.next_home())
            self.phone.tap.assert_not_called()
            self.assertEqual(saved_options(self.folder), Options(mode="adventure", join=True))
            self.assertEqual(summarize(self.folder.parent)["attempts"][0]["frames"], 0)
            view = {"screen": "skills", "skills": ["Corrosion", "Cleave", "Fire Weapon"]}
            with (
                patch("rogue_bot.application.recognition.local", return_value=view),
                patch(
                    "rogue_bot.adapters.vision.skill_cards.skill_dialog", return_value=view
                ) as verify,
            ):
                run.step()
                verify.assert_called_once()
            self.assertEqual(run.series.attempt.skills, {"Corrosion"})
        with closing(Run(self.folder, False, phone=self.phone)) as run:
            self.assertEqual(run.series.attempt.skills, {"Corrosion"})
            self.assertIsNone(run.series.next_home())
            with (
                patch(
                    "rogue_bot.application.recognition.local",
                    return_value={"screen": "victory"},
                ),
                patch("rogue_bot.application.planning.continue_point", return_value=(159, 600)),
            ):
                run.step()
            self.assertEqual(run.series.next_home(), "done")
            self.assertEqual(saved_options(self.folder).runs, 1)
        data = summarize(self.folder.parent)
        self.assertEqual(data["finished"], 0)
        self.assertEqual(data["attempts"][0]["result"], "victory")
        self.assertEqual(data["attempts"][0]["frames"], 2)

    def test_current_run_included_in_elite_limit(self):
        with closing(
            Run(self.folder, False, 2, mode="elite", phone=self.phone, join=True)
        ) as run:
            run.apply({"screen": "defeat"}, "defeat")
            self.assertEqual(run.series.next_home(), "home")
            run.apply({"screen": "elite"}, "home")
            run.apply({"screen": "victory"}, "victory")
            self.assertEqual(run.series.next_home(), "done")
