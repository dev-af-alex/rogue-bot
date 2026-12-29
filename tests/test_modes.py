import unittest
from unittest.mock import Mock, patch

from rogue_bot.adapters.vision.entry import (
    challenge_move,
    challenge_screen,
    elite_dialog,
    energy_balance,
    map_name_from_title,
)
from rogue_bot.application.session import plan
from rogue_bot.domain.modes import MODES
from rogue_bot.domain.series import AttemptContext, Series
from tests.support import make_session


class AdventureEntryTest(unittest.TestCase):
    def test_adventure_single_number_title_and_price_recheck(self):
        import numpy as np

        from rogue_bot.adapters.vision import entry, verification
        from rogue_bot.domain.navigation import Navigator

        image = np.zeros((2772, 1272, 3), np.uint8)
        entry.crop(image, (226, 586, 229, 590))[:, :, 0] = 119
        labels = {
            (208, 510, 265, 530): "Challenge",
            (90, 551, 191, 583): "START",
            (74, 179, 247, 205): "100. The Highlands XV",
            (143, 578, 165, 594): "X5",
        }

        def read(_, box, *args):
            return labels.get(box, "")

        with (
            patch.object(entry, "read", read),
            patch("rogue_bot.adapters.vision.screens.read", read),
        ):
            series = Series(2)
            view = entry.entry_screen(image, 82)
            self.assertIsNotNone(view)
            self.assertEqual(view["map_name"], "The Highlands")
            self.assertEqual(Navigator(series).next_step(view), ("home", (141, 573)))
            with patch.object(entry, "energy_balance") as counter:
                self.assertFalse(verification.stale(image, view, None, series, None))
                counter.assert_not_called()
            labels[143, 578, 165, 594] = "X15"
            self.assertTrue(verification.stale(image, view, None, series, None))
            labels[143, 578, 165, 594] = "X5"
            labels[74, 179, 247, 205] = "100. Mystery"
            self.assertIsNone(entry.entry_screen(image, 82))
            labels[74, 179, 247, 205] = "Longest survived: 30 rolls"
            labels[74, 143, 247, 170] = "2-100. Atlantis XXV"
            labels[138, 14, 187, 34] = "55/44"
            view = entry.entry_screen(image, 82)
            self.assertIsNotNone(view)
            self.assertTrue(view["shifted"])
            self.assertEqual(view["energy"], 55)
            self.assertEqual(view["map_name"], "Atlantis")
            self.assertEqual(Navigator(series).next_step(view), ("home", (141, 573)))
            with patch.object(entry, "energy_balance") as counter:
                self.assertFalse(verification.stale(image, view, None, series, None))
                counter.assert_not_called()
            labels[143, 578, 165, 594] = "X15"
            self.assertTrue(verification.stale(image, view, None, series, None))
            labels[143, 578, 165, 594] = "X5"
            labels[74, 143, 247, 170] = "Time Left: 11h 40m"
            self.assertIsNone(entry.entry_screen(image, 82))


