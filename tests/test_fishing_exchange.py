"""Synthetic scales and a simulated phone. No game images or device required."""

import unittest
from unittest.mock import Mock, patch

from rogue_bot.adapters.vision import fishing, verification
from rogue_bot.application.session import plan
from rogue_bot.domain.fishing import EXCHANGE_SCREENS, Exchange, Line
from rogue_bot.domain.series import Series


class FishingExchangeTest(unittest.TestCase):
    def test_middle_bait_offer_requires_tackle_and_correct_limit_on_recheck(self):
        import numpy as np

        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        labels = {
            (2, 10, 113, 35): "Fishing Event",
            (145, 15, 175, 34): "1",
            (85, 146, 232, 174): "Exchange Shop",
            (28, 201, 107, 221): "Bonus Sticker",
            (120, 201, 199, 221): "Fishing Bait",
            (122, 270, 195, 286): "Event Limit: 0/20",
            (160, 293, 186, 317): "1",
            (212, 201, 291, 221): "Fishing Bait",
            (214, 270, 287, 286): "Event Limit: 0/10",
            (252, 293, 278, 317): "1500",
        }
        with (
            patch.object(fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")),
            patch.object(
                fishing, "broken_bait", side_effect=lambda f, x, y: (x, y) == (153, 305)
            ),
        ):
            shop = fishing.detect(frame, "initial")
            self.assertIsNotNone(shop)
            self.assertEqual(Exchange(expected_bait=0).plan(shop), ("select_bait", (158, 305)))
            labels[160, 293, 186, 317] = "1500"
            self.assertTrue(verification.fishing_rejection(frame, shop, "initial"))
            labels[122, 270, 195, 286] = "Event Limit: 0/10"
            self.assertIsNone(fishing.detect(frame, "initial"))

    def test_unreadable_exchange_blocks_the_lake_behind_it(self):
        import numpy as np

        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        labels = {
            (2, 45, 113, 70): "Fishing Event",
            (145, 50, 175, 69): "2",
            (113, 601, 139, 624): "x1",
            (148, 572, 170, 595): "1",
        }
        series = Series(None, mode="fishing")
        with (
            patch.object(
                fishing, "read", side_effect=lambda image, rect, *args: labels.get(rect, "")
            ),
            patch.object(fishing, "button_color", return_value="yellow"),
        ):
            lake = fishing.detect(frame, "initial")
            action, point = plan(lake, series, set(), None)
            self.assertEqual(action, "aim")
            self.assertFalse(verification.stale(frame, lake, point, series, None))
            labels[85, 181, 232, 209] = "Exchange Shop"
            self.assertIsNone(fishing.detect(frame, "initial"))
            self.assertTrue(verification.stale(frame, lake, point, series, None))

    def test_restore_each_stage_of_an_exchange(self):
        shop = dict(screen="exchange_shop", stock=3, used=18, offer=True)
        dialog = dict(screen="exchange_bait", stock=3, quantity=1)
        exchange = Exchange(expected_bait=0)
        for view, expected in (
            (shop, "select_bait"),
            (dialog, "select_max"),
            (dict(dialog, quantity=2), "exchange_max"),
            (dict(screen="bait_reward", quantity=2), "claim_bait"),
            (dict(shop, stock=1, used=20), "leave_exchange"),
        ):
            exchange = Exchange.from_record(exchange.record())
            self.assertEqual(exchange.plan(view)[0], expected)
            exchange.apply(view, expected)
        self.assertEqual(exchange.expected_bait, 2)

    def test_auto_exchange_only_accepts_verified_one_for_one(self):

        exchange = Exchange()
        hub = dict(screen="fishing_event", bait=0)
        exchange.apply(hub, "visit_exchange")
        card = dict(screen="exchange_shop", stock=2, used=18, offer=True)
        self.assertEqual(exchange.plan(dict(card, offer=False)), (None, None))
        self.assertEqual(exchange.plan(card)[0], "select_bait")
        exchange.apply(card, "select_bait")
        dialog = dict(screen="exchange_bait", stock=2, quantity=1)
        self.assertEqual(exchange.plan(dict(dialog, stock=1)), (None, None))
        self.assertEqual(exchange.plan(dialog), ("select_max", (241, 359)))
        exchange.apply(dialog, "select_max")
        self.assertEqual(exchange.plan(dialog), (None, None))
        maximum = dict(dialog, quantity=2)
        self.assertEqual(exchange.plan(maximum)[0], "exchange_max")
        exchange.apply(maximum, "exchange_max")
        self.assertEqual(exchange.plan(maximum), (None, None))
        self.assertEqual(exchange.plan(card), (None, None))
        self.assertEqual(exchange.plan(dict(card, stock=0, used=20))[0], "leave_exchange")
        self.assertEqual(exchange.expected_bait, 2)

    def test_exchange_price_or_currency_change_cancels(self):
        series = Series(1, mode="fishing")
        dialog = dict(screen="exchange_bait", stock=1)
        with (
            patch.object(fishing, "broken_bait", return_value=False),
            patch.object(fishing, "read", side_effect=["Exchange", "Bait", "x1", "1"]),
        ):
            self.assertIsNone(fishing.exchange_dialog(None))
        with (
            patch.object(fishing, "broken_bait", return_value=True),
            patch.object(fishing, "read", side_effect=["Exchange", "Bait", "Max", "1500/2300"]),
        ):
            self.assertIsNone(fishing.exchange_dialog(None))
        with patch.object(fishing, "detect", return_value=dict(dialog, stock=2)):
            self.assertTrue(verification.stale(None, dialog, (159, 419), series, None))

    def test_release_rare_only_with_remaining_exchanges(self):

        for remaining, level, cost, release in [
            (1, 18, 1, True),
            (0, 18, 1, False),
            (None, 18, 1, False),
            (2, 34, 1, False),
            (14, 50, 1, False),
            (2, 50, 1, False),
            (2, 18, 2, False),
        ]:
            from rogue_bot.application.fishing import recognize_fishing

            activity = Series(1, mode="fishing", phase="playing")
            activity.context.line = Line(sample=level)
            activity.context.exchange = Exchange(remaining=remaining)
            activity.context.bait_cost = cost
            view = dict(screen="tension", tension=level, color="green", distance=80)
            with patch.object(fishing, "detect", return_value=view):
                result = recognize_fishing(
                    activity, None, age=0, previous_action=None, recorder=Mock()
                )
            self.assertEqual(result.get("reason") == "release_rare", release)
            self.assertEqual(
                plan(result, activity, set(), None)[0], None if release else "reel"
            )

    def test_ten_baits_include_escapes_and_stop_after_exchange(self):
        series = Series(10, mode="fishing", release_rare=True)

        def step(action, screen, **values):
            view = dict(screen=screen, **values)
            if screen in EXCHANGE_SCREENS:
                view["exchange"] = series.context.exchange.record()
            self.assertEqual(plan(view, series, set(), None)[0], action)
            if action:
                series.apply(action, view=view)

        step("visit_exchange", "fishing_event", bait=38)
        step("leave_exchange", "exchange_shop", used=1, stock=0, offer=True)
        step("open_lake", "fishing_event", bait=38)
        for n in range(10):
            step("aim", "lake", bait=38 - n, cost=1)
            step("cast", "aim")
            result = "escaped" if n in (1, 9) else "caught"
            step(result, result)
        step("leave_lake", "lake", bait=28, cost=1, forward=True, total_kg=90, map_name="A")
        step("visit_exchange", "fishing_event", bait=28)
        step(None, "exchange_shop", used=1, stock=2, offer=False)
        step("select_bait", "exchange_shop", used=1, stock=2, offer=True)
        step("select_max", "exchange_bait", stock=2, quantity=1)
        step(None, "exchange_bait", stock=2, quantity=1)
        step("exchange_max", "exchange_bait", stock=2, quantity=2)
        step("claim_bait", "bait_reward", quantity=2)
        step("leave_exchange", "exchange_shop", used=3, stock=0, offer=True)
        step(None, "fishing_event", bait=28)
        step("done", "fishing_event", bait=30)
        self.assertEqual(series.completed, 10)

    def test_last_escape_returns_to_shop_then_uses_replacement(self):

        series = Series(None, mode="fishing", phase="returning", completed=1)
        exchange = Exchange(remaining=1)
        exchange.apply({}, "escaped")
        lake = dict(screen="lake", bait=0)
        hub = dict(screen="fishing_event", bait=0)
        shop = dict(screen="exchange_shop", used=19, stock=1, offer=True)
        self.assertEqual(exchange.plan(dict(shop, stock=0)), (None, None))
        for view, action in [
            (lake, "leave_lake"),
            (hub, "visit_exchange"),
            (shop, "select_bait"),
            (dict(screen="exchange_bait", stock=1, quantity=1), "select_max"),
            (dict(screen="exchange_bait", stock=1, quantity=1), "exchange_max"),
            (dict(screen="bait_reward"), "claim_bait"),
            (dict(shop, used=20, stock=0), "leave_exchange"),
            (dict(hub, bait=1), "open_lake"),
            (dict(lake, bait=1, cost=1), "aim"),
        ]:
            result = plan(dict(view, exchange=exchange.record()), series, set(), None)
            self.assertEqual(result[0], action)
            exchange.apply(view, action)
        self.assertEqual(exchange.remaining, 0)

    def test_spend_all_bait_before_each_exchange_batch(self):
        series = Series(None, mode="fishing")
        exchange = Exchange()

        def step(action, screen, **values):
            view = dict(screen=screen, exchange=exchange.record(), **values)
            self.assertEqual(plan(view, series, set(), None)[0], action)
            exchange.apply(view, action)
            series.apply(action)

        step("visit_exchange", "fishing_event", bait=2)
        step("leave_exchange", "exchange_shop", used=17, stock=1, offer=True)
        self.assertEqual(exchange.remaining, 2)
        step("open_lake", "fishing_event", bait=2)
        for used, stock in [(17, 2), (19, 1)]:
            step("aim", "lake", bait=2, cost=1)
            step("cast", "aim")
            step("escaped", "escaped")
            self.assertEqual(exchange.remaining, 20 - used - stock)
            step("aim", "lake", bait=1, cost=1)
            step("cast", "aim")
            step("caught", "caught")
            step("leave_lake", "lake", bait=0)
            step("visit_exchange", "fishing_event", bait=0)
            step("select_bait", "exchange_shop", used=used, stock=stock, offer=True)
            step("select_max", "exchange_bait", stock=stock, quantity=1)
            step("exchange_max", "exchange_bait", stock=stock, quantity=stock)
            step("claim_bait", "bait_reward", quantity=stock)
            step("leave_exchange", "exchange_shop", used=used + stock, stock=0, offer=True)
            step("open_lake", "fishing_event", bait=stock)
        step("aim", "lake", bait=1, cost=1)
        step("cast", "aim")
        step("caught", "caught")
        step("leave_lake", "lake", bait=0)

    def test_limit_with_surplus_tackle_stops_after_last_bait(self):
        exchange = Exchange(expected_bait=1)
        shop = dict(screen="exchange_shop", used=19, stock=3, offer=True)
        exchange.apply(shop, "leave_exchange")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 1))
        exchange.apply({}, "aim")
        exchange.apply({}, "escaped")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 1))
        exchange.apply(dict(bait=0), "visit_exchange")
        exchange.apply(shop, "select_bait")
        exchange.apply({}, "exchange_one")
        limit = dict(shop, used=20, stock=2)
        self.assertEqual(exchange.plan(limit)[0], "leave_exchange")
        exchange.apply(limit, "leave_exchange")
        self.assertEqual((exchange.remaining, exchange.pending), (0, 0))
        series = Series(1, mode="fishing", phase="returning")
        empty = dict(screen="lake", bait=0)
        self.assertEqual(
            plan(dict(empty, exchange=exchange.record()), series, set(), None)[0], None
        )
        exchange.apply({}, "aim")
        self.assertEqual(
            plan(dict(empty, exchange=exchange.record()), series, set(), None)[0], "leave_lake"
        )

    def test_exchange_icon_follows_two_digit_stock_and_price(self):
        import numpy as np

        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        for x, quantity in ((138, 1), (133, 11)):
            expected = dict(screen="exchange_bait", stock=11, quantity=quantity)
            labels = {
                (104, 198, 212, 223): "Exchange",
                (128, 311, 191, 334): "Bait",
                (221, 347, 261, 369): "Max",
                (157, 405, 197, 433): f"11/{quantity}",
                (142, 294, 175, 312): f"x{quantity}",
            }
            with (
                self.subTest(quantity=quantity),
                patch.object(
                    fishing, "read", side_effect=lambda f, r, *args: labels.get(r, "")
                ),
                patch.object(
                    fishing, "broken_bait", side_effect=lambda f, cx, cy: (cx, cy) == (x, 419)
                ),
            ):
                self.assertEqual(fishing.detect(frame, "returning"), expected)
                self.assertIsNone(verification.fishing_rejection(frame, expected, "returning"))
                labels[142, 294, 175, 312] = "x2"
                self.assertTrue(verification.fishing_rejection(frame, expected, "returning"))

    def test_exchange_displays_stock_before_unit_price(self):
        for price, stock in [("5/1", 5), ("1/1", 1), ("1/5", None), ("0/1", None)]:
            with (
                patch.object(fishing, "broken_bait", return_value=True),
                patch.object(
                    fishing, "read", side_effect=["Exchange", "Bait", "Max", price, "x1"]
                ),
            ):
                self.assertEqual(
                    fishing.exchange_dialog(None),
                    dict(screen="exchange_bait", stock=stock, quantity=1) if stock else None,
                )

    def test_max_must_match_counter_and_reward(self):
        exchange = Exchange.from_record(
            dict(remaining=0, used=18, stock=4, confirming=True, expected_bait=0)
        )
        dialog = dict(screen="exchange_bait", stock=4, quantity=1)
        exchange.apply(dialog, "select_max")
        for count in (1, 3, 4):
            self.assertEqual(exchange.plan(dict(dialog, quantity=count)), (None, None))
        maximum = dict(dialog, quantity=2)
        self.assertEqual(exchange.plan(maximum)[0], "exchange_max")
        exchange.apply(maximum, "exchange_max")
        self.assertEqual((exchange.used, exchange.stock, exchange.expected_bait), (20, 2, 2))
        self.assertEqual(exchange.plan(dict(screen="bait_reward", quantity=1)), (None, None))
        self.assertEqual(exchange.plan(dict(screen="bait_reward", quantity=2))[0], "claim_bait")

    def test_max_rejects_mismatched_multiplier_and_total_cost(self):
        for count in ("x4", "x1"):
            with (
                patch.object(fishing, "broken_bait", return_value=True),
                patch.object(
                    fishing, "read", side_effect=["Exchange", "Bait", "Max", "4/4", count]
                ),
            ):
                view = fishing.exchange_dialog(None)
                self.assertEqual(
                    view,
                    dict(screen="exchange_bait", stock=4, quantity=4)
                    if count == "x4"
                    else None,
                )
