import unittest

from tests.support import make_session


class ContextTest(unittest.TestCase):
    def test_game_layout_and_last_menu_balance_outlive_an_attempt(self):
        from rogue_bot.domain.layout import HIGHER, STANDARD

        run = make_session(self)
        run.apply(
            {"screen": "home", "mode": "adventure", "shifted": True, "energy": 55}, "home"
        )
        run.apply({"screen": "shop", "balance_label": "123"}, "exit")
        self.assertEqual(run.series.attempt.tokens, 123)
        run.apply({"screen": "victory"}, "victory")
        self.assertEqual(run.game.layout, HIGHER)
        self.assertEqual(run.game.last_energy, 55)
        run.apply({"screen": "home", "mode": "adventure"}, "home")
        self.assertEqual(run.game.layout, STANDARD)
        self.assertIsNone(run.game.last_energy)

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
