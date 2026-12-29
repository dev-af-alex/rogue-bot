import unittest

import numpy as np

from rogue_bot.adapters.vision.verification import changed, preview
from rogue_bot.application.skills import canonical, policy
from rogue_bot.domain.series import Series
from tests.support import Clock, decide, make_session, target

choose = policy().choose
score = policy().score
shop_action = policy().shop_action


class StrategyTest(unittest.TestCase):
    def test_catalog_rejects_normalization_collisions(self):
        from tools.import_skills import parse

        def row(name):
            return (
                '{ name: "' + name + '", category: "a", rarity: "b", code: "c", lv1: "d"\n }\n'
            )

        source = 'SKILLS_VERSION = "1"\n' + row("Fragile Cold")
        self.assertEqual(list(parse(source)["skills"]), ["Fragile Cold"])
        for name in ("Fragile Cold", "FRAGILE COLD", "Fragile-Cold"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                parse(source + row(name))

    def test_canonical_matches_fuzzy_reference(self):
        from difflib import get_close_matches

        from rogue_bot.domain.strategy import normalize

        names = policy().names
        variants = ["", "   ", "???", "n/a"]
        for name in names:
            mid = len(name) // 2
            variants.extend(
                (
                    name,
                    name.upper(),
                    name[:-1],
                    name + "x",
                    name[:mid] + "?" + name[mid:],
                    name[1:],
                )
            )
        for text in variants:
            old = get_close_matches(normalize(text), names, n=1, cutoff=0.83)
            self.assertEqual(canonical(text), names[old[0]] if old else None, text)

    def test_only_disfavored_skills_without_reroll(self):
        from rogue_bot.adapters.vision.verification import stale

        view = {
            "screen": "skills",
            "skills": ["Deadly Stars", "Skilled Fighter", "Exoplating"],
            "reroll": False,
        }
        action = decide(view, set())
        self.assertEqual(action, "Deadly Stars")
        point = target(view, action)
        self.assertEqual(point, (156, 305))
        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        snapshot = preview(frame)
        frame[1160:1280, 540:710] = 255
        series = Series(1, phase="playing", mode="adventure")
        self.assertTrue(stale(frame, view, point, series, snapshot))
        self.assertEqual(decide(dict(view, reroll=True), set()), "reroll")
        view["skills"][1] = "Unknown"
        self.assertIsNone(decide(view, set()))

    def test_only_settled_single_trash_can_be_forced(self):
        view = {"screen": "skills", "skills": ["Trash"]}
        self.assertIsNone(decide(view, set()))
        view["settled"] = True
        self.assertEqual(target(view, decide(view, set())), (156, 305))
        view["skills"] = ["Trash", "", ""]
        self.assertIsNone(decide(view, set()))

    def test_skip_trash_without_shifting_shop_buttons(self):
        view = {"screen": "shop", "skills": ["Trash", "Ultimate Mastery", "Fire Weapon"]}
        action = decide(view, set())
        self.assertEqual(action, "Ultimate Mastery")
        self.assertEqual(target(view, action), (270, 444))
        view["skills"][0] = "Unknown"
        self.assertIsNone(decide(view, set()))

    def test_priority(self):
        for first, second in [
            ("Corrosion", "Shadow Partner"),
            ("Shuriken Throw", "Ultimate Mastery"),
            ("Critical Energy", "Combo Mastery"),
            ("Critical Mastery", "Ice Weapon"),
            ("Ice Weapon", "Glass Cannon"),
        ]:
            self.assertEqual(choose([second, first], set()), first)

    def test_one_source(self):
        owned = {"Opportunist"}
        options = ["Critical Throw", "Wound Strike"]
        self.assertEqual(choose(options, owned), "Wound Strike")
        self.assertEqual(choose(options, owned | {"Deep Cuts"}), "Critical Throw")

    def test_shop(self):
        self.assertEqual(shop_action([], set(), "DEF", True), "refresh")
        self.assertEqual(shop_action([], set(), "DEF", False), "exit")
        self.assertEqual(
            shop_action(["Ice Weapon"], {"Fragile Cold"}, "HP", True), "Ice Weapon"
        )

    def test_catalog(self):
        self.assertEqual(canonical("Shuriken Throw Lv. 2+"), "Shuriken Throw")
        self.assertLess(score("Exoplating", set()), 0)


class ControlTest(unittest.TestCase):
    def test_training_regardless_of_hp(self):
        for hp in (1, 100):
            view = {"screen": "camp", "hp": hp}
            self.assertEqual(target(view, decide(view, set())), (215, 555))

    def test_no_action(self):
        for screen in ("unknown", "wait", "victory", "defeat", "revive", "ad"):
            self.assertIsNone(decide({"screen": screen}, set()))

    def test_shop_keeps_row_order(self):
        view = {
            "screen": "shop",
            "skills": ["", "Shuriken Throw", "Ultimate Mastery"],
            "stat": "DEF",
        }
        self.assertEqual(target(view, decide(view, set())), (270, 444))

    def test_stale(self):
        a = np.zeros((64, 64, 3), dtype=np.uint8)
        self.assertTrue(changed(a, 255 - a))
        self.assertFalse(changed(a, a))


class FrameGuardTest(unittest.TestCase):
    def test_change_at_button_blocks_tap_on_similar_screen(self):
        from rogue_bot.adapters.vision.verification import button_changed

        a = np.zeros((1386, 636, 3), dtype=np.uint8)
        b = a.copy()
        b[700:740, 510:575] = 255
        self.assertFalse(changed(a, b))
        self.assertTrue(button_changed(a, b, (270, 355)))
        self.assertFalse(button_changed(a, b, (270, 445)))

    def test_unknown_affordable_skill_does_not_spend(self):
        view = {"screen": "shop", "skills": ["not recognized", "", ""], "refresh": True}
        self.assertIsNone(decide(view, set()))

    def test_book_uses_synergy(self):
        view = {
            "screen": "event",
            "side": "right",
            "learn": "Corrosion",
            "learn_side": "left",
        }
        self.assertEqual(decide(view, {"Poison Strike"}), "left")

    def test_lash_out_applies_wound(self):
        self.assertEqual(choose(["Ultimate Poison", "Lash Out"], {"Opportunist"}), "Lash Out")


class InventoryTest(unittest.TestCase):
    def test_loss_restores_need_for_chill_source(self):
        from rogue_bot.application.skills import update_skills

        owned = {"Fragile Cold", "Counter Icicle"}
        update_skills(owned, {"lost": "Counter Icicle"}, "dismiss")
        self.assertEqual(choose(["Ice Weapon", "Shuriken Throw"], owned), "Ice Weapon")

    def test_partial_cards_wait_for_animation(self):
        self.assertIsNone(decide({"screen": "skills", "skills": ["Inferno", "", ""]}, set()))


class SeriesTest(unittest.TestCase):
    def test_previous_victory_does_not_count_and_final_home_stops(self):
        series = Series(2)
        series.apply("victory")
        self.assertEqual(series.next_home(), "home")
        series.apply("home")
        self.assertIsNone(series.next_home())
        series.apply("defeat")
        series.apply("defeat")
        self.assertEqual(series.completed, 1)
        self.assertEqual(series.next_home(), "home")
        series.apply("home")
        series.apply("victory")
        self.assertEqual(series.next_home(), "done")

    def test_close_only_explicit_popup_controls(self):
        from rogue_bot.domain.navigation import OverlayHandler

        popup_point = OverlayHandler.popup_point

        self.assertIsNone(popup_point({"button": "Buy", "x": 280, "y": 110}))
        self.assertIsNone(popup_point({"button": "X", "x": 150, "y": 590}))
        self.assertEqual(popup_point({"button": "X", "x": 283, "y": 120}), (283, 120))

    def test_silver_shop_layout(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import silver_shop_layout

        frame = np.zeros((2772, 1272, 3), dtype=np.uint8)
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["Exit", "Reroll"] * 2
        ):
            self.assertFalse(silver_shop_layout(frame))
            frame[4 * 280 : 4 * 287, 4 * 168 : 4 * 175] = [242, 203, 152]
            self.assertTrue(silver_shop_layout(frame))


class DiceBattleTest(unittest.TestCase):
    def test_roll_below_sixteen_and_stand_from_sixteen(self):
        for points in range(22):
            action = decide({"screen": "dice", "points": points}, set())
            self.assertEqual(action, "throw" if points < 16 else "stand")

    def test_claim_first_win(self):
        view = {"screen": "claim"}
        self.assertEqual(target(view, decide(view, set())), (91, 655))

    def test_recognize_points_and_claim(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import dice_battle

        for text, button, expected in [
            ("Me 15/21", "STAND", {"screen": "dice", "points": 15}),
            ("Me 16/21", "STAND", {"screen": "dice", "points": 16}),
            ("", "CLAIM", {"screen": "claim"}),
            ("", "STAND", None),
        ]:
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=[button, text]):
                self.assertEqual(dice_battle(None), expected)


class AnimationTest(unittest.TestCase):
    def test_wave_banner_and_map(self):
        from rogue_bot.adapters.vision.screens import waiting_banner

        for text in ("Round 4/30 Wave 2/3", "Boss in 4 rolls", "Boss in rolls"):
            self.assertTrue(waiting_banner(text))
        self.assertFalse(waiting_banner("Boss Rush"))


class ReturnFlowTest(unittest.TestCase):
    def test_return_through_popups_between_chapters(self):
        from unittest.mock import patch

        from rogue_bot.application.session import plan

        series = Series(2)
        with patch("rogue_bot.application.planning.continue_point", return_value=(92, 616)):
            for view, expected in [
                ({"screen": "home", "mode": "adventure"}, "home"),
                ({"screen": "victory"}, "victory"),
                ({"screen": "popup", "button": "X", "x": 260, "y": 110}, "close"),
                ({"screen": "popup", "button": "Later", "x": 94, "y": 510}, "close"),
                ({"screen": "popup", "button": "Buy", "x": 100, "y": 510}, None),
                ({"screen": "home", "mode": "adventure"}, "home"),
                ({"screen": "defeat"}, "defeat"),
                ({"screen": "home"}, "done"),
            ]:
                action, _ = plan(view, series, set(), object())
                self.assertEqual(action, expected)
                series.apply(action)
        self.assertEqual(series.completed, 2)
        self.assertEqual(series.phase, "done")


class JournalTest(unittest.TestCase):
    def test_writer_can_commit_while_replay_reads(self):
        import sqlite3
        import tempfile
        from pathlib import Path

        from rogue_bot.adapters.storage.journal import open_journal

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.db"
            writer = open_journal(path)
            writer.execute("CREATE TABLE sample(id)")
            writer.executemany("INSERT INTO sample VALUES (?)", [(1,), (2,)])
            writer.commit()
            reader = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            cursor = reader.execute("SELECT id FROM sample")
            self.assertEqual(next(cursor), (1,))
            writer.execute("PRAGMA busy_timeout=100")
            writer.execute("INSERT INTO sample VALUES (3)")
            writer.commit()
            self.assertEqual(cursor.fetchall(), [(2,)])
            reader.close()
            writer.close()


class ShopGuardTest(unittest.TestCase):
    def test_remaining_stock_changes_even_with_rounded_balance(self):
        from rogue_bot.adapters.vision.verification import shop_progress

        before = np.zeros((1386, 636, 3), dtype=np.uint8)
        after = before.copy()
        after[430:440, 372:380] = 255
        self.assertTrue(shop_progress(before, after, "stat"))
        self.assertFalse(shop_progress(before, before, "stat"))
        self.assertFalse(shop_progress(before, after, "refresh"))


class TrainingLayoutTest(unittest.TestCase):
    def test_short_offer_requires_two_matching_frames(self):
        from rogue_bot.domain.decisions import settled_offer

        partial = {"screen": "settling", "cards": ["Poison Strike", "Energetic"]}
        self.assertIsNone(settled_offer(partial, None))
        offer = settled_offer(partial, ["Poison Strike", "Energetic"])
        self.assertEqual(decide(offer, set()), "Energetic")
        self.assertEqual(target(offer, "Energetic"), (156, 388))
        one = {"screen": "settling", "cards": ["Energetic"]}
        self.assertEqual(decide(settled_offer(one, ["Energetic"]), set()), "Energetic")


class DiceTransitionTest(unittest.TestCase):
    def test_score_change_before_tap_cancels_roll(self):
        from unittest.mock import Mock, patch

        run = make_session(self)
        run.phone = Mock()
        with patch(
            "rogue_bot.adapters.vision.verification.dice_battle",
            return_value={"screen": "dice", "points": 17},
        ):
            self.assertTrue(run.stale({"screen": "dice", "points": 7}, (224, 655)))
            self.assertFalse(run.stale({"screen": "dice", "points": 17}, (91, 655)))

    def test_no_second_roll_while_total_is_animating(self):
        from unittest.mock import Mock, patch

        run = make_session(self)

        run.phone = Mock()
        run.series = Series(1, phase="playing")
        run.record = Mock()
        view = {"screen": "dice", "points": 7}
        run.previous = ("throw", None, view)
        run.recognize = Mock(return_value=view)
        with (
            patch("rogue_bot.application.session.preview"),
            patch("cv2.imwrite", return_value=True),
        ):
            run.step()
        run.phone.tap.assert_not_called()
        self.assertEqual(run.record.call_args.args[0]["screen"], "wait")


class LocalFastPathTest(unittest.TestCase):
    def test_idle_roll_has_priority_over_speed_control(self):
        from rogue_bot.adapters.vision.screens import automatic_play

        frame = np.zeros((2772, 1272, 3), np.uint8)
        frame[646 * 4 : 672 * 4, 15 * 4 : 68 * 4] = (77, 42, 63)
        frame[650 * 4 : 656 * 4, 15 * 4 : 68 * 4] = (155, 220, 245)
        self.assertTrue(automatic_play(frame))
        frame[574 * 4 : 617 * 4, 127 * 4 : 184 * 4] = (30, 60, 240)
        self.assertFalse(automatic_play(frame))

    def test_continue_may_move_to_center_after_x2_expires(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import continue_point

        for labels, point in [
            (["Continue"], (92, 616)),
            (["Con", "Continue"], (159, 602)),
            (["Ad", "X2"], None),
        ]:
            with patch("rogue_bot.adapters.vision.screens.read", side_effect=labels):
                self.assertEqual(continue_point(None), point)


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

        from rogue_bot.adapters.vision.screens import shop_path

        with (
            patch("rogue_bot.adapters.vision.screens.path_icon", side_effect=["shop", "camp"]),
            patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=["Path A", "Path B", "?", "?"] * 2,
            ),
        ):
            self.assertIsNone(shop_path(np.zeros((2772, 1272, 3), np.uint8)))

    def test_path_retries_unclear_labels_on_resampled_image(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import shop_path

        with (
            patch("rogue_bot.adapters.vision.screens.path_icon", side_effect=["shop", "camp"]),
            patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=["Path ?", "Path A", "Path B", "95"],
            ),
        ):
            frame = np.zeros((2772, 1272, 3), np.uint8)
            self.assertEqual(decide(shop_path(frame), set()), "right")


class RunBudgetTest(unittest.TestCase):
    def make_run(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        run = make_session(self)
        run.series = Series(1, phase="playing", mode="elite")
        run.folder = Path(self.enterContext(TemporaryDirectory()))
        return run

    def test_long_elite_chapter_can_finish_past_400_frames(self):
        from unittest.mock import patch

        run = self.make_run()
        frames = iter(range(1, 406))

        def step():
            frame = next(frames)
            if frame == 405:
                run.apply({"screen": "home"}, "done")
            elif frame == 404:
                run.apply({"screen": "victory"}, "victory")
            elif frame % 50 == 0:
                run.apply({"screen": "camp"}, "camp")

        run.step = step
        with patch("rogue_bot.application.session.time.sleep"):
            run.play()
        self.assertEqual(run.series.completed, 1)
        self.assertEqual(run.series.phase, "done")

    def test_stalled_screen_has_a_separate_limit(self):
        from unittest.mock import Mock, patch

        from rogue_bot.application.session import MAX_IDLE_SECONDS

        run = self.make_run()
        run.clock = Clock()
        times = iter([MAX_IDLE_SECONDS - 0.1, MAX_IDLE_SECONDS])

        def advance():
            run.clock.now = next(times)

        run.step = Mock(side_effect=advance)
        with (
            patch("rogue_bot.application.session.time.sleep"),
            self.assertRaisesRegex(RuntimeError, "No actions"),
        ):
            run.play()
        self.assertEqual(run.step.call_count, 2)

    def test_round_spike_does_not_keep_stalled_combat_alive_across_pause(self):
        from unittest.mock import patch

        clock = Clock()
        run = make_session(self, clock=clock)
        run.series.phase = "playing"
        pause = run.folder / "pause"

        def resume():
            clock.advance(30)
            pause.unlink()

        run.pause_wait = resume
        observations = iter([(0, 1), (20, 9), (40, 2), (60, 3)])

        def step():
            now, number = next(observations)
            clock.now = now
            with patch(
                "rogue_bot.application.session.combat_position", return_value=(number, None)
            ):
                run.observe_combat(None)
            if number == 3:
                pause.touch()
                clock.now = 180

        run.step = step
        with self.assertRaisesRegex(RuntimeError, "No actions"):
            run.play()
        self.assertEqual(run.last_action, 30)
        self.assertEqual(run.last_progress, 90)
        self.assertEqual(clock(), 210)
        run.phone.tap.assert_not_called()

    def test_round_jump_needs_two_fresh_samples(self):
        from unittest.mock import patch

        run = self.make_run()
        run.clock = Clock()
        for number, expected, progress in [
            (1, 1, 0),
            (9, 1, 0),
            (2, 2, 12),
            (7, 2, 12),
            (8, 2, 12),
            (8, 8, 24),
            (7, 8, 24),
            (9, 9, 32),
        ]:
            run.clock.advance(4)
            with patch(
                "rogue_bot.application.session.combat_position", return_value=(number, None)
            ):
                run.observe_combat(None)
            self.assertEqual(run.combat_position, (expected, None))
            self.assertEqual(run.last_progress, progress)
        run.phone.tap.assert_not_called()

    def play_auto_combat(self, run, banners):
        from unittest.mock import Mock, patch

        run.record = Mock()
        run.clock = Mock(return_value=0)
        observations = iter(zip((108, 116, 120, 121), banners, strict=True))

        def step():
            now, banner = next(observations)
            run.clock.return_value = now
            with patch("rogue_bot.adapters.vision.screens.read", return_value=banner):
                run.process_observation(None, {"screen": "wait"})
            if now == 121:
                (run.folder / "stop").touch()

        run.step = step
        with patch("rogue_bot.adapters.vision.screens.automatic_play", return_value=True):
            run.play()

    def test_auto_combat_progress_extends_idle_time_without_an_input(self):
        run = self.make_run()
        run.series.mode = "adventure"
        self.play_auto_combat(run, ["Round 7/30 Wave 2/3"] + ["Round 8/30 Wave 3/3"] * 3)
        self.assertEqual(run.record.call_count, 4)
        self.assertEqual(run.last_action, 0)
        self.assertEqual(run.last_progress, 116)
        run.phone.tap.assert_not_called()

    def test_round_progress_without_wave_extends_idle_time(self):
        run = self.make_run()
        run.series.mode = "adventure"
        self.play_auto_combat(run, ["Round 2/30"] + ["Round 3/30"] * 3)
        self.assertEqual(run.last_progress, 116)
        run.phone.tap.assert_not_called()

    def test_missing_wave_cannot_create_progress_in_same_round(self):
        for banner in ("Round 3/30 Wave 1/3", "Round 4/30 Wave 7/3", "Round 4/30 | f"):
            with self.subTest(banner=banner):
                run = self.make_run()
                with self.assertRaisesRegex(RuntimeError, "No actions"):
                    self.play_auto_combat(run, ["Round 3/30"] + [banner] * 3)
                run.phone.tap.assert_not_called()

    def test_wave_progress_counts_after_round_only_baseline(self):
        run = self.make_run()
        self.play_auto_combat(
            run,
            ["Round 3/30", "Round 3/30 Wave 1/3", "Round 3/30 Wave 2/3", "Round 3/30"],
        )
        self.assertEqual(run.last_progress, 120)
        run.phone.tap.assert_not_called()

    def test_stalled_combat_ignores_flicker_and_invalid_counters(self):
        current = "Round 8/30 Wave 3/3"
        for banner in (
            current,
            "Round 7/30 Wave 2/3",
            "Round 38/30 Wave 3/3",
            "Boss in 4 rolls",
        ):
            with self.subTest(banner=banner):
                run = self.make_run()
                with self.assertRaisesRegex(RuntimeError, "No actions"):
                    self.play_auto_combat(run, [current, banner, current, current])
                self.assertEqual(run.record.call_count, 3)
                run.phone.tap.assert_not_called()

    def test_combat_progress_requires_automatic_play(self):
        from unittest.mock import patch

        run = self.make_run()
        with patch("rogue_bot.adapters.vision.screens.automatic_play", return_value=False):
            run.observe_combat(None)
        self.assertIsNone(run.combat_position)
        run.phone.tap.assert_not_called()


class LocalAnimationTest(unittest.TestCase):
    def test_intro_over_bright_board_waits_locally(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local

        frame = np.full((2772, 1272, 3), 130, np.uint8)

        def banner(frame, rect, *args, **kwargs):
            return "Survive 30 Rolls" if rect == (76, 145, 242, 174) else ""

        with patch("rogue_bot.adapters.vision.screens.read", side_effect=banner):
            self.assertEqual(local(frame), {"screen": "wait", "reason": "intro"})

    def test_lucky_treasure_waits_only_on_empty_red_panel(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import lucky_treasure

        frame = np.zeros((2772, 1272, 3), np.uint8)
        button = frame[580 * 4 : 619 * 4, 91 * 4 : 228 * 4]
        button[:] = (70, 218, 180)
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["LUCKY TREASURE", "SPIN!"]
        ):
            self.assertEqual(lucky_treasure(frame), {"screen": "spin"})
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["LUCKY TREASURE", "?"]
        ):
            self.assertIsNone(lucky_treasure(frame))
        button[:] = (33, 25, 148)
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["LUCKY TREASURE", "SHOP"]
        ):
            self.assertEqual(lucky_treasure(frame)["screen"], "wait")
            self.assertIsNone(lucky_treasure(frame))


class ReviveTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.frame[220 * 4 : 250 * 4, 30 * 4 : 285 * 4] = (119, 58, 74)
        self.frame[388 * 4 : 434 * 4, 106 * 4 : 210 * 4] = (59, 223, 192)

    def test_free_revive_precedes_dark_loading_check(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local
        from rogue_bot.application.session import plan

        for mode, left in [("elite", 2), ("adventure", 1)]:
            with patch(
                "rogue_bot.adapters.vision.screens.read",
                side_effect=[
                    "Revive Now!",
                    f"Free Revives left today: {left}/2",
                    "Revive",
                ],
            ):
                view = local(self.frame)
            self.assertEqual(view, {"screen": "revive", "free_left": left})
            series = Series(1, phase="playing", mode=mode)
            self.assertEqual(plan(view, series, set(), self.frame), ("revive", (159, 413)))
            series.apply("revive")
            self.assertEqual((series.completed, series.phase), (0, "playing"))
            self.assertEqual(plan(view, Series(1), set(), self.frame), (None, None))

    def test_video_free_requires_title_icon_color_and_label_on_both_frames(self):
        from unittest.mock import Mock, patch

        from rogue_bot.adapters.vision.screens import local
        from rogue_bot.application.session import plan

        self.frame[390 * 4 : 430 * 4, 165 * 4 : 269 * 4] = (0, 184, 242)
        self.frame[399 * 4 : 421 * 4, 179 * 4 : 201 * 4] = (222, 68, 155)
        run = make_session(self)
        run.phone = Mock()
        run.phone.frame.return_value = self.frame
        with patch(
            "rogue_bot.adapters.vision.screens.read", side_effect=["Revive Now!", "Free"]
        ):
            view = local(self.frame)
        self.assertEqual(view, {"screen": "revive", "video_free": True})
        for mode in ("adventure", "elite"):
            series = Series(1, phase="playing", mode=mode)
            self.assertEqual(
                plan(view, series, set(), self.frame), ("revive_video", (226, 413))
            )
        self.assertEqual(plan(view, Series(1), set(), self.frame), (None, None))
        for title, label, stale in [
            ("Revive Now!", "Free", False),
            ("Revive Now!", "300", True),
            ("Revive Now!", "Free 300", True),
            ("Revive Now!", "", True),
            ("Other", "Free", True),
        ]:
            with patch(
                "rogue_bot.adapters.vision.screens.read", side_effect=[title, label, ""]
            ):
                self.assertEqual(run.stale(view, (226, 413)), stale)
        for start, end in [(179, 201), (201, 263)]:
            changed_frame = self.frame.copy()
            changed_frame[:, start * 4 : end * 4] = 0
            run.phone.frame.return_value = changed_frame
            with patch(
                "rogue_bot.adapters.vision.screens.read", side_effect=["Revive Now!", "Free"]
            ):
                self.assertTrue(run.stale(view, (226, 413)))

    def test_paid_expired_or_unclear_offers_are_ignored(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local

        for balance, button in [
            ("Free Revives left today: 0/2", "Revive"),
            ("Free Revives left today: 3/2", "Revive"),
            ("Free Revives left today: ?/2", "Revive"),
            ("Revive for 100", "Revive"),
            ("", "Revive"),
            ("Free Revives left today: 1/2", "Revive 50"),
            ("Free Revives left today: 1/2", "Watch ad"),
        ]:
            with (
                self.subTest(balance=balance, button=button),
                patch(
                    "rogue_bot.adapters.vision.screens.read",
                    side_effect=["Revive Now!", balance, button],
                ),
            ):
                self.assertEqual(local(self.frame)["screen"], "wait")
        for value in (0, -1, None, True, "1"):
            self.assertIsNone(decide({"screen": "revive", "free_left": value}, set()))

    def test_disabled_button_cannot_revive(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import local

        self.frame[388 * 4 : 434 * 4, 106 * 4 : 210 * 4] = (90, 90, 90)
        with patch("rogue_bot.adapters.vision.screens.read", side_effect=["Revive Now!"]):
            self.assertEqual(local(self.frame)["screen"], "wait")

    def test_free_offer_must_still_be_present_before_tap(self):
        from unittest.mock import Mock, patch

        run = make_session(self)
        run.phone = Mock()
        view = {"screen": "revive", "free_left": 2}
        with patch(
            "rogue_bot.adapters.vision.verification.revive_offer",
            side_effect=[view, {"screen": "wait"}, None, dict(view, free_left=1)],
        ):
            self.assertFalse(run.stale(view, (159, 413)))
            for _ in range(3):
                self.assertTrue(run.stale(view, (159, 413)))

    def test_no_second_tap_on_same_offer(self):
        from unittest.mock import Mock, patch

        run = make_session(self)

        run.phone = Mock()
        run.series = Series(1, phase="playing")
        run.record = Mock()
        view = {"screen": "revive", "free_left": 2}
        run.previous = ("revive", None, view)
        run.recognize = Mock(return_value=view)
        with (
            patch("rogue_bot.application.session.preview"),
            patch("cv2.imwrite", return_value=True),
        ):
            run.step()
        run.phone.tap.assert_not_called()
        self.assertEqual(run.record.call_args.args[0]["screen"], "wait")


class BattleResultTest(unittest.TestCase):
    def test_defeat_and_victory_require_their_own_labels(self):
        from unittest.mock import patch

        from rogue_bot.adapters.vision.screens import battle_result

        for labels, expected in [
            (["9 Rolls", "~ DEFEAT _.", "You Survived"], {"screen": "defeat"}),
            (["9 Rolls", "DEFEAT", ""], None),
            (["9 Rolls", "VICTORY!"], None),
            (["30 Rolls", "VICTORY!"], {"screen": "victory"}),
            (["9 Rolls", "Revive Now!"], None),
        ]:
            with (
                patch("rogue_bot.adapters.vision.screens.read", side_effect=labels),
                patch(
                    "rogue_bot.adapters.vision.screens.continue_point", return_value=(159, 602)
                ),
            ):
                self.assertEqual(battle_result(None), expected)
