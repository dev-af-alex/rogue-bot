import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import (
    events,
    ocr,
    screens,
)
from rogue_bot.application.session import plan
from rogue_bot.domain import strategy
from rogue_bot.domain.series import Series
from tests.support import decide, make_session


class VendorTest(unittest.TestCase):
    def test_forced_pair_preserves_basic_attacks_in_either_order(self):
        trip = "50% chance to trip and take damage instead of Basic Attacking"
        initiative = "Enemies will always act first"
        self.assertEqual(strategy.vendor_side(trip, initiative), "right")
        self.assertEqual(strategy.vendor_side(initiative + ".", trip), "left")
        self.assertIsNone(strategy.vendor_side(trip, "Enemies act first"))

    def test_either_side_can_have_a_dangerous_curse(self):
        for curse in (
            "50% chance to trip when attacking.",
            "You get tripped.",
            "Tripping on attack",
            "Enemies always move first.",
            "Enemy attacks first",
            "Enemies go first",
            "Enemies will attack you first.",
        ):
            with self.subTest(curse=curse):
                safe = "Shop prices are doubled."
                self.assertEqual(strategy.vendor_side(curse, safe), "right")
                self.assertEqual(strategy.vendor_side(safe, curse), "left")

    def test_ties_preserve_hp_then_revives(self):
        revives = "Revives are disabled."
        self.assertEqual(strategy.vendor_side(revives, "Shop prices are doubled."), "right")
        self.assertEqual(
            strategy.vendor_side(revives, "Lose 5% Max HP after each battle"), "left"
        )
        self.assertEqual(strategy.vendor_side(revives, "Enemies attack first"), "left")

    def test_no_blind_signing(self):
        for left, right in [
            ("", "Enemies attack first"),
            ("???", "abcd"),
            ("Chance to trip", "Enemies act first"),
        ]:
            self.assertIsNone(strategy.vendor_side(left, right))

    def test_vendor_uses_sign_buttons_only_during_play(self):
        series = Series(1, phase="playing")
        for curses, choice in [
            (
                ["Enemies move first.", "Shop prices are doubled."],
                ("right", (237, 657)),
            ),
            (["Revives are disabled.", "Chance to trip"], ("left", (80, 657))),
        ]:
            view = {"screen": "vendor", "curses": curses}
            self.assertEqual(plan(view, series, set(), None), choice)
            self.assertEqual(plan(view, Series(1), set(), None), (None, None))


class BanditDiceTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.labels = {(19, 95, 301, 135): "Captured by Bandits!"}
        self.enterContext(patch.object(ocr, "read", self.read_label))

    def read_label(self, frame, box, *args):
        return self.labels.get(box, "")

    def test_automatic_rolls_get_time_to_finish_but_cannot_block_forever(self):
        from rogue_bot.domain.encounters import EncounterContext

        event = EncounterContext()
        rolling = events.event_screen(self.frame, None)
        for elapsed in (0, 2.85, 5.7, 7):
            view = event.recheck(rolling, lambda: elapsed)
            self.assertEqual(view, {"screen": "wait", "reason": "bandit dice"})
            self.assertIsNone(decide(view, set()))
        self.assertIsNone(event.recheck(rolling, lambda: 8))

    def test_higher_bandit_banner_only_waits_until_continue_appears(self):
        self.labels = {(19, 60, 301, 100): "Captured by Bandits!"}
        self.assertEqual(
            events.event_screen(self.frame, None), {"screen": "retry", "reason": "bandit dice"}
        )
        self.labels[77, 650, 245, 684] = "Tap to continue"
        self.assertEqual(events.event_screen(self.frame, None), {"screen": "dismiss"})

    def test_one_obscured_letter_still_requires_the_rest_of_the_title(self):
        for title in ("Capt2red by Bandits!", "Captcred by Bandits!", "Captfred by Bandits!"):
            with self.subTest(title=title):
                self.labels[19, 95, 301, 135] = title
                self.assertEqual(
                    events.event_screen(self.frame, None),
                    {"screen": "retry", "reason": "bandit dice"},
                )
        self.labels[19, 95, 301, 135] = "Defeated by Bandits!"
        self.assertIsNone(events.event_screen(self.frame, None))

    def test_continue_prompt_takes_priority_over_dice_wait(self):
        from rogue_bot.domain.encounters import EncounterContext

        event = EncounterContext()
        rolling = events.event_screen(self.frame, None)
        self.assertEqual(event.recheck(rolling, lambda: 0)["screen"], "wait")
        self.labels[77, 650, 245, 684] = "Tap to Continue"
        prompt = events.event_screen(self.frame, None)
        self.assertEqual(decide(event.recheck(prompt, lambda: 1), set()), "dismiss")


