"""Recorded exchange context belongs to replay, never to the next launch permission."""

import json
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from rogue_bot.adapters.storage import journal
from rogue_bot.application.context import GameContext
from rogue_bot.application.replay import replay
from rogue_bot.application.session_journal import SessionJournal
from rogue_bot.domain.fishing import Exchange, FishingActivity
from rogue_bot.domain.policies import FishingPolicy
from rogue_bot.domain.series import create_activity


class ExchangeReplayTest(unittest.TestCase):
    def fishing(self, game: GameContext) -> FishingActivity:
        if not isinstance(game.activity, FishingActivity):
            self.fail("Expected a fishing session")
        return game.activity

    def test_in_progress_purchase_and_fresh_balance_after_resume(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = self.enterContext(closing(journal.open_journal(folder / "run.db")))
        journal.bind_series(db, "fishing", 82, None)
        journal.launch(db, None, False)
        history = SessionJournal(db)
        live = GameContext(activity=create_activity(None, mode="fishing", release_rare=True))
        shop = dict(screen="exchange_shop", stock=2, used=18, offer=True)
        dialog = dict(screen="exchange_bait", stock=2, quantity=1)
        snapshots = []
        steps = (
            (dict(screen="fishing_event", bait=0), "visit_exchange"),
            (shop, "select_bait"),
            (dialog, "select_max"),
            (dict(dialog, quantity=2), "exchange_max"),
            (dict(screen="bait_reward", quantity=2), "claim_bait"),
            (dict(shop, stock=0, used=20), "leave_exchange"),
        )
        for index, (screen, action) in enumerate(steps):
            exchange = self.fishing(live).context.exchange
            if exchange is None:
                self.fail(f"Exchange disabled before {action}")
            snapshots.append(deepcopy(exchange))
            view = dict(screen, exchange=exchange.record())
            self.assertEqual(live.plan(view, None).action, action)
            live.confirm(view, action)
            with db:
                db.execute(
                    "INSERT INTO log VALUES (?,?,?,?,0)",
                    (10 - index, f"{index}.png", json.dumps(view), action),
                )
            resumed = GameContext(
                activity=create_activity(None, mode="fishing", release_rare=True)
            )
            history.restore(resumed)
            # Once inside a purchase we must remember the exact stock, debit and stage.
            # Outside it a fresh reading of the bait balance is mandatory.
            expected = self.fishing(live).context.exchange
            if expected is None:
                self.fail(f"Exchange disabled after {action}")
            self.assertEqual(
                self.fishing(resumed).context.exchange,
                expected if expected.used is not None else Exchange(),
            )
            denied = GameContext(activity=create_activity(None, mode="fishing"))
            history.restore(denied)
            self.assertIsNone(self.fishing(denied).context.exchange)

        observed = []
        original = FishingPolicy.plan

        def observe(policy, view):
            observed.append(deepcopy(policy.activity.context.exchange))
            return original(policy, view)

        with patch.object(FishingPolicy, "plan", observe):
            self.assertEqual(replay(folder)["matched"], len(steps))
        self.assertEqual(observed, snapshots)
