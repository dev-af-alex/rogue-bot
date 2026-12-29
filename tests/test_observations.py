import json
import unittest
from unittest.mock import patch

from rogue_bot.adapters.codex import parse_view
from rogue_bot.adapters.vision import verification
from rogue_bot.application.session import plan
from rogue_bot.domain.series import Series


class OfferVerificationTest(unittest.TestCase):
    def setUp(self):
        self.series = Series(1, phase="playing")
        self.shop = parse_view(
            json.dumps(
                dict(screen="shop", skills=["Fire Weapon", "", ""], stat="", refresh=False)
            )
        )
        self.point = plan(self.shop, self.series, set(), None)[1]
        self.assertIsNotNone(self.point)
        self.enterContext(patch.object(verification, "preview"))
        self.enterContext(patch.object(verification, "changed", return_value=False))
        self.pixels = self.enterContext(
            patch.object(verification, "button_changed", return_value=False)
        )

    def stale(self, expected, actual):
        with patch.object(verification, "local", return_value=actual):
            return verification.stale(None, expected, self.point, self.series, None)

    def test_codex_shop_needs_fresh_local_confirmation_but_has_no_balance_field(self):
        local = dict(self.shop, balance_label="123")
        self.assertFalse(self.stale(self.shop, local))
        self.assertTrue(self.stale(self.shop, None))
        self.assertTrue(self.stale(self.shop, {"screen": "camp"}))
        for change in (
            dict(skills=["", "", "Fire Weapon"]),
            dict(stat="ATK"),
            dict(refresh=True),
            dict(shifted=True),
        ):
            self.assertTrue(self.stale(self.shop, local | change))
        self.pixels.return_value = True
        self.assertTrue(self.stale(self.shop, local))

    def test_shop_rejection_identifies_the_guard_without_relaxing_it(self):
        shop = dict(self.shop, balance_label="123")
        for reason, changes in (
            ("stock", {"skills": ["", "Fire Weapon", ""]}),
            ("stock", {"stat": "HP"}),
            ("refresh_available", {"refresh": True}),
            ("balance", {"balance_label": "99"}),
            ("layout", {"shifted": True}),
            ("screen", {"screen": "wait"}),
            ("button", {}),
            ("image", {}),
        ):
            metrics = {}
            self.pixels.return_value = reason == "button"
            with (
                self.subTest(reason=reason),
                patch.object(verification, "local", return_value=shop | changes),
                patch.object(verification, "changed", return_value=reason == "image"),
            ):
                self.assertTrue(
                    verification.stale(
                        None, shop, self.point, self.series, None, metrics=metrics
                    )
                )
                self.assertEqual(metrics, {"shop_rejection": reason})

    def test_local_shop_detects_balance_change(self):
        local = dict(self.shop, balance_label="123")
        self.assertFalse(self.stale(local, local))
        self.assertTrue(self.stale(local, dict(local, balance_label="100")))

    def test_first_rejection_wins_and_shifted_layout_skips_standard_pixels(self):
        self.pixels.return_value = True
        for shifted in (False, True):
            shop = dict(self.shop, balance_label="123", shifted=shifted)
            changed = dict(shop, balance_label="99", stat="HP")
            with patch.object(verification, "local", return_value=changed) as read:
                self.assertEqual(
                    verification.rejection(None, shop, self.point, self.series, None),
                    "stock",
                )
                read.assert_called_once()
            self.pixels.assert_not_called()
            self.assertEqual(self.stale(shop, shop), not shifted)
            self.assertEqual(self.pixels.call_count, int(not shifted))
            self.pixels.reset_mock()

    def test_identical_cards_in_different_power_steps_need_new_confirmation(self):
        from rogue_bot.domain.encounters import SkillSelectionContext
        from rogue_bot.domain.observations import SkillObservation

        selection = SkillSelectionContext()
        single = dict(screen="skills", skills=["Fire Wave", "Cleave", "Warrior"])
        first = dict(single, power_step=1)
        second = dict(single, power_step=2)
        self.assertFalse(selection.accepting_input(single, 0))
        self.assertFalse(selection.accepting_input(first, 1))
        self.assertFalse(selection.accepting_input(second, 2))
        self.assertTrue(selection.accepting_input(second, 3))
        self.assertFalse(SkillObservation.from_view(single).confirmed_by(first))

    def test_forced_card_requires_same_dialog_and_layout(self):
        for shifted in (False, True):
            skills = dict(screen="skills", skills=["Trash"], settled=True, shifted=shifted)
            current = dict(screen="settling", cards=["Trash"], shifted=shifted)
            self.assertFalse(self.stale(skills, current))
            self.assertTrue(self.stale(skills, dict(current, shifted=not shifted)))
            self.assertTrue(self.stale(skills, dict(current, screen="event")))
            self.assertTrue(self.stale(skills, dict(current, cards=["Trash", "Fire Weapon"])))


class TransitionTest(unittest.TestCase):
    def test_energy_change_alone_is_not_a_transition(self):
        from rogue_bot.application.actions import ActionVerifier, Transition
        from rogue_bot.application.context import GameContext

        verifier = ActionVerifier(GameContext())
        view = dict(screen="challenge", level=82, ready_y=405, energy=15)
        previous = ("ready", None, view)
        self.assertIs(
            verifier.transition(
                previous, None, dict(view, energy=None), "ready", (159, 405), 0.1
            ),
            Transition.WAIT,
        )
        self.assertIs(
            verifier.transition(previous, None, dict(view, level=83), "ready", (159, 405), 0.1),
            Transition.READY,
        )

    def test_switch_from_model_to_local_ocr_does_not_repeat_shop_purchase(self):
        from rogue_bot.application.actions import ActionVerifier, Transition
        from rogue_bot.application.context import GameContext

        verifier = ActionVerifier(GameContext())
        offer = dict(screen="shop", skills=["Fire Weapon", "", ""], stat="", refresh=False)
        previous = ("Fire Weapon", None, offer)
        self.assertIs(
            verifier.transition(
                previous, None, dict(offer, balance_label="123"), "Fire Weapon", (270, 355), 0.1
            ),
            Transition.WAIT,
        )