class WorldTargetTest(unittest.TestCase):
    def test_default_route_rejects_unsupported_world(self):
        for title in (
            "3-82. Portal XX",
            "99-82. Future XX",
            "3-82 Portal XX",
            "3-82: Portal XX",
            "3-?? Portal XX",
            "3 - ?",
        ):
            view = dict(screen="home", mode="adventure", chapter=title)
            self.assertEqual(plan(view, Series(1), set(), None), (None, None))
        for view in [
            dict(screen="challenge", level=82, ready_y=421, world_id="3", energy=20),
            dict(screen="elite", cost=15, world_id="3"),
        ]:
            series = Series(1, mode="elite", selected=True)
            self.assertNotIn(plan(view, series, set(), None)[0], {"home", "ready"})

    def test_balance_is_optional_even_during_verification(self):
        from rogue_bot.adapters.vision import verification

        for mode, view, expected in [
            ("adventure", dict(screen="home", mode="adventure", chapter="2-1. A"), "home"),
            ("elite", dict(screen="challenge", level=82, ready_y=421), "ready"),
        ]:
            series = Series(1, mode=mode)
            for balance in [None, 0, 4, "?", 200]:
                reading = dict(view, energy=balance)
                self.assertEqual(plan(reading, series, set(), None)[0], expected)
                with patch.object(verification, "entry_screen", return_value=view):
                    self.assertFalse(verification.stale(None, reading, None, series, None))
                with patch.object(
                    verification, "entry_screen", return_value=dict(view, cost=99)
                ):
                    self.assertTrue(verification.stale(None, reading, None, series, None))

    def test_ocr_failure_is_local_to_the_balance(self):
        with patch("rogue_bot.adapters.vision.entry.read", side_effect=RuntimeError("OCR")):
            self.assertIsNone(energy_balance(None))

    def test_chapter_number_belongs_to_the_attempt_in_both_modes(self):
        from rogue_bot.application.context import apply_action

        campaign = Series(1)
        apply_action(campaign, dict(screen="home", chapter="2-100. Atlantis XXV"), "home")
        self.assertEqual(campaign.attempt.chapter, 100)
        self.assertEqual(campaign.attempt.world_id, "2")
        elite = Series(1, mode="elite")
        apply_action(elite, dict(screen="challenge", level=82), "ready")
        apply_action(elite, dict(screen="elite", cost=5), "increase")
        apply_action(elite, dict(screen="elite", cost=15), "home")
        self.assertEqual(elite.attempt.chapter, 82)
        apply_action(elite, dict(screen="victory"), "victory")
        self.assertIsNone(elite.attempt.chapter)

    def test_same_chapter_in_another_world_cannot_start(self):
        from rogue_bot.domain.worlds import CampaignTarget

        series = Series(1, world_id="2")
        view = dict(
            screen="home", mode="adventure", chapter="2-82. Atlantis VII", cost=5, energy=30
        )
        self.assertEqual(series.target, CampaignTarget("2", "adventure", None))
        self.assertEqual(plan(view, series, set(), None)[0], "home")
        for change in (
            dict(chapter="1-82. Atlantis VII"),
            dict(chapter="82. Atlantis VII"),
            dict(cost=15),
            dict(mode="unknown"),
        ):
            self.assertEqual(plan(view | change, series, set(), None), (None, None))

    def test_catalog_accepts_new_world_without_changing_shared_rules(self):
        from rogue_bot.domain.worlds import CampaignTarget, WorldCatalog, WorldDefinition

        catalog = WorldCatalog((WorldDefinition("new", chapters=130),))
        self.assertTrue(catalog.supports(CampaignTarget("new", "elite", 120)))
        self.assertFalse(catalog.supports(CampaignTarget("new", "elite", 131)))
        self.assertFalse(catalog.supports(CampaignTarget("unknown", "elite", 82)))

    def test_elite_selection_rejects_another_explicit_world(self):
        series = Series(1, mode="elite", level=82, world_id="2")
        listing = dict(screen="challenge", level=82, ready_y=421, energy=15)
        self.assertEqual(plan(listing | dict(world_id="1"), series, set(), None), (None, None))
        self.assertEqual(plan(listing | dict(world_id="2"), series, set(), None)[0], "ready")


