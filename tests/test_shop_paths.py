import unittest
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.vision import (
    ocr,
    screens,
    shops,
)
from rogue_bot.adapters.vision.entry import (
    challenge_screen,
    map_name_from_title,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.series import AttemptContext, Series
from tests.support import decide, make_session, target


class ShopRecognitionTest(unittest.TestCase):
    def test_free_shop_moves_silver_onto_the_skill_button_probe(self):
        from rogue_bot.adapters.vision.verification import preview, stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        ocr.crop(frame, (253, 350, 259, 356))[:] = (242, 203, 152)
        frame[343 * 4, 250 * 4] = (0, 193, 249)
        labels = {
            (40, 640, 123, 670): "Exit",
            (150, 632, 238, 657): "Reroll",
            (264, 344, 296, 361): "FREE",
            (85, 307, 290, 328): "Ice Weapon",
            (24, 71, 69, 92): "276",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], ["Ice Weapon", "", ""])
            series = Series(1, phase="playing")
            point = target(view, "Ice Weapon")
            self.assertEqual(decide(view, {"Fragile Cold"}), "Ice Weapon")
            snapshot = preview(frame)
            self.assertFalse(stale(frame, view, point, series, snapshot))
            labels[264, 344, 296, 361] = "90"
            self.assertTrue(stale(frame, view, point, series, snapshot))
            labels[264, 344, 296, 361] = "FREE"
            frame[343 * 4, 250 * 4] = 90
            self.assertTrue(stale(frame, view, point, series, snapshot))
            del labels[150, 632, 238, 657]
            self.assertIsNone(screens.local(frame))

    def test_higher_shop_price_icon_can_cover_the_yellow_probe(self):
        frame = np.full((2772, 1272, 3), 75, np.uint8)
        ocr.crop(frame, (258, 422, 264, 426))[:] = (242, 203, 152)
        frame[332 * 4, 250 * 4] = (0, 193, 249)
        frame[336 * 4, 250 * 4] = (52, 26, 0)
        labels = {
            (40, 640, 123, 670): "Exit",
            (150, 632, 238, 657): "Reroll",
            (85, 291, 290, 312): "Poison Strike",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], ["Poison Strike", "", ""])
            frame[332 * 4, 250 * 4] = 90
            self.assertEqual(screens.local(frame)["skills"], ["", "", ""])

    def test_higher_shop_requires_silver_footer_and_unchanged_stock(self):
        from rogue_bot.adapters.vision.verification import stale

        frame = np.full((2772, 1272, 3), 75, np.uint8)
        ocr.crop(frame, (168, 264, 174, 270))[:] = (242, 203, 152)
        frame[336 * 4, 250 * 4] = (5, 200, 220)
        labels = {
            (40, 640, 123, 670): "Exit",
            (150, 632, 238, 657): "Reroll",
            (85, 291, 290, 312): "Fire Weapon",
            (24, 36, 69, 57): "243",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a, **k: labels.get(box, "")):
            view = screens.local(frame)
            self.assertIsNotNone(view)
            self.assertEqual(view["skills"], ["Fire Weapon", "", ""])
            self.assertEqual(view["balance_label"], "243")
            point = target(view, "Fire Weapon")
            self.assertEqual(point, (270, 339))
            self.assertFalse(stale(frame, view, point, Series(1), None))
            labels[85, 291, 290, 312] = "Ice Weapon"
            self.assertTrue(stale(frame, view, point, Series(1), None))
            del labels[40, 640, 123, 670]
            self.assertIsNone(screens.local(frame))

    def test_silver_shop_skips_board_ocr_and_retries_unreadable_stock(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        ocr.crop(frame, (168, 280, 174, 286))[:] = (242, 203, 152)
        stock = {"screen": "shop", "skills": ["", "", ""]}
        with (
            patch("rogue_bot.adapters.vision.ocr.read", side_effect=["Exit", "Reroll"]),
            patch("rogue_bot.adapters.vision.shops.shop", side_effect=[None, stock]) as shop,
            patch("rogue_bot.adapters.vision.shops.shop_path") as path,
        ):
            self.assertEqual(screens.local(frame), stock)
            path.assert_not_called()
            self.assertEqual(shop.call_count, 2)

    def test_higher_token_balance_rechecked_at_path(self):
        frame = np.zeros((2772, 1272, 3), np.uint8)
        ocr.crop(frame, (4, 42, 26, 49))[:] = (242, 203, 152)
        labels = {
            (57, 606, 142, 631): "Path A",
            (176, 606, 262, 631): "Path B",
            (24, 36, 69, 57): "86",
        }
        with patch.object(ocr, "read", side_effect=lambda _, box, *a: labels.get(box, "")):
            view = shops.read_path(frame, ["shop", "camp"], False)
            self.assertEqual(view, {"screen": "path", "shop_side": "left", "tokens": 86})
            self.assertEqual(plan(view, Series(1, phase="playing"), set(), None)[0], "right")
            labels[24, 36, 69, 57] = "8?"
            self.assertIsNone(shops.read_path(frame, ["shop", "camp"], False))

    def test_path_retries_merged_digits_before_choosing_camp(self):
        for balance, side in [("88", "right"), ("190", "left"), ("8?", None)]:
            with (
                self.subTest(balance=balance),
                patch(
                    "rogue_bot.adapters.vision.ocr.read",
                    side_effect=["PathA", "Path B", "", balance],
                ) as read,
            ):
                frame = np.zeros((2772, 1272, 3), np.uint8)
                view = shops.read_path(frame, ["shop", "camp"], False)
                read.assert_called_with(frame, (24, 71, 69, 92), 225)
                if side is None:
                    self.assertIsNone(view)
                else:
                    self.assertEqual(view["tokens"], int(balance))
                    self.assertEqual(
                        plan(view, Series(1, phase="playing"), set(), None)[0], side
                    )

    def test_house_is_not_a_second_shop(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        ocr.crop(frame, (74, 523, 126, 573))[:] = (20, 120, 200)
        ocr.crop(frame, (200, 512, 238, 555))[:] = (54, 90, 189)
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["PathA", "Path B"]):
            view = shops.shop_path(frame)
        self.assertEqual(view["alternative"], "house")
        self.assertEqual(plan(view, Series(1, phase="playing"), set(), frame)[0], "left")

    def test_atlantis_shop_opposite_removed_camp(self):
        for shop, empty, side in [(100, 219, "left"), (219, 100, "right")]:
            frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
            ocr.crop(frame, (shop - 26, 523, shop + 26, 573))[:] = (20, 120, 200)
            self.assertIsNone(shops.shop_path(frame))
            ocr.crop(frame, (empty - 26, 535, empty + 26, 585))[:] = (194, 203, 139)
            with patch("rogue_bot.adapters.vision.ocr.read", side_effect=["Path A", "Path B"]):
                view = shops.shop_path(frame)
            self.assertEqual(view["alternative"], "empty")
            self.assertEqual(plan(view, Series(1, phase="playing"), set(), frame)[0], side)
            with patch("rogue_bot.adapters.vision.ocr.read", return_value=""):
                self.assertIsNone(shops.shop_path(frame))

    def test_black_market_requires_both_awning_and_flask(self):
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        patch_area = ocr.crop(frame, (193, 523, 245, 573))
        patch_area[:80] = (85, 85, 81)
        self.assertIsNone(shops.path_icon(frame, 219))
        patch_area[110:145, 80:115] = (180, 160, 45)
        self.assertEqual(shops.path_icon(frame, 219), "shop")


class PathDecisionTest(unittest.TestCase):
    def test_budget_and_icon_side(self):
        for shop, camp in [("left", "right"), ("right", "left")]:
            for tokens, expected in [(2, camp), (189, camp), (190, shop), (700, shop)]:
                self.assertEqual(
                    decide({"screen": "path", "shop_side": shop, "tokens": tokens}, set()),
                    expected,
                )

    def test_unreadable_balance_is_not_treated_as_zero(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.shops import shop_path

        with (
            patch("rogue_bot.adapters.vision.shops.path_icon", side_effect=["shop", "camp"]),
            patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=["Path A", "Path B", "?", "?"] * 2,
            ),
        ):
            self.assertIsNone(shop_path(np.zeros((2772, 1272, 3), np.uint8)))

    def test_path_retries_unclear_labels_on_resampled_image(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.shops import shop_path

        with (
            patch("rogue_bot.adapters.vision.shops.path_icon", side_effect=["shop", "camp"]),
            patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=["Path ?", "Path A", "Path B", "95"],
            ),
        ):
            frame = np.zeros((2772, 1272, 3), np.uint8)
            self.assertEqual(decide(shop_path(frame), set()), "right")


class ShopMapTest(unittest.TestCase):
    def test_takes_shop_on_either_side_without_reading_balance(self):
        from rogue_bot.adapters.vision.shops import shop_path

        series = Series(
            1,
            mode="elite",
            level=82,
            phase="playing",
            attempt=AttemptContext("Ancient Waterway"),
        )
        for other in (None, "camp"):
            for icons, expected in [
                (["shop", other], ("left", (103, 553))),
                ([other, "shop"], ("right", (215, 553))),
            ]:
                with (
                    patch("rogue_bot.adapters.vision.shops.path_icon", side_effect=icons),
                    patch(
                        "rogue_bot.adapters.vision.ocr.read",
                        side_effect=["Path A", "Path B"],
                    ),
                ):
                    view = shop_path(None, prefer_shop=series.prefer_shop)
                self.assertEqual(plan(view, series, set(), None), expected)

    def test_shop_priority_follows_name_not_chapter_or_mode(self):
        view = {"screen": "path", "shop_side": "right", "side": "left", "tokens": 0}
        for mode, level, name, expected in [
            ("elite", 18, "Elysium", "right"),
            ("elite", 99, "Ancient Waterway", "right"),
            ("elite", 81, "Atlantis", "left"),
            ("elite", 82, None, "left"),
            ("adventure", 3, "Elisium", "right"),
            ("adventure", 4, "ANSIENT   WATERWAY", "right"),
            ("adventure", 81, "New Elysium", "left"),
        ]:
            with self.subTest(mode=mode, level=level, name=name):
                series = Series(
                    1, mode=mode, level=level, phase="playing", attempt=AttemptContext(name)
                )
                self.assertEqual(plan(view, series, set(), None)[0], expected)
                self.assertEqual(
                    plan({"screen": "path", "side": "left"}, series, set(), None)[0],
                    "left",
                )

    def test_selected_map_survives_energy_selection_and_resets_after_finish(self):
        with (
            patch("rogue_bot.adapters.vision.entry.header_rows", return_value=[133, 302]),
            patch(
                "rogue_bot.adapters.vision.entry.read",
                side_effect=[
                    "81. Elysium (Elite) XXI",
                    "82. Ancient Waterway (Elite) XXI",
                    "READY",
                    "5793/44",
                ],
            ),
            patch("rogue_bot.adapters.vision.entry.button_color", return_value="yellow"),
        ):
            view = challenge_screen(None, 82)
        self.assertEqual(view["map_name"], "Ancient Waterway")
        run = make_session(self)
        run.series = Series(2, mode="elite")
        run.apply(view, "ready")
        run.apply({"screen": "elite", "cost": 5}, "increase")
        run.apply({"screen": "elite", "cost": 10}, "increase")
        run.apply({"screen": "elite", "cost": 15}, "home")
        self.assertTrue(run.series.prefer_shop)
        run.apply({"screen": "victory"}, "victory")
        self.assertIsNone(run.series.attempt.map_name)
        run.apply({"screen": "challenge", "map_name": "Atlantis"}, "ready")
        run.apply({"screen": "elite", "cost": 15}, "home")
        self.assertFalse(run.series.prefer_shop)

    def test_map_titles_are_cleaned_before_matching(self):
        for label, name in [
            ("81. Elysium (Elite) XXI", "Elysium"),
            ("82. Ancient Waterway (Elite) XXI", "Ancient Waterway"),
            ("2-81. Elysium XXV", "Elysium"),
            ("2-34. Ancient Waterway VII", "Ancient Waterway"),
            ("2-100. Atlantis XXV", "Atlantis"),
        ]:
            self.assertEqual(map_name_from_title(label), name)

    def test_adventure_takes_title_of_each_new_chapter(self):
        series = Series(2)
        series.apply("home", "Elysium")
        self.assertTrue(series.prefer_shop)
        series.apply("victory")
        series.apply("home", "Atlantis")
        self.assertFalse(series.prefer_shop)

    def test_elisium_prefers_either_shop_card_even_without_silver(self):
        series = Series(
            1, mode="elite", level=81, phase="playing", attempt=AttemptContext("Elysium")
        )
        for shop, other in [("left", "right"), ("right", "left")]:
            for tokens in (None, 0, 189, 190, 700):
                view = {
                    "screen": "path",
                    "shop_side": shop,
                    "side": other,
                    "tokens": tokens,
                }
                self.assertEqual(plan(view, series, set(), None)[0], shop)

    def test_shop_on_board_without_path_cards_is_not_a_fork(self):
        from rogue_bot.adapters.vision.shops import shop_path

        with (
            patch("rogue_bot.adapters.vision.shops.path_icon", side_effect=["shop", None]),
            patch("rogue_bot.adapters.vision.ocr.read", return_value=""),
            patch("rogue_bot.adapters.vision.pixels.resample"),
        ):
            self.assertIsNone(shop_path(None, prefer_shop=True))

    def test_path_must_still_show_the_same_shop_before_tapping(self):
        run = make_session(self)
        run.series = Series(
            1,
            mode="elite",
            level=82,
            phase="playing",
            attempt=AttemptContext("Ancient Waterway"),
        )
        run.phone = Mock()
        view = {"screen": "path", "shop_side": "right"}
        with patch(
            "rogue_bot.adapters.vision.shops.shop_path",
            side_effect=[view, dict(view, shop_side="left"), None],
        ):
            self.assertFalse(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))