class EventChoiceTest(unittest.TestCase):
    def test_confirmed_card_outcomes(self):
        cases = [
            (
                "a moment to rest",
                "Rest",
                "Eat",
                "Restore 100% HP",
                "Improve 2 Existing Skills",
                "right",
            ),
            (
                "generous fairy's new blessing",
                "Special Blessing",
                "Regular Blessing",
                "Replace oe Cleave witha Random Skill of the same Rarity",
                "Upgradea Skill",
                "right",
            ),
            (
                "the boiling springs",
                "Enter Hot Spring",
                "Leave",
                "Gain +5% Max HP Take -8% HP Damage",
                "Walk Away",
                "right",
            ),
            (
                "another deal with the devil",
                "Sign",
                "Leave",
                "Learn 1 Legendary Skill Forget 2 Common Skills",
                "Walk Away",
                "right",
            ),
            (
                "potion maker's new brew",
                "Green Potion",
                "Blue Potion",
                "Upgrade a Random Skill",
                "Learna Common Skill",
                "left",
            ),
            (
                "the mysterious herb",
                "Make Tea",
                "Eat It",
                "Upgrade a Random Skill",
                "Replace a random skill with another skill of a higher rarity",
                "left",
            ),
            (
                "a disorienting vista",
                "Resist",
                "Gaze",
                "-30% Max HP",
                "Forget a Random Skill",
                "right",
            ),
            (
                "generous fairy's new blessing",
                "Special Blessing",
                "Regular Blessing",
                "Replace Dodge Rate Up with a Random Skill of the same Rarity",
                "Upgradea Skill",
                "right",
            ),
            (
                "the fairy prince",
                "Refuse",
                "Embarass Yourself",
                "Get sent to jail",
                "Forgeta Random Skill",
                "left",
            ),
            (
                "the slime culinarian",
                "Indulge",
                "Refuse",
                "Pay 75 Shop Tokens Receive a Random Reward",
                "Walk Away",
                "right",
            ),
            (
                "another abandoned cart",
                "Grab Some Coins",
                "Grab Many Coins",
                "Gain +50 Shop Tokens",
                "Gain +150 Shop Tokens Lose -25% ATK",
                "left",
            ),
            (
                "haunting spirits",
                "Embrace Darkness",
                "Ignore",
                "Lose -40% Max HP Gain +5%",
                "Walk Away",
                "right",
            ),
            (
                "a deal you can refuse",
                "Accept",
                "Refuse",
                "Lose ALL Shop Tokens Buff tiles",
                "Walk Away",
                "right",
            ),
            (
                "a deal you cannot refuse",
                "Refuse",
                "Accept",
                "Lose ALL your Shop Tokens",
                "All Buff tiles become Debuff tiles (12 tiles affected)",
                "left",
            ),
        ]
        for title, left, right, a, b, side in cases:
            with (
                self.subTest(title=title),
                patch(
                    "rogue_bot.adapters.vision.ocr.read",
                    side_effect=[left, right, a, b, left, right, b, a],
                ),
            ):
                self.assertEqual(events.card_event(None, title)["side"], side)
                self.assertIsNone(events.card_event(None, title))

    def test_recheck_forced_trade_before_losing_tokens(self):
        view = {"screen": "event", "side": "left", "reason": "a deal you cannot refuse"}
        run = make_session(self)
        run.phone = Mock()
        with patch("rogue_bot.adapters.vision.verification.local", side_effect=[view, None]):
            self.assertFalse(run.stale(view, (103, 553)))
            self.assertTrue(run.stale(view, (103, 553)))

    def test_kidnapped_receipt_requires_both_confirmation_and_continue(self):
        frame = np.full((2772, 1272, 3), 130, dtype=np.uint8)
        labels = {(4, 360, 315, 395): "Kidnapped!"}
        message = (49, 470, 270, 500)
        footer = (77, 650, 245, 684)

        def read(frame, rect, *args, **kwargs):
            return labels.get(rect, "")

        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=read):
            labels[footer] = "Tap to Continue"
            self.assertEqual(screens.local(frame)["screen"], "unknown")
            labels[message] = "You lost 100 Shop Tokens"
            self.assertEqual(screens.local(frame)["screen"], "dismiss")
            del labels[footer]
            self.assertEqual(screens.local(frame)["screen"], "unknown")

    def test_higher_token_cost_requires_silver_icon_and_rechecked_balance(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        icon = ocr.crop(frame, (4, 42, 26, 49))
        icon[:] = (242, 203, 152)
        labels = {
            (4, 360, 315, 395): "Kidnapped!",
            (40, 470, 161, 500): "Escape",
            (166, 470, 284, 500): "Pay Them",
            (50, 601, 153, 666): "-25% Max HP",
            (163, 601, 287, 679): "Lose 100 Shop Tokens",
            (25, 35, 72, 58): "375",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertEqual(view["reason"], "Pay Them")
            self.assertFalse(stale(frame, view, (215, 553), Series(1), None))
            labels[25, 35, 72, 58] = "99"
            self.assertTrue(stale(frame, view, (215, 553), Series(1), None))
            labels[25, 35, 72, 58] = "375"
            icon[:] = 75
            self.assertTrue(stale(frame, view, (215, 553), Series(1), None))

    def test_kidnapped_only_pays_confirmed_affordable_token_cost(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        labels = ["Escape", "Pay Them", "-25% Max\nHP", "Lose 100\nShop\nTokens", "100"]
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels):
            view = events.choice_event(frame, "kidnapped!")
        self.assertEqual(
            plan(view, Series(1, phase="playing"), set(), None), ("right", (215, 553))
        )
        for index, value in [
            (0, "Leave"),
            (1, "Buy"),
            (2, "Free"),
            (3, "Lose 100 Gems"),
            (3, "Lose 200 Shop Tokens"),
            (4, "99"),
            (4, "?"),
        ]:
            altered = labels.copy()
            altered[index] = value
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=altered):
                self.assertIsNone(events.choice_event(frame, "kidnapped!"))
        run = make_session(self)
        run.phone = Mock()
        with patch("rogue_bot.adapters.vision.verification.local", side_effect=[view, None]):
            self.assertFalse(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))

    def test_check_both_labels_and_costs_before_event_tap(self):
        for title, labels, side in [
            (
                "goblin encampment",
                ["Sneak In", "Raid Camp", "Lose -15% Max HP", "Legendary Skill"],
                "right",
            ),
            (
                "the magical shop taxi",
                ["No Thanks", "Travel to Shop", "Heal +15%", "Pay 50 Shop"],
                "left",
            ),
        ]:
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels):
                self.assertEqual(events.choice_event(None, title)["side"], side)
            with patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=labels[:-1] + ["Unexpected cost"],
            ):
                self.assertIsNone(events.choice_event(None, title))

    def test_higher_vendor_checks_both_sign_buttons_and_curses(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        frame[62 * 4, 38 * 4] = (65, 20, 145)
        labels = {
            (50, 47, 272, 77): "Cursed Vendor",
            (30, 623, 130, 652): "Sign",
            (183, 623, 282, 652): "Sign",
            (12, 523, 148, 603): "EXP gain is halved.",
            (169, 523, 305, 603): "Lose HP.",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertIsNotNone(view)
            run = Series(1, phase="playing")
            self.assertEqual(plan(view, run, set(), frame), ("left", (80, 639)))
            self.assertFalse(stale(frame, view, (80, 639), run, None))
            labels[169, 523, 305, 603] = "Enemies act first."
            self.assertTrue(stale(frame, view, (80, 639), run, None))
            del labels[183, 623, 282, 652]
            self.assertIsNone(screens.local(frame))

    def test_vendor_checks_both_contracts_again_before_tapping(self):
        run = make_session(self)
        run.phone = Mock()
        view = {
            "screen": "vendor",
            "curses": ["Revives are disabled.", "Shop prices are doubled."],
        }
        with patch(
            "rogue_bot.adapters.vision.events.cursed_vendor",
            side_effect=[view, dict(view, curses=view["curses"][::-1])],
        ):
            self.assertFalse(run.stale(view, (237, 657)))
            self.assertTrue(run.stale(view, (237, 657)))

    def test_free_common_skill_over_a_max_hp_trade(self):
        for title, free, paid, cost in [
            ("the dark fissure", "Peek", "Put Arm Inside", "Lose -50% Max HP"),
            ("two fight, the third benefits", "Observe", "Steal", "Lose -25% Max HP"),
        ]:
            with patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=[free, paid, "Learna\nCommon\nSkill", cost],
            ):
                self.assertEqual(events.choice_event(None, title)["side"], "left")
            with patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=[free, paid, "Lose HP", cost],
            ):
                self.assertIsNone(events.choice_event(None, title))
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=[paid, free]):
                self.assertIsNone(events.choice_event(None, title))
