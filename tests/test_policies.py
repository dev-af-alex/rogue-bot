"""The same decisions and confirmed transitions drive live play and journal readers."""

import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from rogue_bot.adapters.storage import journal
from rogue_bot.application.context import GameContext
from rogue_bot.application.planning import policy_for
from rogue_bot.application.replay import replay
from rogue_bot.application.session_journal import SessionJournal
from rogue_bot.domain.policies import View
from rogue_bot.domain.series import create_activity
from rogue_bot.domain.strategy import SkillPolicy


class ActivityPolicyTest(unittest.TestCase):
    def test_daily_has_no_device_or_catalog_dependency(self):
        subprocess.run(
            [
                sys.executable,
                "-c",
                """import sys
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.policies import DailyPolicy
policy = DailyPolicy(DailyActivity())
assert policy.plan(dict(screen="home", task="patrol", bag=True)).action == "open_patrol"
assert not {"cv2", "fastapi", "sqlite3", "rogue_bot.adapters"} & sys.modules.keys()
""",
            ],
            check=True,
        )

    def test_policy_is_bound_to_one_activity(self):
        game = GameContext(activity=create_activity(1))
        first = game.policy
        self.assertIs(first, game.policy)
        game.activity = create_activity(1)
        self.assertIsNot(first, game.policy)
        self.assertIs(game.policy.activity, game.activity)

    def test_model_finish_cannot_point_to_the_paid_button(self):
        from rogue_bot.application.recognition import safe_model_view

        game = GameContext(activity=create_activity(1, phase="playing"))
        for screen in ("victory", "defeat"):
            raw = dict(
                screen=screen, button="Continue", x=223, y=616, verified_continue=[223, 616]
            )
            view = safe_model_view(raw, object())
            with patch("rogue_bot.application.planning.continue_point", return_value=None):
                self.assertIsNone(game.plan(view, object()).action)
            with patch("rogue_bot.application.planning.continue_point", return_value=(92, 616)):
                self.assertEqual(game.plan(view, object()).point, (92, 616))

    def test_finish_target_must_be_verified_on_the_current_frame(self):
        game = GameContext(activity=create_activity(1, phase="playing"))
        view = dict(screen="victory", verified_continue=[99, 500])
        with patch("rogue_bot.application.planning.continue_point", return_value=None):
            self.assertIsNone(game.plan(view, object()).action)
            self.assertEqual(
                game.plan(dict(view, button="Continue", x=75, y=450), object()).point, (75, 450)
            )
            self.assertIsNone(game.plan(dict(view, button="x2", x=75, y=450), object()).action)
        with patch("rogue_bot.application.planning.continue_point", return_value=(90, 505)):
            self.assertEqual(game.plan(view, object()).point, (90, 505))
        self.assertEqual(view["verified_continue"], [99, 500])

    def test_live_and_replayed_steps_reach_same_activity_state(self):
        scenarios: dict[str, list[View]] = {
            "daily": [
                dict(screen="notice", footer_y=665),
                dict(screen="home", task="patrol", bag=True),
                dict(screen="patrol", seconds=120, dot=True),
                dict(screen="quick_patrol", ads=0, energy_uses=2, cost=10, energy=20),
            ],
            "fishing": [
                dict(screen="lake", cost=1, bait=2),
                dict(screen="aim"),
                dict(screen="caught"),
            ],
            "adventure": [
                dict(screen="home", mode="adventure", chapter="1-1. Test I"),
                dict(screen="speed", multiplier=2),
                dict(screen="camp"),
                dict(screen="victory", verified_continue=[92, 616]),
            ],
            "elite": [
                dict(screen="challenge", ready_y=300, level=82),
                dict(screen="elite", cost=15),
                dict(screen="camp"),
            ],
        }
        for mode, views in scenarios.items():
            live = GameContext(activity=create_activity(1, mode=mode))
            restored = create_activity(1, mode=mode)
            policy = policy_for(restored)
            folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
            db = self.enterContext(closing(journal.open_journal(folder / "run.db")))
            journal.bind_series(db, mode, 82, 1)
            journal.launch(db, 1, False)
            for index, view in enumerate(views):
                with self.subTest(mode=mode, view=view):
                    live.observe(view)
                    decision = live.plan(view, None)
                    self.assertIsNotNone(decision.action)
                    self.assertEqual(policy.plan(view), decision)
                    live.confirm(view, decision.action)
                    policy.confirm(view, decision.action)
                    self.assertEqual(live.activity, restored)
                    with db:
                        db.execute(
                            "INSERT INTO log VALUES (?,?,?,?,0)",
                            (10 - index, f"{index}.png", json.dumps(view), decision.action),
                        )
                    resumed = GameContext(activity=create_activity(1, mode=mode))
                    SessionJournal(db).restore(resumed)
                    expected = deepcopy(live.policy.activity)
                    expected.reset_observation()
                    self.assertEqual(resumed.activity, expected)
            self.assertEqual(replay(folder)["matched"], len(views))

    def test_payment_requires_the_exact_loss_and_balance(self):
        from rogue_bot.domain.events import kidnapped_choice

        for balance, paid in (("100", True), ("99", False), ("", False)):
            choice = kidnapped_choice(
                ("Escape", "Pay Them"), "-25% Max HP", "Lose 100 Shop Tokens", balance
            )
            self.assertEqual(bool(choice), paid)
        self.assertIsNone(
            kidnapped_choice(
                ("Escape", "Pay Them"), "-25% Max HP", "Lose 101 Shop Tokens", "200"
            )
        )

    def test_threshold_controls_learning_reroll_and_shop(self):
        class RankedSkills(SkillPolicy):
            def score(self, name, owned):
                return score

        skills = RankedSkills({"skills": {k: {} for k in ("A", "B", "C")}, "sources": {}})
        policy = policy_for(create_activity(1, phase="playing"), skills=skills)
        for score in (69, 70, 71):
            with self.subTest(score=score):
                event: View = dict(screen="event", learn="A", learn_side="left", side="right")
                self.assertEqual(policy.plan(event).action, "left" if score >= 70 else "right")
                offer = dict(skills=["A", "B", "C"], reroll=True)
                self.assertEqual(
                    policy.plan(dict(offer, screen="skills")).action,
                    "A" if score >= 70 else "reroll",
                )
                self.assertEqual(
                    policy.plan(dict(offer, screen="shop")).action,
                    "A" if score >= 70 else "exit",
                )