class EliteFlowTest(unittest.TestCase):
    def setUp(self):
        self.series = Series(2, mode="elite", level=82)

    def act(self, view):
        action, point = plan(view, self.series, set(), None)
        if action:
            self.series.apply(action)
        return action, point

    def test_selects_elite_then_repeats_through_challenge(self):
        lobby = {"screen": "home", "mode": "elite"}
        listing = {"screen": "challenge", "level": 82, "ready_y": 421, "energy": 15}
        self.assertEqual(self.act({"screen": "home", "mode": "adventure"})[0], "toggle")
        for _ in range(2):
            self.assertEqual(self.act(lobby)[0], "challenge")
            self.assertEqual(self.act(listing), ("ready", (159, 421)))
            for energy in (5, 10):
                self.assertEqual(self.act({"screen": "elite", "cost": energy})[0], "increase")
            self.assertEqual(self.act({"screen": "elite", "cost": 15}), ("home", (159, 424)))
            self.assertEqual(self.series.phase, "playing")
            self.series.apply("victory")
        self.assertEqual(self.act(listing)[0], "back")
        self.assertEqual(self.act(lobby)[0], "done")

    def test_energy_retry_requires_matching_balance_and_numeric_capacity(self):
        for retry, expected in (("5577/44", 5577), ("5577/bb", None), ("577/44", None)):
            with patch("rogue_bot.adapters.vision.entry.read", side_effect=["5577/b4", retry]):
                self.assertEqual(energy_balance(None), expected)
        with patch("rogue_bot.adapters.vision.entry.read", side_effect=["14/44"]):
            self.assertEqual(energy_balance(None), 14)

    def test_dialog_must_follow_verified_row(self):
        self.assertEqual(self.act({"screen": "elite", "cost": 15})[0], "cancel")
        self.assertIsNone(
            self.act({"screen": "challenge", "level": 83, "energy": 100, "ready_y": 421})[0]
        )
        self.assertIsNone(self.act({"screen": "home"})[0])
        self.assertFalse(self.series.selected)

    def test_adventure_can_switch_back(self):
        action, point = plan({"screen": "home", "mode": "elite"}, Series(1), set(), None)
        self.assertEqual(action, "toggle")
        self.assertNotEqual(point, (141, 573))
        self.assertEqual(MODES["elite"].energy, 15)

    def test_no_start_for_inconsistent_multiplier(self):
        for price, label, plus, expected in [
            ("X5", "1x Reward", "yellow", 5),
            ("X10", "2x Reward", "yellow", 10),
            ("X15", "3x Reward", "grey", 15),
            ("X15", "2x Reward", "grey", None),
            ("X15", "3x Reward", "yellow", None),
            ("X5", "1x Reward", "grey", None),
            ("X15", "3x Reward", "unknown", None),
        ]:
            with (
                patch(
                    "rogue_bot.adapters.vision.entry.read", side_effect=["START", price, label]
                ),
                patch(
                    "rogue_bot.adapters.vision.entry.button_color", side_effect=["yellow", plus]
                ),
            ):
                self.assertEqual(elite_dialog(None).get("cost"), expected)

    def test_scroll_towards_target(self):
        self.assertEqual(challenge_move([81, 82], 79), "earlier")
        self.assertEqual(challenge_move([79, 80], 82), "later")
        self.assertIsNone(challenge_move([81, 83], 82))
        self.assertIsNone(challenge_move([], 82))

    def test_changed_price_aborts_tap(self):
        run = make_session(self)
        run.series = self.series
        run.phone = Mock()
        with patch(
            "rogue_bot.adapters.vision.verification.entry_screen",
            return_value={"screen": "elite", "cost": 10},
        ):
            self.assertTrue(run.stale({"screen": "elite", "cost": 15}, (159, 424)))

    def test_remembered_maximum_and_no_double_start(self):
        self.act({"screen": "challenge", "level": 82, "energy": 15, "ready_y": 421})
        maximum = {"screen": "elite", "cost": 15}
        self.assertEqual(self.act(maximum), ("home", (159, 424)))
        self.assertEqual(self.act(maximum), (None, None))

    def test_unverified_home_never_starts(self):
        self.assertEqual(plan({"screen": "home"}, Series(1), set(), None), (None, None))


