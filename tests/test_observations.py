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

    def test_local_shop_detects_balance_change(self):
        local = dict(self.shop, balance_label="123")
        self.assertFalse(self.stale(local, local))
        self.assertTrue(self.stale(local, dict(local, balance_label="100")))

    def test_forced_card_requires_same_dialog_and_layout(self):
        for shifted in (False, True):
            skills = dict(screen="skills", skills=["Trash"], settled=True, shifted=shifted)
            current = dict(screen="settling", cards=["Trash"], shifted=shifted)
            self.assertFalse(self.stale(skills, current))
            self.assertTrue(self.stale(skills, dict(current, shifted=not shifted)))
            self.assertTrue(self.stale(skills, dict(current, screen="event")))
            self.assertTrue(self.stale(skills, dict(current, cards=["Trash", "Fire Weapon"])))
