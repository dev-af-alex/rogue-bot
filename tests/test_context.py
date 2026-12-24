import unittest

from tests.support import make_session


class ContextTest(unittest.TestCase):
    def test_event_reset_preserves_attempt_until_result(self):
        run = make_session(self)
        run.apply({"screen": "home", "map_name": "Atlantis"}, "home")
        run.apply({"screen": "path", "tokens": 86}, "right")
        run.apply({"screen": "skills"}, "Fire Weapon")
        run.recheck({"screen": "settling", "cards": ["Ice Weapon"]})
        self.assertEqual(run.event.partial_cards, ["Ice Weapon"])
        run.reset_observation()
        self.assertIsNone(run.event.partial_cards)
        attempt = run.series.attempt
        self.assertEqual(attempt.skills, {"Fire Weapon"})
        self.assertEqual(attempt.tokens, 86)
        self.assertEqual(attempt.map_name, "Atlantis")
        run.apply({"screen": "victory"}, "victory")
        self.assertEqual(run.series.completed, 1)
        self.assertIsNot(run.series.attempt, attempt)
        self.assertEqual(run.series.attempt.skills, set())
        self.assertIsNone(run.series.attempt.tokens)