class ChallengeTransitionTest(unittest.TestCase):
    def setUp(self):
        import numpy as np

        self.run_bot = run = make_session(self)
        run.series = Series(2, mode="elite", level=85, phase="returning", completed=1)
        run.clock = Mock()
        self.image = np.zeros((2772, 1272, 3), np.uint8)
        run.phone.frame.return_value = self.image
        self.listing = dict(screen="challenge", level=85, ready_y=421, energy=30)

    def observe(self, now, view=None, latest=None):
        run = self.run_bot
        run.clock.return_value = now
        view = view or self.listing
        with (
            patch("rogue_bot.application.recognition.entry_screen", return_value=view),
            patch(
                "rogue_bot.adapters.vision.verification.entry_screen",
                return_value=latest or view,
            ),
        ):
            run.step()

    def test_loading_over_partial_list_blocks_scroll_and_ready(self):
        from rogue_bot.adapters.vision import entry, verification

        entry.crop(self.image, (111, 338, 206, 352))[:] = 255
        scroll = dict(screen="challenge", levels=[84], move="later")
        with (
            patch.object(
                entry,
                "read",
                lambda _, box, *a: "Star Challenge" if box == (89, 77, 229, 107) else "",
            ),
            patch("rogue_bot.adapters.vision.screens.read", return_value="Loading..."),
            patch.object(entry, "challenge_screen", return_value=scroll) as listing,
        ):
            self.assertEqual(
                entry.entry_screen(self.image, 85), {"screen": "wait", "reason": "loading"}
            )
            for view in (scroll, self.listing):
                listing.return_value = view
                self.assertTrue(
                    verification.stale(self.image, view, None, self.run_bot.series, None)
                )

    def test_waits_for_stable_list_and_retries_ready_only_once(self):
        run = self.run_bot
        self.observe(0, dict(screen="challenge", levels=[84], move="later"))
        self.observe(1)
        self.observe(2, dict(screen="wait", reason="loading"))
        self.observe(3)
        self.observe(5.9)
        run.phone.scroll_chapters.assert_not_called()
        run.phone.tap.assert_not_called()
        self.observe(6)
        self.observe(6.5)
        self.observe(9.4)
        run.phone.tap.assert_called_once_with(
            (159, 421), False, cancelled=run.executor.cancelled
        )
        self.observe(9.5)
        self.assertEqual(run.phone.tap.call_count, 2)
        self.observe(10)
        with self.assertRaisesRegex(RuntimeError, "No transition after ready"):
            self.observe(13)
        self.assertEqual(run.phone.tap.call_count, 2)
        self.assertEqual(run.series.completed, 1)
        self.assertEqual(run.db.execute("SELECT count(completed) FROM inputs").fetchone()[0], 2)

    def test_missing_elite_price_waits_without_tapping_then_stops(self):
        self.observe(0)
        self.observe(3)
        self.observe(4, {"screen": "elite"})
        with self.assertRaisesRegex(RuntimeError, "Elite cost"):
            self.observe(10, {"screen": "elite"})
        self.run_bot.phone.tap.assert_called_once()

    def test_ready_retry_cancels_on_dialog_or_changed_balance(self):
        self.observe(0)
        self.observe(3)
        self.observe(4)
        self.observe(7, latest=dict(self.listing, energy=15))
        self.observe(8)
        self.observe(11, latest=dict(screen="elite", cost=5))
        self.run_bot.phone.tap.assert_called_once()
        self.observe(11.5, dict(screen="elite"))
        self.run_bot.phone.tap.assert_called_once()
        self.observe(12, dict(screen="elite", cost=5))
        self.run_bot.phone.tap.assert_called_with(
            (224, 474), False, cancelled=self.run_bot.executor.cancelled
        )

    def test_ready_does_not_retry_after_balance_changes(self):
        self.observe(0)
        self.observe(3)
        changed = dict(self.listing, energy=15)
        self.observe(4, changed)
        with self.assertRaisesRegex(RuntimeError, "No transition after ready"):
            self.observe(7, changed)
        self.run_bot.phone.tap.assert_called_once()

    def test_ready_does_not_retry_if_button_changes_despite_matching_ocr(self):
        self.observe(0)
        self.observe(3)
        self.image[410 * 4 : 432 * 4, 140 * 4 : 178 * 4] = 255
        self.observe(4)
        with self.assertRaisesRegex(RuntimeError, "No transition after ready"):
            self.observe(7)
        self.run_bot.phone.tap.assert_called_once()


