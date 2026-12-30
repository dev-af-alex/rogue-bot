"""Patrol decisions, fresh-frame guards and cross-series scheduling without a device."""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from rogue_bot.adapters.storage.daily import PatrolClock
from rogue_bot.adapters.storage.history import saved_options
from rogue_bot.adapters.vision import daily, verification
from rogue_bot.application.context import GameContext
from rogue_bot.application.daily import DailyRoutine
from rogue_bot.application.planning import plan
from rogue_bot.application.replay import replay
from rogue_bot.application.scheduler import Scheduler, Task
from rogue_bot.application.session import Run
from rogue_bot.bootstrap.config import Options, data_dir
from rogue_bot.domain.daily import DailyActivity
from tests.support import simulated_phone

HOME = dict(screen="home", mode="adventure", bag=True)
REWARD = dict(screen="patrol_reward")
PATROL = dict(screen="patrol", seconds=7201, dot=True)
QUICK = dict(screen="quick_patrol", ads=2, energy_uses=2, free=True, energy=20, cost=10)


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.series = DailyActivity()

    def check(self, view, expected):
        action, point = plan(view, self.series, (), None)
        self.assertEqual(action, expected)
        if action:
            self.series.apply(action, view)
        return point

    def test_only_scheduled_from_home(self):
        for options in [
            dict(join=True),
            dict(local_only=False),
            dict(runs=2),
            dict(release_rare=True),
        ]:
            with self.assertRaises(ValueError):
                Options.model_validate({"mode": "daily", **options})
        self.check(HOME, None)
        self.check(dict(HOME, task="patrol", bag=False), None)
        self.check(dict(screen="challenge", task="patrol", bag=True), None)
        self.check(PATROL, None)
        self.check(QUICK, None)
        self.check(REWARD, None)
        self.check(dict(HOME, task=None), "done")

    def test_next_task_starts_at_home_once_per_pass(self):
        second = Mock(close_action="close_second")
        second.start.return_value = ("open_second", (80, 90))
        second.plan.return_value = ("close_second", (159, 500))
        self.series.tasks["second"] = second
        schedule = Scheduler(
            GameContext(activity=self.series), [Task("second"), Task("patrol", priority=1)]
        )

        def home():
            task = schedule.next_due(0, finished=self.series.finished)
            return dict(HOME, task=task.name if task else None)

        self.check(home(), "open_patrol")
        self.check(dict(screen="second"), None)
        self.check(dict(PATROL, seconds=300, dot=False), "close_patrol")
        self.check(home(), "open_second")
        self.check(dict(screen="second"), "close_second")
        self.check(home(), "done")
        self.assertEqual(self.series.finished, {"patrol", "second"})
        second.start.assert_called_once()

    def test_pending_cost_needs_its_own_counter_after_restore(self):
        from rogue_bot.application.context import apply_action

        self.series.phase = "patrol"
        apply_action(self.series, PATROL, "open_quick")
        apply_action(self.series, QUICK, "quick_ad")
        self.series.reset_observation()
        self.check(dict(QUICK, energy_uses=1), None)
        self.check(dict(QUICK, ads=0), None)
        self.check(dict(QUICK, ads=1), "quick_ad")

    def test_strict_timer_and_no_repeat(self):
        for seconds, expected in [
            (None, None),
            (-1, None),
            (7199, "close_patrol"),
            (7200, "close_patrol"),
            (7201, "claim_patrol"),
            (28800, "claim_patrol"),
            (28801, None),
        ]:
            with self.subTest(seconds=seconds):
                self.series = DailyActivity(phase="patrol")
                view = dict(PATROL, seconds=seconds, dot=False)
                self.check(view, expected)
                self.check(view, None)
                if expected == "claim_patrol":
                    self.check(dict(view, seconds=1), "patrol_reset")
                    self.check(dict(view, seconds=2), "close_patrol")
                    self.check(dict(HOME, task="patrol"), None)

    def test_full_pass_requires_decreasing_counts_even_after_reward_or_pause(self):
        self.assertEqual(self.check(dict(HOME, task="patrol"), "open_patrol"), (186, 502))
        self.assertEqual(self.check(PATROL, "claim_patrol"), (219, 481))
        self.check(REWARD, "collect_patrol")
        self.assertEqual(self.check(dict(PATROL, seconds=3), "open_quick"), (98, 481))
        self.assertEqual(self.check(QUICK, "quick_ad"), (98, 400))
        self.check(REWARD, "collect_quick")
        self.series.reset_observation()
        self.check(QUICK, None)
        self.check(dict(QUICK, ads=1), "quick_ad")
        offer = dict(QUICK, ads=0)
        self.assertEqual(self.check(offer, "quick_energy"), (219, 400))
        self.check(offer, None)
        self.check(dict(offer, energy=10), None)
        self.check(dict(offer, energy_uses=1, energy=10), "quick_energy")
        self.check(dict(offer, energy_uses=0, energy=0), "close_quick")
        self.check(dict(PATROL, seconds=20), "close_patrol")
        self.check(dict(HOME, task=None), "done")
        self.assertEqual(self.series.completed, 1)

    def test_quick_is_independent_of_claim_and_requires_known_price(self):
        self.series.phase = "patrol"
        self.check(dict(PATROL, seconds=90), "open_quick")
        self.check(dict(QUICK, free=False), None)
        for changes in (
            dict(cost=None),
            dict(cost=20),
            dict(energy=None),
            dict(energy_uses=None),
            dict(ads=None),
        ):
            self.check(dict(QUICK, ads=0) | changes, None)
        self.check(dict(QUICK, ads=0, energy=9), "close_quick")

    def test_verifier_cancels_stale_inputs(self):
        def stale(before, after):
            with patch.object(daily, "detect", return_value=after):
                return verification.stale(None, before, None, self.series, None)

        self.assertTrue(stale(dict(HOME, task="patrol"), dict(HOME, bag=False)))
        self.series.phase = "patrol"
        self.assertFalse(stale(PATROL, dict(PATROL, seconds=7202)))
        self.assertTrue(stale(dict(PATROL, seconds=7200), PATROL))
        self.assertTrue(stale(PATROL, dict(PATROL, seconds=7600)))
        self.assertTrue(stale(PATROL, dict(PATROL, dot=False)))
        self.assertTrue(stale(PATROL, None))
        offer = dict(QUICK, ads=0)
        for change in (dict(cost=11), dict(energy=19), dict(energy_uses=1)):
            self.assertTrue(stale(offer, offer | change))

    def test_short_timer_and_partially_obscured_counter(self):
        self.assertEqual(daily.patrol_seconds("Patrol time: 51:48"), 3108)
        self.assertIsNone(daily.patrol_seconds("Patrol time: 60:00"))
        with (
            patch.object(daily, "energy_balance", return_value=None),
            patch.object(daily, "read", side_effect=["4966/44", "| 10/44"]),
        ):
            self.assertEqual(daily.quick_balance(None), 4966)
            self.assertIsNone(daily.quick_balance(None))

    def test_remaining_needs_a_full_number_on_retry(self):
        with patch.object(
            daily,
            "read",
            side_effect=[
                "Remaining: &",
                "Remaining: &",
                "Remaining: 4",
                "Remaining: &",
                "Remaining: 4&",
                "Remaining: &",
            ],
        ):
            self.assertEqual(daily.remaining(None, 219), 4)
            self.assertIsNone(daily.remaining(None, 219))

    def test_timer_and_dot(self):
        self.assertEqual(daily.patrol_seconds("Patrol time: 01:17:15"), 4635)
        self.assertEqual(daily.patrol_seconds("Patrol time: 08:00:00"), 28800)
        for invalid in (
            "08:00:00",
            "Patrol time: 08:00:01",
            "Patrol time: 02:60:00",
            "Patrol time: 2:00:00",
            "Patrol time: 01:23:60",
        ):
            self.assertIsNone(daily.patrol_seconds(invalid))
        frame = np.zeros((2772, 1272, 3), np.uint8)
        cv2.circle(frame, (263 * 4, 463 * 4), 22, (0, 0, 255), -1)
        self.assertFalse(daily.red_dot(frame))
        cv2.circle(frame, (153 * 4, 463 * 4), 22, (0, 0, 255), -1)
        self.assertTrue(daily.red_dot(frame))

    def test_button_and_currency_probes(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[481 * 4, 51 * 4] = [0, 193, 249]
        frame[481 * 4, 263 * 4] = [59, 224, 192]
        with (
            patch.object(daily, "footer_cross", return_value=547),
            patch.object(
                daily,
                "read",
                side_effect=["Patrol", "Quick Patrol", "Claim", "Patrol time: 02:00:01"],
            ),
        ):
            self.assertEqual(daily.patrol(frame), dict(PATROL, dot=False))
            frame[481 * 4, 263 * 4] = 0
            self.assertIsNone(daily.patrol(frame))
        frame[396 * 4, 75 * 4] = [174, 113, 190]
        frame[399 * 4, 71 * 4] = [195, 229, 254]
        frame[390 * 4 : 410 * 4, 200 * 4 : 210 * 4] = [208, 235, 100]
        for cost in [10, None]:
            with (
                patch.object(daily, "footer_cross", return_value=489),
                patch.object(
                    daily,
                    "read",
                    side_effect=["Quick Patrol", "Remaining: 2", "Remaining: 2", "Free", "x10"],
                ),
                patch.object(daily, "energy_balance", return_value=20),
            ):
                self.assertEqual(daily.quick_patrol(frame), dict(QUICK, cost=cost))
            frame[395 * 4, 203 * 4] = 0


class DailySessionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, XDG_DATA_HOME=str(self.root), LOCALAPPDATA=str(self.root))
        )
        self.phone = simulated_phone(serial="mock", mode="adb")
        self.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        self.clock = PatrolClock(data_dir() / "daily.db", "mock")

    def run_in(self, folder):
        return closing(
            Run(
                self.root / folder,
                False,
                phone=self.phone,
                mode="daily",
                clock=iter(range(0, 2000, 5)).__next__,
            )
        )

    def step(self, run, view, latest=None):
        with patch.object(daily, "detect", side_effect=[view.copy(), (latest or view).copy()]):
            run.step()

    def test_confirmed_claim_remembered_across_folders_and_replay(self):
        with self.run_in("one") as run:
            self.step(run, HOME)
            self.step(run, HOME)
            self.step(run, PATROL)
            self.assertFalse(self.clock.path.exists())
            self.step(run, REWARD, dict(PATROL, seconds=4))
            self.assertFalse(self.clock.path.exists())
        self.assertEqual(saved_options(self.root / "one").mode, "daily")
        with self.run_in("one") as run:
            run.series.finished.update(set(run.series.tasks) - {"patrol"})
            self.step(run, PATROL)
            self.assertEqual(self.phone.tap.call_count, 2)
            self.step(run, REWARD)
            self.assertTrue(self.clock.path.exists())
            self.step(run, dict(PATROL, seconds=6, dot=False))
            self.step(run, HOME)
            self.step(run, HOME)
            self.assertEqual(run.series.phase, "done")
        self.assertIsNone(saved_options(self.root / "one"))
        self.assertEqual(replay(self.root / "one")["matched"], 5)
        self.phone.tap.reset_mock()
        with self.run_in("two") as run:
            run.series.finished.update(set(run.series.tasks) - {"patrol"})
            self.step(run, HOME)
            self.step(run, HOME)
            self.assertEqual(run.series.phase, "done")
        self.phone.tap.assert_not_called()
        with closing(sqlite3.connect(self.clock.path)) as db:
            self.assertIsNotNone(db.execute("SELECT last_claim FROM patrol").fetchone()[0])

    def test_time_observation_delays_check_without_inventing_a_claim(self):
        noon = datetime(2026, 12, 30, 12).timestamp()
        self.clock.record_timer(noon, 4600)
        self.assertIsNone(self.clock.start_time(noon - 1))
        self.assertIsNone(PatrolClock(self.clock.path, "other").start_time(noon))
        game = GameContext(activity=DailyActivity())
        game.device.serial = "mock"
        for now, expected in [
            (noon + 1, "store"),
            (noon + 2600, "store"),
            (noon + 2601, "patrol"),
            (noon + 30000, "patrol"),
        ]:
            with (
                patch.object(daily, "detect", return_value=HOME.copy()),
            ):
                self.assertEqual(
                    DailyRoutine(game, self.clock, lambda: now).recognize(None)["task"],
                    expected,
                )
        with closing(sqlite3.connect(self.clock.path)) as db:
            self.assertIsNone(db.execute("SELECT last_claim FROM patrol").fetchone()[0])

    def test_rollback_followed_by_fresh_observation_discards_future_claim(self):
        now = datetime(2026, 12, 30, 12).timestamp()
        self.clock.record_claim(now + 3600, 0)
        self.assertIsNone(self.clock.start_time(now))
        self.clock.record_timer(now, 300)
        self.assertEqual(self.clock.start_time(now + 60), now - 300)

    def test_first_pass_of_new_local_day_checks_for_quick_patrol(self):
        midnight = datetime(2026, 12, 30).timestamp()
        self.clock.record_claim(midnight - 60, 0)
        self.assertIsNone(self.clock.start_time(midnight + 60))
        self.clock.record_timer(midnight + 60, 120)
        self.assertEqual(self.clock.start_time(midnight + 120), midnight - 60)

    def test_ad_wait_does_not_issue_input_on_unknown_screens(self):
        with self.run_in("ad") as run:
            self.step(run, HOME)
            self.step(run, HOME)
            self.step(run, dict(PATROL, seconds=300))
            self.step(run, QUICK)
            with patch.object(daily, "detect", side_effect=[None, QUICK]):
                run.step()
                run.step()
            self.assertEqual(self.phone.tap.call_count, 3)
            self.assertEqual(run.recorder.state, "patrol_ad")
            self.step(run, dict(QUICK, ads=1))
            self.assertEqual(self.phone.tap.call_count, 4)

    def test_quick_energy_receipt_survives_partial_video_icon(self):
        import json

        frame = self.phone.frame.return_value
        frame[396 * 4, 75 * 4] = [255, 0, 255]
        with (
            patch.object(daily, "footer_cross", return_value=489),
            patch.object(
                daily,
                "read",
                side_effect=["Quick Patrol", "Remaining: 0", "Remaining: 2", "x10"],
            ),
            patch.object(daily, "energy_balance", return_value=20),
            patch.object(daily, "energy_icon", return_value=True),
        ):
            view = daily.quick_patrol(frame)
        with self.run_in("partial") as run:
            self.step(run, HOME)
            self.step(run, HOME)
            self.step(run, dict(PATROL, seconds=100))
            self.step(run, view)
            raw, completed = run.db.execute(
                "SELECT view, completed FROM log JOIN inputs USING(frame) WHERE log.action='quick_energy'"
            ).fetchone()
            self.assertIs(json.loads(raw)["free"], False)
            self.assertIsNotNone(completed)

    def test_pause_cancels_paid_input(self):
        with self.run_in("paid") as run:
            self.step(run, HOME)
            self.step(run, HOME)
            self.step(run, dict(PATROL, seconds=100))
            offer = dict(QUICK, ads=0)
            self.step(run, offer, dict(offer, cost=None))
            (run.folder / "pause").touch()
            self.step(run, offer)
            self.assertIsNone(run.series.tasks["patrol"].pending)
            self.assertEqual(self.phone.tap.call_count, 2)

    def test_complete_route_restores_pending_sweep_and_replays_decisions(self):
        home = dict(HOME, store_icon=True, energy_icon=True, vip_y=211, modes=True, quests=True)
        self.phone.send_input.return_value = True

        def enter(run):
            self.step(run, home)
            self.step(run, home)

        top = dict(screen="modes", bottom=False)
        bottom = dict(top, bottom=True)
        ticket = dict(screen="sweep", mode="mine", tickets=1)
        with self.run_in("route") as run:
            enter(run)
            self.step(run, dict(PATROL, seconds=400, dot=False))
            enter(run)
            self.step(run, dict(screen="chests", silver=None, obsidian=None))
            self.step(run, dict(screen="gems", offer=None))
            self.step(run, dict(screen="coins", offer=None))
            enter(run)
            self.step(run, dict(screen="energy", pack=False, ads=0))
            enter(run)
            self.step(run, dict(screen="vip", available=False))
            enter(run)
            self.step(run, top)
            self.step(run, ticket)
        with self.run_in("route") as run:
            taps = self.phone.tap.call_count
            self.step(run, ticket)
            self.assertEqual(self.phone.tap.call_count, taps)
            self.step(run, dict(screen="notice", footer_y=623))
            self.step(run, dict(screen="daily_reward"))
            self.step(run, dict(ticket, tickets=0))
            self.step(run, top)
            self.step(run, bottom)
            self.step(run, dict(ticket, mode="pet", tickets=0))
            self.step(run, bottom)
            offer = dict(screen="dive", tickets=1, cost=1)
            self.step(run, offer, dict(offer, cost=None))
            self.step(run, offer)
            self.step(run, dict(screen="dive_modifiers"))
            self.step(
                run,
                dict(
                    screen="dive_skills", skills=["Skilled Fighter", "Ice Mastery", "Darkside"]
                ),
            )
            self.step(run, dict(screen="dive_board", depth=1))
            self.step(run, dict(screen="dive_result"))
            self.step(run, dict(screen="dive", tickets=0))
            self.step(run, top)
            enter(run)
            self.step(run, dict(screen="quests", milestone=None))
            enter(run)
            self.assertEqual(run.series.phase, "done")
            self.assertEqual(run.series.finished, set(run.series.tasks))
            self.assertEqual(self.phone.send_input.call_count, 2)
            self.phone.hold.assert_called_once()
            actions = [
                row[0]
                for row in run.db.execute("SELECT action FROM log WHERE action IS NOT NULL")
            ]
            self.assertEqual(actions.count("sweep"), 1)
            self.assertEqual(actions.count("dive_start"), 1)
        self.assertEqual(replay(self.root / "route")["matched"], len(actions))
