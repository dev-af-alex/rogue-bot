import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from rogue_bot.adapters.storage.accounts import AccountStore
from rogue_bot.application.context import DeviceContext, GameContext
from rogue_bot.application.session import Run, plan
from rogue_bot.domain.series import Series

HOME = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV", energy=40)


class AccountTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "accounts.db"

    def game(self, alias):
        game = GameContext(store=AccountStore(self.path))
        game.connect(DeviceContext("a", "grpc"), alias)
        return game

    def test_persist_only_trusted_observations_and_expire_on_restart(self):
        game = self.game("alpha")
        game.observe(HOME, observed_at=100)
        game.observe(HOME | {"energy": None}, observed_at=101)
        self.assertIsNone(game.account.energy)
        self.assertEqual(game.account.last_energy.observed_at, 100)
        second = self.game("alpha")
        self.assertIsNone(second.account.energy)
        self.assertEqual(second.account.last_energy.value, 40)
        self.assertEqual(second.account.last_energy.source, "home")
        self.assertEqual(second.account.chapters, {"2": 100})
        self.assertIsNone(self.game("other").account.last_energy)
        second.observe(dict(screen="challenge", energy=0), observed_at=105)
        self.assertEqual(self.game("alpha").account.last_energy.value, 0)
        self.assertEqual(
            plan(
                dict(screen="challenge", level=82, ready_y=400),
                Series(1, mode="elite"),
                set(),
                None,
            ),
            (None, None),
        )

    def test_shared_launch_uses_only_explicit_account_alias(self):
        import os

        from rogue_bot.application.controller import create_run
        from rogue_bot.bootstrap.config import Options

        with (
            patch("rogue_bot.application.controller.data_dir", return_value=self.root),
            patch("rogue_bot.application.controller.check_phone", return_value=HOME),
            patch("rogue_bot.application.session.lock_phone"),
            patch.dict(os.environ, ROGUE_ACCOUNT_ID="alpha"),
            closing(
                create_run(
                    self.root / "series", Options(mode="adventure"), Mock(), None, resume=False
                )
            ) as run,
        ):
            run.game.observe(HOME)
        self.assertEqual(self.game("alpha").account.last_energy.value, 40)

    def test_unidentified_account_uses_no_files(self):
        self.game(None).observe(HOME)
        self.assertFalse(self.path.exists())

    def test_resume_never_treats_journal_as_a_fresh_balance(self):
        with patch("rogue_bot.application.session.lock_phone"):
            with closing(Run(self.root, False, phone=Mock())) as run:
                import json

                run.db.execute(
                    "INSERT INTO log VALUES (0,'start',?,'home',0)", (json.dumps(HOME),)
                )
                run.db.commit()
            game = self.game("alpha")
            game.observe(HOME | {"energy": 5}, observed_at=123)
            with closing(Run(self.root, False, phone=Mock(), game=game)) as resumed:
                self.assertEqual(resumed.series.phase, "playing")
                self.assertIsNone(game.account.energy)
                self.assertEqual(game.account.last_energy.value, 5)
                self.assertEqual(self.game("alpha").account.last_energy.observed_at, 123)