class LevelModifiersTest(unittest.TestCase):
    def setUp(self):
        import numpy as np

        self.frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        self.frame[232 * 4 : 262 * 4, 30 * 4 : 289 * 4] = (139, 49, 81)
        self.frame[517 * 4 : 565 * 4, 88 * 4 : 230 * 4] = (59, 223, 192)

    def test_dialog_takes_priority_over_dark_loading_screen(self):
        from rogue_bot.adapters.vision.screens import local

        with patch(
            "rogue_bot.adapters.vision.screens.read",
            side_effect=["Level Modifiers", "Continue"],
        ):
            view = local(self.frame)
        self.assertEqual(view, {"screen": "modifiers"})
        series = Series(1, mode="elite", phase="playing")
        self.assertEqual(plan(view, series, set(), self.frame), ("modifiers", (159, 542)))

    def test_requires_correct_title_and_button(self):
        from rogue_bot.adapters.vision.screens import level_modifiers

        for labels in (
            ["Level Up"],
            ["Level Modifiers", "×2"],
            ["Level Modifiers", ""],
        ):
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=labels):
                self.assertFalse(level_modifiers(self.frame))

    def test_rechecks_dialog_and_requires_running_elite(self):
        view = {"screen": "modifiers"}
        for series in (Series(1, mode="elite"), Series(1, phase="playing")):
            self.assertEqual(plan(view, series, set(), self.frame), (None, None))
        run = make_session(self)
        run.phone = Mock()
        run.phone.frame.return_value = self.frame
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["Level Modifiers", "Buy"]
        ):
            self.assertTrue(run.stale(view, (159, 542)))


class ShopMapTest(unittest.TestCase):
    def test_takes_shop_on_either_side_without_reading_balance(self):
        from rogue_bot.adapters.vision.screens import shop_path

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
                    patch("rogue_bot.adapters.vision.screens.path_icon", side_effect=icons),
                    patch(
                        "rogue_bot.adapters.vision.screens.read",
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
        from rogue_bot.adapters.vision.screens import shop_path

        with (
            patch("rogue_bot.adapters.vision.screens.path_icon", side_effect=["shop", None]),
            patch("rogue_bot.adapters.vision.screens.read", return_value=""),
            patch("rogue_bot.adapters.vision.screens.resample"),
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
            "rogue_bot.adapters.vision.verification.shop_path",
            side_effect=[view, dict(view, shop_side="left"), None],
        ):
            self.assertFalse(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))
            self.assertTrue(run.stale(view, (215, 553)))


