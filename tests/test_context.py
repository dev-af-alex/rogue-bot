import unittest

from tests.support import make_session


class ContextTest(unittest.TestCase):
    def test_invalid_campaign_counters_are_not_treated_as_readings(self):
        run = make_session(self)
        run.apply({"screen": "speed", "multiplier": 2}, "speed")
        run.apply({"screen": "path", "tokens": 0}, "left")
        attempt = run.series.attempt
        self.assertEqual((attempt.speed, attempt.tokens), (2, 0))
        run.apply({"screen": "speed", "multiplier": True}, "speed")
        run.apply({"screen": "path", "tokens": "invalid"}, "left")
        self.assertIsNone(attempt.speed)
        self.assertIsNone(attempt.tokens)

    def test_activity_selection_separates_campaign_and_cast_state(self):
        from rogue_bot.application.context import apply_action
        from rogue_bot.domain.fishing import FishingActivity
        from rogue_bot.domain.series import CampaignActivity, create_activity

        campaign = create_activity(3)
        fishing = create_activity(3, mode="fishing", release_rare=True)
        self.assertIsInstance(campaign, CampaignActivity)
        self.assertIsInstance(fishing, FishingActivity)
        self.assertFalse(hasattr(campaign, "checked_lakes"))
        self.assertFalse(hasattr(fishing, "attempt"))
        self.assertIsNone(fishing.limit)
        apply_action(fishing, {"map_name": "A"}, "next_lake")
        apply_action(fishing, {"cost": 1}, "aim")
        apply_action(fishing, {}, "cast")
        self.assertEqual(fishing.context.checked_lakes, {"A"})
        self.assertEqual(fishing.context.bait_cost, 1)
        self.assertIsNotNone(fishing.context.exchange)
        self.assertEqual((campaign.completed, campaign.phase), (0, "initial"))

    def test_device_and_player_have_independent_lifetimes(self):
        from rogue_bot.application.context import DeviceContext, GameContext
        from rogue_bot.domain.layout import HIGHER, STANDARD

        game = GameContext()
        game.connect(DeviceContext("a", "adb"))
        game.observe(dict(screen="home", mode="adventure", energy=5, shifted=True))
        self.assertEqual(game.device.profile.layout, HIGHER)
        game.connect(DeviceContext("b", "grpc"))
        self.assertEqual(game.device.profile.layout, STANDARD)
        self.assertIsNone(game.navigation.screen)
        self.assertIsNone(game.player.energy)
        if game.player.last_energy is None:
            self.fail("Changing devices erased the last energy reading")
        self.assertEqual(game.player.last_energy.value, 5)

    def test_layout_change_on_either_device_cancels_an_identical_offer(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.application.context import DeviceContext, GameContext
        from rogue_bot.domain.series import Series

        game = GameContext(activity=Series(1))
        for shifted in (False, True):
            game.connect(DeviceContext(str(shifted), "grpc"))
            offer = dict(screen="skills", skills=["A", "B", "C"], reroll=False, shifted=shifted)
            game.observe(offer)
            with (
                patch(
                    "rogue_bot.adapters.vision.skill_cards.skill_dialog", return_value=offer
                ) as detect,
                patch("rogue_bot.adapters.vision.verification.preview"),
                patch(
                    "rogue_bot.adapters.vision.verification.button_changed", return_value=False
                ),
                patch("rogue_bot.adapters.vision.verification.changed", return_value=False),
            ):
                point = game.device.profile.layout.skill_point(0)
                self.assertFalse(stale(None, offer, point, game.activity, None))
                detect.return_value = dict(offer, shifted=not shifted)
                self.assertTrue(stale(None, offer, point, game.activity, None))

    def test_standard_offer_also_requires_unchanged_button_pixels(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.verification import stale
        from rogue_bot.domain.series import Series

        offer = {"screen": "skills", "skills": ["A", "B", "C"], "reroll": False}
        with (
            patch("rogue_bot.adapters.vision.skill_cards.skill_dialog", return_value=offer),
            patch("rogue_bot.adapters.vision.verification.preview"),
            patch("rogue_bot.adapters.vision.verification.button_changed", return_value=True),
        ):
            self.assertTrue(stale(None, offer, (156, 305), Series(1), None))

    def test_partial_cards_must_stabilize_in_the_same_layout(self):
        from rogue_bot.domain.encounters import EncounterContext

        event = EncounterContext()
        offer = {"screen": "settling", "cards": ["Trash"]}
        self.assertEqual(event.recheck(offer, lambda: 0)["screen"], "wait")
        higher = dict(offer, shifted=True)
        self.assertEqual(event.recheck(higher, lambda: 1)["screen"], "wait")
        self.assertTrue(event.recheck(higher, lambda: 2)["settled"])

    def test_both_layouts_map_the_label_and_tap_to_the_same_card(self):
        from rogue_bot.domain.layout import HIGHER, STANDARD

        for layout, rows, taps in [
            (STANDARD, (266, 349, 432), (305, 388, 471)),
            (HIGHER, (252, 335, 418), (291, 374, 457)),
        ]:
            self.assertEqual(layout.skill_rows(), rows)
            self.assertEqual(tuple(layout.skill_point(i)[1] for i in range(3)), taps)
        self.assertEqual(STANDARD.skill_rows(raised=True), (241, 324, 407, 490))
        self.assertEqual(STANDARD.skill_point(3, raised=True), (156, 529))

    def test_confirmed_interruption_uses_a_start_without_inventing_a_result(self):
        from rogue_bot.adapters.storage import journal
        from rogue_bot.domain.series import Series

        run = make_session(self)
        run.db.execute("INSERT INTO log VALUES (0,'first','{}','home',0)")
        run.db.commit()
        with self.assertRaises(ValueError):
            journal.confirm_interruption(run.db, attempt=2)
        journal.confirm_interruption(run.db, attempt=1)
        with self.assertRaises(ValueError):
            journal.confirm_interruption(run.db, attempt=1)
        run.series = Series(2)
        run.restore()
        self.assertEqual(run.series.completed, 0)
        self.assertEqual(run.series.interrupted, 1)
        self.assertEqual(run.series.next_home(), "home")
        run.apply({"screen": "home"}, "home")
        run.apply({"screen": "victory"}, "victory")
        self.assertEqual(run.series.next_home(), "done")
        self.assertEqual(run.series.completed, 1)

    def test_interruption_never_closes_an_unconfirmed_input(self):
        from rogue_bot.adapters.storage import journal

        run = make_session(self)
        journal.begin_input(run.db, "first", "home")
        with self.assertRaises(RuntimeError):
            journal.confirm_interruption(run.db, attempt=1)
        self.assertTrue(journal.input_pending(run.db))

    def test_game_layout_and_last_menu_balance_outlive_an_attempt(self):
        from rogue_bot.domain.layout import HIGHER, STANDARD

        run = make_session(self)
        run.apply(
            {"screen": "home", "mode": "adventure", "shifted": True, "energy": 55}, "home"
        )
        run.apply({"screen": "shop", "balance_label": "123"}, "exit")
        self.assertEqual(run.series.attempt.tokens, 123)
        run.apply({"screen": "victory"}, "victory")
        self.assertEqual(run.game.device.profile.layout, HIGHER)
        self.assertEqual(run.game.player.last_energy.value, 55)
        self.assertIsNone(run.game.player.energy)
        run.apply({"screen": "home", "mode": "adventure"}, "home")
        self.assertEqual(run.game.device.profile.layout, STANDARD)
        self.assertIsNone(run.game.player.energy)

    def test_miner_exit_discards_local_history_only(self):
        run = make_session(self)
        run.apply({"screen": "home", "map_name": "Atlantis"}, "home")
        run.apply({"screen": "path", "tokens": 54}, "left")
        run.apply({"screen": "skills"}, "Fire Weapon")
        before = run.series.attempt
        view = {"screen": "miner", "picks": 3, "cell": [2, 1]}
        run.recheck(view)
        run.apply(view, "dig")
        self.assertEqual(before.encounter.miner.last_cell, (2, 1))
        run.apply({"screen": "miner", "picks": 0, "leave": True}, "leave")
        self.assertIsNone(before.encounter.miner)
        self.assertIs(run.series.attempt, before)
        self.assertEqual((before.tokens, before.skills), (54, {"Fire Weapon"}))

    def test_new_attempt_never_inherits_a_partial_offer(self):
        run = make_session(self)
        run.apply({"screen": "home"}, "home")
        offer = {"screen": "settling", "cards": ["Trash"]}
        run.recheck(offer)
        run.apply({"screen": "victory"}, "victory")
        run.apply({"screen": "home"}, "home")
        self.assertEqual(run.recheck(offer)["screen"], "wait")

    def test_event_reset_preserves_attempt_until_result(self):
        run = make_session(self)
        run.apply({"screen": "home", "map_name": "Atlantis"}, "home")
        run.apply({"screen": "path", "tokens": 86}, "right")
        run.apply({"screen": "skills"}, "Fire Weapon")
        run.recheck({"screen": "settling", "cards": ["Ice Weapon"]})
        self.assertEqual(run.event.selection.partial_cards, ["Ice Weapon"])
        run.reset_observation()
        self.assertIsNone(run.event.selection.partial_cards)
        attempt = run.series.attempt
        self.assertEqual(attempt.skills, {"Fire Weapon"})
        self.assertEqual(attempt.tokens, 86)
        self.assertEqual(attempt.map_name, "Atlantis")
        run.apply({"screen": "victory"}, "victory")
        self.assertEqual(run.series.completed, 1)
        self.assertIsNot(run.series.attempt, attempt)
        self.assertEqual(run.series.attempt.skills, set())
        self.assertIsNone(run.series.attempt.tokens)
