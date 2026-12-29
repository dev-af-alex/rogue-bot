import unittest

from rogue_bot.application.context import GameContext
from rogue_bot.application.scheduler import Scheduler, Task
from rogue_bot.domain.series import create_activity

HOUR = 3600


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.game = GameContext(activity=create_activity(3))
        self.game.navigation.observe("home")
        self.patrol = Task.patrol(last_claim=0)
        self.schedule = Scheduler(self.game, [self.patrol])

    def reserve(self, now, **kwargs):
        return self.schedule.reserve(now, input_pending=False, **kwargs)

    def test_patrol_waits_for_two_hours_then_saturates_at_eight(self):
        self.assertIsNone(self.reserve(2 * HOUR - 1))
        self.assertEqual(self.reserve(2 * HOUR), self.patrol)
        self.assertIsNone(self.reserve(8 * HOUR))
        self.schedule.confirm(self.patrol, 8 * HOUR)
        self.assertIsNone(self.reserve(9 * HOUR))
        self.assertEqual(self.reserve(10 * HOUR).name, "patrol")
        self.assertEqual(self.patrol.accumulated(11 * HOUR), 8 * HOUR)

    def test_defer_until_home_and_block_unknown_receipts_or_cancellation(self):
        self.game.confirm({"screen": "join"}, "join")
        self.assertIsNone(self.reserve(8 * HOUR))
        self.game.confirm({"screen": "victory"}, "victory")
        self.game.navigation.observe("notice")
        self.assertIsNone(self.reserve(8 * HOUR))
        self.game.navigation.observe("home")
        self.assertIsNone(self.schedule.reserve(8 * HOUR, input_pending=True))
        self.assertIsNone(self.reserve(8 * HOUR, cancelled=True))
        self.assertEqual(self.reserve(8 * HOUR), self.patrol)
        self.schedule.cancel_before_input(self.patrol)
        self.assertEqual(self.reserve(8 * HOUR), self.patrol)

    def test_priority_and_task_scoped_budgets(self):
        tasks = [
            Task("tickets", priority=10, currency="ticket", cost=1),
            Task("run", priority=5, currency="energy", cost=5),
            self.patrol,
        ]
        self.schedule = Scheduler(
            self.game, tasks, budgets={("run", "energy"): 5, ("tickets", "energy"): 10}
        )
        task = self.reserve(3 * HOUR)
        self.assertEqual(task.name, "run")
        self.schedule.confirm(task, 3 * HOUR)
        self.assertEqual(self.reserve(3 * HOUR), self.patrol)

    def test_budget_is_debited_only_on_confirmation(self):
        action = Task("run", currency="energy", cost=5, interval=60)
        self.schedule = Scheduler(self.game, [action], budgets={("run", "energy"): 5})
        self.assertIs(self.reserve(10), action)
        self.schedule.cancel_before_input(action)
        self.assertIs(self.reserve(20), action)
        self.schedule.confirm(action, 20)
        with self.assertRaises(ValueError):
            self.schedule.confirm(action, 20)
        self.assertIsNone(self.reserve(100))

    def test_reservation_is_bound_to_the_actual_task(self):
        self.assertIs(self.reserve(2 * HOUR), self.patrol)
        other = Task.patrol(last_claim=0)
        with self.assertRaises(ValueError):
            self.schedule.confirm(other, 2 * HOUR)
        with self.assertRaises(ValueError):
            self.schedule.cancel_before_input(other)
        self.schedule.cancel_before_input(self.patrol)

    def test_fishing_cannot_be_interrupted(self):
        self.game.activity = create_activity(None, mode="fishing")
        self.assertIsNone(self.reserve(10 * HOUR))