class EventNoticeTest(unittest.TestCase):
    def test_delayed_promotion_interrupts_the_wait_before_the_next_start(self):
        run = make_session(self)
        run.series = Series(10, phase="returning", completed=2)
        run.record = Mock()
        run.verify_and_execute = Mock()
        run.clock = Mock()
        home = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV")
        notice = dict(screen="notice", footer_y=637)

        def observe(seconds, view):
            run.clock.return_value = seconds
            run.process_observation(None, view)

        observe(0, home)
        observe(2.1, home)
        run.verify_and_execute.assert_not_called()
        observe(3, notice)
        run.verify_and_execute.assert_called_once_with(notice, "close_notice", (159, 637))
        run.verify_and_execute.reset_mock()
        observe(4, home)
        observe(7.9, home)
        run.verify_and_execute.assert_not_called()
        observe(8, home)
        run.verify_and_execute.assert_called_once_with(home, "home", (141, 573))

    def test_notice_during_start_verification_restarts_home_wait(self):
        run = make_session(self)
        run.clock = Mock(return_value=0)
        run.record = Mock()
        home = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV")
        notice = dict(screen="notice", footer_y=637)
        with patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=notice):
            run.process_observation(None, home)
            run.clock.return_value = 2
            run.process_observation(None, home)
            run.record.assert_called_with({"stale": home})
        run.verify_and_execute = Mock()
        run.clock.return_value = 2.2
        run.process_observation(None, home)
        run.verify_and_execute.assert_not_called()
        run.phone.tap.assert_not_called()

    def test_rating_dialog_requires_title_and_cross_below_the_stars(self):
        import numpy as np

        from rogue_bot.adapters.vision import entry, verification

        image = np.zeros((2772, 1272, 3), dtype=np.uint8)
        y = 444
        image[4 * (y - 18) : 4 * (y + 18), 560:712] = (69, 38, 50)
        for dx in range(-9, 10):
            for sign in (-1, 1):
                image[4 * (y + sign * dx), 4 * (159 + dx)] = (195, 228, 255)
        labels = {(100, 288, 218, 320): "Please Rate Us!"}
        series = Series(2, phase="returning", completed=1)
        with patch.object(entry, "read", lambda _, box, *args: labels.get(box, "")):
            view = entry.entry_screen(image, 82)
            self.assertEqual(view, {"screen": "notice", "footer_y": y})
            self.assertEqual(plan(view, series, set(), None), ("close_notice", (159, y)))
            self.assertFalse(verification.stale(image, view, (159, y), series, None))
            labels.clear()
            self.assertTrue(verification.stale(image, view, (159, y), series, None))
            labels[100, 288, 218, 320] = "Please Rate Us!"
            image[4 * (y + 8), 4 * 167] = 0
            self.assertTrue(verification.stale(image, view, (159, y), series, None))

    def test_seasonal_cross_requires_both_diagonals_and_background(self):
        import numpy as np

        from rogue_bot.adapters.vision.entry import footer_cross

        for y in (627, 636):
            image = np.zeros((2772, 1272, 3), dtype=np.uint8)
            image[4 * (y - 18) : 4 * (y + 18), 560:712] = (69, 38, 50)
            for dx in range(-9, 10):
                for sign in (-1, 1):
                    image[4 * (y + sign * dx), 4 * (159 + dx)] = (195, 228, 255)
            self.assertEqual(footer_cross(image), y)
            image[4 * (y + 8), 4 * 167] = 0
            self.assertIsNone(footer_cross(image))

    def test_waits_until_dismiss_hint_is_visible(self):
        from rogue_bot.adapters.vision.entry import event_notice

        with patch(
            "rogue_bot.adapters.vision.entry.read",
            side_effect=["Go Now", "", "Album Ending Soon!"],
        ):
            self.assertEqual(event_notice(None)["screen"], "wait")
        with patch("rogue_bot.adapters.vision.entry.read", side_effect=["Go Now", "", "Other"]):
            self.assertIsNone(event_notice(None))
        with patch("rogue_bot.adapters.vision.entry.read", side_effect=["", "Tap to close"]):
            self.assertEqual(event_notice(None), {"screen": "notice"})

    def test_dismisses_at_footer_before_repeating_or_finishing(self):
        from rogue_bot.adapters.vision.entry import entry_screen

        with patch(
            "rogue_bot.adapters.vision.entry.read", return_value="Tap anywhere to close"
        ):
            view = entry_screen(None, 82)
        self.assertEqual(view, {"screen": "notice"})
        for completed in (0, 1, 2):
            series = Series(2, mode="elite", phase="returning", completed=completed)
            action, point = plan(view, series, set(), None)
            self.assertEqual((action, point), ("close_notice", (159, 665)))
            series.apply(action)
            home = {"screen": "home", "mode": "elite"}
            self.assertEqual(
                plan(home, series, set(), None)[0],
                "done" if completed == 2 else "challenge",
            )
        self.assertEqual(plan(view, Series(1, phase="playing"), set(), None), (None, None))

    def test_cancel_if_notice_already_closed(self):
        run = make_session(self)
        run.series = Series(1, phase="returning")
        run.phone = Mock()
        with patch(
            "rogue_bot.adapters.vision.verification.entry_screen",
            return_value={"screen": "home", "mode": "elite"},
        ):
            self.assertTrue(run.stale({"screen": "notice"}, (159, 665)))
