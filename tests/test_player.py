import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.application.context import DeviceContext, GameContext
from rogue_bot.application.session import Run

HOME = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV", energy=40)


class PlayerTest(unittest.TestCase):
    def test_last_reading_survives_ocr_failure_and_device_change(self):
        game = GameContext()
        game.observe(HOME, observed_at=100)
        game.observe(HOME | {"energy": None}, observed_at=101)
        self.assertIsNone(game.player.energy)
        game.connect(DeviceContext("other", "grpc"))
        self.assertEqual(game.player.chapters, {"2": 100})
        self.assertEqual(game.player.last_energy.observed_at, 100)
        self.assertEqual(game.player.last_energy.source, "home")
        game.observe(dict(screen="challenge", energy=0), observed_at=105)
        self.assertEqual(game.player.energy, 0)
        self.assertIsNone(GameContext().player.last_energy)

    def test_start_expires_balance_but_preserves_history(self):
        from tests.support import make_session

        run = make_session(self)
        run.apply(HOME, "home")
        self.assertIsNone(run.game.player.energy)
        self.assertEqual(run.game.player.last_energy.value, 40)
        self.assertEqual(run.game.player.active_world, "2")

    def test_resume_elite_recovers_chapter_from_ready_record(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("rogue_bot.application.session.lock_phone"):
            with closing(Run(folder, False, mode="elite", phone=Mock())) as run:
                for index, (action, view) in enumerate(
                    [
                        ("ready", dict(screen="challenge", level=82, energy=50)),
                        ("increase", dict(screen="elite", cost=5)),
                        ("home", dict(screen="elite", cost=15)),
                    ]
                ):
                    run.db.execute(
                        "INSERT INTO log VALUES (?, ?, ?, ?, 0)",
                        (index, str(index), json.dumps(view), action),
                    )
                run.db.commit()
            with closing(Run(folder, False, mode="elite", phone=Mock())) as resumed:
                self.assertEqual(resumed.series.phase, "playing")
                self.assertEqual(resumed.series.attempt.chapter, 82)
                self.assertIsNone(resumed.game.player.energy)
                self.assertIsNone(resumed.game.player.last_energy)

    def test_resume_never_treats_journal_as_a_fresh_balance(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("rogue_bot.application.session.lock_phone"):
            with closing(Run(self.root, False, phone=Mock())) as run:
                run.db.execute(
                    "INSERT INTO log VALUES (0,'start',?,'home',0)", (json.dumps(HOME),)
                )
                run.db.commit()
            game = GameContext()
            game.observe(HOME | {"energy": 5}, observed_at=123)
            with closing(Run(self.root, False, phone=Mock(), game=game)) as resumed:
                self.assertEqual(resumed.series.phase, "playing")
                self.assertIsNone(game.player.energy)
                self.assertEqual(game.player.last_energy.value, 5)
                self.assertEqual(game.player.last_energy.observed_at, 123)
