import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device.capture import FrameBuffer, VideoFrame
from rogue_bot.adapters.device.phone import Phone, visual_change
from rogue_bot.adapters.vision import (
    events,
    minigames,
    ocr,
    screens,
    shops,
    skill_cards,
)
from rogue_bot.application.session import UNKNOWN_SECONDS, Run
from rogue_bot.domain.layout import HIGHER, STANDARD
from tests.support import simulated_phone


class OCRTest(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((2772, 1272, 3), np.uint8)
        self.enterContext(patch.object(ocr._worker, "cache", {}, create=True))
        ocr.reset_ocr_stats()

    def test_backend_is_bound_once_per_thread(self):
        import threading

        for backend in ("native", "cli", "auto"):
            with (
                self.subTest(backend=backend),
                patch.object(ocr, "_worker", threading.local()),
                patch.object(ocr, "defaults", return_value=Mock(ocr=backend)) as config,
                patch.object(ocr, "Engine") as engine,
                patch.object(ocr.subprocess, "run", return_value=Mock(stdout=b"cli")) as cli,
            ):
                if backend == "auto":
                    engine.side_effect = OSError("no library")
                engine.return_value.read.return_value = "native"
                for multiline in (True, False):
                    result = ocr.recognize_mask(self.frame[:8, :8, 0], multiline)
                    self.assertEqual(result, "native" if backend == "native" else "cli")
                config.assert_called_once()
                self.assertEqual(engine.call_count, int(backend != "cli"))
                self.assertEqual(cli.call_count, 0 if backend == "native" else 2)
                if backend == "native":
                    self.assertEqual(
                        [call.args[1] for call in engine.return_value.read.call_args_list],
                        [6, 7],
                    )

    def test_forced_native_does_not_fall_back_to_cli(self):
        import threading

        with (
            patch.object(ocr, "_worker", threading.local()),
            patch.object(ocr, "defaults", return_value=Mock(ocr="native")),
            patch.object(ocr, "Engine", side_effect=OSError("no library")),
            patch.object(ocr.subprocess, "run") as cli,
            self.assertRaises(OSError),
        ):
            ocr.recognize_mask(self.frame, False)
        cli.assert_not_called()

    def test_unreadable_silver_shop_stops_local_search(self):
        with (
            patch.object(screens.combat, "revive_offer", return_value=None),
            patch.object(minigames, "claim_visible", return_value=False),
            patch.object(screens.combat, "speed_control", return_value=None),
            patch.object(screens.combat, "automatic_play", return_value=False),
            patch.object(screens.combat, "victory_crown", return_value=False),
            patch.object(shops, "silver_shop_layout", return_value=True),
            patch.object(shops, "shop", return_value=None) as shop,
            patch.object(screens, "quick_dialog") as background,
        ):
            self.assertIsNone(screens.local(self.frame))
            self.assertEqual(shop.call_count, 2)
            background.assert_not_called()

    def test_masks_match_reference_on_strided_input_at_every_threshold(self):
        import cv2

        image = np.random.default_rng(42).integers(0, 256, (88, 144, 3), dtype=np.uint8)[:, ::2]
        rect = (1, 1, 16, 19)
        region = ocr.crop(image, rect)
        with patch.object(ocr, "recognize_mask", side_effect=lambda mask, multi: (mask, multi)):
            for threshold in range(256):
                for green in (False, True):
                    ref = (
                        region[:, :, 1]
                        if green
                        else np.min(region, axis=2)
                        if threshold
                        else cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
                    )
                    if threshold:
                        ref = np.where(ref > threshold, 0, 255).astype(np.uint8)
                    mask, multi = ocr.read(image, rect, threshold, green, multiline=True)
                    self.assertTrue(multi)
                    self.assertEqual(mask.dtype, np.uint8)
                    np.testing.assert_array_equal(mask, ref)

    def test_change_thresholds_are_strict_for_each_channel(self):
        from rogue_bot.adapters.vision.verification import changed

        original = np.zeros((10, 10, 3), np.uint8)
        for channel in range(3):
            for difference in (55, 56):
                for count in (8, 9, 10):
                    latest = original.copy()
                    latest.reshape(-1, 3)[:count, channel] = difference
                    self.assertEqual(changed(original, latest), count > 9 and difference > 55)

    def test_dark_reward_requires_received_header_and_claim_prompt(self):
        for prompt, header, screen in [
            ("Tap anywhere to claim", "You Received", "dismiss"),
            ("Tap anywhere to claim", "You Forgot", "wait"),
            ("Tap anywhere to claim", "Loading", "wait"),
            ("", "You Received", "wait"),
        ]:
            with (
                self.subTest(prompt=prompt, header=header),
                patch(
                    "rogue_bot.adapters.vision.ocr.read",
                    side_effect=[prompt, header, "", ""],
                ),
            ):
                self.assertEqual(screens.local(self.frame)["screen"], screen)

    def test_fairy_retries_empty_right_label_but_still_checks_both_effects(self):
        title = "generous fairy's new blessing"
        outcome = "Replace Flash Frost with a Random Skill of the same Rarity"
        for left, right, expected in (
            (outcome, "Upgradea\nSkill", "right"),
            (outcome, "Forget a Skill", None),
            ("Replace with a random item", "Upgrade a Skill", None),
        ):

            def read(_, box, threshold, *, multiline=False):
                if box == (166, 470, 284, 500):
                    return "Regular Blessing" if threshold == 120 and multiline else ""
                return {
                    (40, 470, 161, 500): "Special Blessing",
                    (40, 601, 162, 686): left,
                    (164, 601, 292, 686): right,
                }[box]

            with patch.object(ocr, "read", read):
                view = events.card_event(self.frame, title)
            self.assertEqual((view or {}).get("side"), expected)

    def test_exact_cache_and_fresh_prices(self):
        with patch(
            "rogue_bot.adapters.vision.ocr.recognize_mask", return_value="name"
        ) as engine:
            box = (85, 307, 290, 328)
            ocr.read(self.frame, box)
            ocr.read(self.frame, box)
            self.frame[307 * 4, 85 * 4] = 255
            ocr.read(self.frame, box)
            ocr.read(self.frame, box, multiline=True)
            for _ in range(2):
                ocr.read(self.frame, (190, 653, 225, 676))
            self.assertEqual(engine.call_count, 5)
            self.assertEqual(ocr.ocr_stats()["hits"], 1)

    def test_cache_size_limit(self):
        with patch("rogue_bot.adapters.vision.ocr.recognize_mask", return_value=""):
            for n in range(140):
                self.frame[307 * 4, 85 * 4 + n] = 255
                ocr.read(self.frame, (85, 307, 290, 328))
        self.assertEqual(len(ocr._worker.cache), 128)

    def test_free_refresh_skips_only_the_redundant_price_crop(self):
        for label, price, allowed in [("FREE", None, True), ("", "12", True), ("", "", False)]:
            responses = [label] + ([] if price is None else [price]) + ["107"]
            with patch.object(ocr, "read", side_effect=responses) as read:
                view = shops.shop(self.frame)
            self.assertEqual(view["refresh"], allowed)
            self.assertEqual(view["balance_label"], "107")
            self.assertEqual(read.call_count, len(responses))

    def test_stat_requires_exact_short_label(self):
        with (
            patch(
                "rogue_bot.adapters.vision.shops.enabled",
                side_effect=[False, False, False, True],
            ),
            patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=["| per J", "DEF", "FREE", "123"],
            ),
        ):
            self.assertEqual(shops.shop(self.frame)["stat"], "DEF")
        with (
            patch(
                "rogue_bot.adapters.vision.shops.enabled",
                side_effect=[False, False, False, True],
            ),
            patch("rogue_bot.adapters.vision.ocr.read", side_effect=["| per J", "DE?"]),
        ):
            self.assertIsNone(shops.shop(self.frame))

    def test_trash_border_needs_confirmation_and_empty_other_slots(self):
        self.frame[303 * 4 : 329 * 4] = 200
        with (
            patch("rogue_bot.adapters.vision.skill_cards.skill_names", return_value=[None] * 3),
            patch(
                "rogue_bot.adapters.vision.ocr.read",
                side_effect=["Trash |", "Trash", "Trash |", "Trask"],
            ),
        ):
            self.assertEqual(
                skill_cards.skill_offer(self.frame, "POWER UP!")["cards"], ["Trash"]
            )
            self.assertNotIn("cards", skill_cards.skill_offer(self.frame, "POWER UP!"))

    def test_herb_rechecks_missing_label_without_relaxing_outcomes(self):
        title = "the mysterious herb"
        outcome = "Replace a random skill with another skill of a higher rarity"
        labels = ["Make Tea", "", "Upgradea Random Skill", outcome, "Eat It"]
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels):
            self.assertEqual(events.card_event(None, title)["side"], "left")
        with patch("rogue_bot.adapters.vision.ocr.read", side_effect=labels[:-1] + ["Pay"]):
            self.assertIsNone(events.card_event(None, title))
        with patch(
            "rogue_bot.adapters.vision.ocr.read",
            side_effect=labels[:3] + ["Lose HP", "Eat It"],
        ):
            self.assertIsNone(events.card_event(None, title))

    def test_color_probes_alone_never_select_a_skill(self):
        self.frame[213 * 4, [51 * 4, 266 * 4]] = [0, 168, 217]
        with (
            patch("rogue_bot.adapters.vision.ocr.read", return_value="BUY"),
            patch("rogue_bot.adapters.vision.skill_cards.skill_offer") as offer,
        ):
            self.assertIsNone(screens.quick_dialog(self.frame, None))
            offer.assert_not_called()


class EventLoopTest(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((2772, 1272, 3), np.uint8)
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("rogue_bot.application.session.lock_phone"))
        self.phone = simulated_phone()
        self.phone.frame.return_value = self.image
        self.session = self.enterContext(closing(Run(self.path, False, phone=self.phone)))
        self.session.series.phase = "playing"

    def test_post_input_waits_for_stable_change(self):
        before = VideoFrame(self.image, 1, 1, 1)
        after = self.image.copy()
        after[360:440, 340:460] = 255
        self.assertFalse(visual_change(self.image, after))
        self.assertTrue(visual_change(self.image, after, (100, 100)))
        p = Phone.__new__(Phone)
        p.source = Mock()
        p.before_input = before
        p.after_input = 1.15
        p.source.frames.wait_update.side_effect = [
            VideoFrame(after, 2, 1.2, 1),
            VideoFrame(after, 3, 1.25, 1),
        ]
        with patch("rogue_bot.adapters.device.phone.time.monotonic", return_value=1):
            p.wait_for_update((100, 100), False, 0)
        calls = p.source.frames.wait_update.call_args_list
        self.assertEqual([x.args[0] for x in calls], [1.15, 1.2])

    def test_balance_watch_restarts_on_digit_changes_in_both_layouts(self):
        from tests.support import Clock

        for layout in (STANDARD, HIGHER):
            clock = Clock()
            settled = shops.shop_watch(layout, clock)
            self.assertFalse(settled(self.image))
            clock.advance(0.12)
            ocr.crop(self.image, layout.token_box)[:10, :10] = 255
            self.assertFalse(settled(self.image))
            clock.advance(0.06)
            self.assertFalse(settled(self.image))
            clock.advance(0.06)
            self.assertTrue(settled(self.image))
        self.phone.tap.assert_not_called()

    def shop_rescan_time(self, animation, skill=""):
        from functools import partial

        from tests.support import Clock

        clock = Clock()
        self.session.clock = clock
        self.phone.mode = "grpc"
        self.phone.before_input = VideoFrame(self.image, 1, 0, 1)
        self.phone.after_input = 0.15
        self.phone.wait_for_signal = partial(Phone.wait_for_signal, self.phone)
        offer = dict(
            screen="shop",
            skills=["", skill, ""],
            stat="ATK",
            refresh=False,
            balance_label="120",
        )
        digits = ocr.crop(self.image, STANDARD.token_box)[:10, :10]

        def sample(after, timeout):
            clock.advance(min(max(after - clock(), 0.05), timeout))
            if clock() < animation:
                digits[:] = 255 - digits
            return VideoFrame(self.image, 2, clock(), 1)

        def recognize(frame):
            if self.phone.tap.called:
                (self.path / "stop").touch()
                return {"screen": "wait"}
            self.assertEqual(clock(), 0)
            return offer

        self.phone.source.frames.wait_update.side_effect = sample
        with (
            patch("rogue_bot.adapters.device.phone.time.monotonic", clock),
            patch.object(self.session, "recognize", recognize),
            patch("rogue_bot.adapters.vision.verification.local", return_value=offer),
        ):
            self.session.play()
        self.phone.tap.assert_called_once()
        return clock()

    def test_shop_rescans_when_silver_settles_after_combat_timeout(self):
        elapsed = self.shop_rescan_time(0.68)
        self.assertGreaterEqual(elapsed, 0.75)
        self.assertLess(elapsed, 0.9)

    def test_shop_still_rescans_if_counter_never_settles(self):
        self.assertAlmostEqual(self.shop_rescan_time(2), 0.9)

    def test_skill_purchase_allows_a_longer_silver_animation(self):
        self.assertAlmostEqual(self.shop_rescan_time(2, "Shuriken Throw"), 1.0)

    def test_combat_probe_wakes_on_controls_without_ocr(self):
        badge = ocr.crop(self.image, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)
        self.phone.mode = "grpc"
        self.session.step()
        probe = self.session.watch
        if probe is None:
            self.fail("Combat did not install a video probe")
        with patch.object(ocr, "read") as read:
            self.assertFalse(probe(self.image))
            for box, color in [
                ((45, 226, 46, 227), (150, 40, 50)),
                ((127, 574, 184, 617), (30, 40, 230)),
                ((42, 648, 66, 667), (255, 255, 255)),
            ]:
                changed = self.image.copy()
                ocr.crop(changed, box)[:] = color
                self.assertTrue(probe(changed))
            with patch.object(minigames, "claim_visible", return_value=True):
                self.assertTrue(probe(self.image))
            read.assert_not_called()
        self.phone.tap.assert_not_called()

    def test_combat_probe_timeout_forces_a_fresh_scan_before_input(self):
        from tests.support import Clock

        clock = Clock()
        p = Phone.__new__(Phone)
        p.mode = "grpc"
        p.source = Mock()
        p.before_input = p.last = None
        p.after_input = 0
        p.verify = Mock()
        p.tap = Mock(return_value=True)
        self.session.phone = p
        self.session.clock = clock
        badge = ocr.crop(self.image, (15, 646, 68, 672))
        badge[:] = (70, 45, 55)
        badge[:20] = (155, 210, 230)

        def fresh(after):
            if after >= 0.6:
                (self.path / "stop").touch()
            return VideoFrame(self.image, 1, after, 1)

        def sample(after, timeout):
            clock.advance(min(0.05, timeout))
            return VideoFrame(self.image, 2, clock(), 1)

        p.source.frames.read.side_effect = fresh
        p.source.frames.wait_update.side_effect = sample
        with (
            patch("rogue_bot.adapters.device.phone.time.monotonic", clock),
            patch.object(ocr, "read", return_value="x4") as read,
        ):
            self.session.play()
        self.assertAlmostEqual(clock(), 0.6)
        self.assertEqual(p.verify.call_count, 2)
        self.assertEqual(
            [call.args[1] for call in read.call_args_list],
            [(42, 648, 66, 667), (76, 73, 242, 93), (76, 38, 242, 58), (42, 648, 66, 667)],
        )
        self.assertGreater(p.source.frames.wait_update.call_count, 2)
        p.tap.assert_not_called()

    def test_combat_wait_stops_on_generation_change_or_cancellation(self):
        p = Phone.__new__(Phone)
        p.source = Mock()
        p.last = VideoFrame(self.image, 1, 1, 1)
        p.before_input = None
        p.after_input = 0
        p.source.frames.wait_update.side_effect = [
            VideoFrame(self.image, 2, 1.1, 1),
            VideoFrame(self.image, 3, 1.2, 2),
        ]
        probe = Mock(return_value=False)
        p.wait_for_signal(probe, lambda: False, 0.6, interval=0.04)
        p.wait_for_signal(probe, lambda: True, 0.6)
        probe.assert_called_once_with(self.image)
        calls = p.source.frames.wait_update.call_args_list
        self.assertEqual([x.args[0] for x in calls], [1, 1.1 + 0.04])
        self.assertEqual(p.last.sequence, 1)
        p.source.frames.read.assert_not_called()

    def test_static_timeout_and_disconnection(self):
        frames = FrameBuffer()
        self.assertIsNone(frames.wait_update(0, 0))
        frames.reset("lost")
        with self.assertRaisesRegex(RuntimeError, "lost"):
            frames.wait_update(0, 0)

    def test_miner_waits_for_reward_animation_and_rechecks_cell(self):
        self.session.clock = Mock(return_value=100)
        self.session.budget.last_action = 99
        self.session.previous = ("dismiss", None, {"screen": "dismiss"})
        view = {"screen": "miner", "picks": 6, "cell": [6, 3]}
        with (
            patch("rogue_bot.application.recognition.local", return_value=view),
            patch(
                "rogue_bot.adapters.vision.minigames.treasure_miner", return_value=view
            ) as verify,
        ):
            self.session.step()
            self.phone.tap.assert_not_called()
            self.session.clock.return_value = 101
            self.session.step()
            verify.assert_called_once()
            self.phone.tap.assert_called_once()

    def test_completed_treasure_delays_next_dig(self):
        from rogue_bot.domain.miner import Board

        self.session.clock = Mock(return_value=101.2)
        self.session.budget.last_action = 100
        self.session.previous = (
            "dig",
            None,
            {"screen": "miner", "picks": 2, "cell": [0, 2]},
        )
        view = {"screen": "miner", "picks": 1, "cell": [0, 4]}
        board = Board({(0, i): "purple" for i in range(4)})
        with (
            patch("rogue_bot.application.recognition.local", return_value=view),
            patch("rogue_bot.adapters.vision.miner.scan", return_value=(board, 1)),
            patch("rogue_bot.adapters.vision.minigames.treasure_miner", return_value=view),
        ):
            self.session.step()
            self.phone.tap.assert_not_called()
            self.session.clock.return_value = 103.5
            self.session.step()
            self.phone.tap.assert_called_once()

    def test_no_repeat_when_button_lingers(self):
        self.session.clock = Mock(return_value=100)
        with patch("rogue_bot.application.recognition.local", return_value={"screen": "camp"}):
            self.session.step()
            self.session.step()
        self.phone.tap.assert_called_once()
        self.assertEqual(
            self.session.db.execute("SELECT COUNT(*) FROM ocr_timing").fetchone()[0], 2
        )

    def test_unknown_deadline_is_independent_of_fps(self):
        self.session.clock = Mock(return_value=0)
        with patch(
            "rogue_bot.application.recognition.local", return_value={"screen": "unknown"}
        ):
            for _ in range(6):
                self.session.step()
            self.session.clock.return_value = UNKNOWN_SECONDS
            with self.assertRaisesRegex(RuntimeError, "No confident decision"):
                self.session.step()
        self.phone.tap.assert_not_called()

    def test_pause_does_not_spend_time_budget(self):
        flag = self.path / "pause"
        flag.touch()
        self.session.clock = Mock(side_effect=[0, 1, 2001, 2002])
        with (
            patch.object(
                self.session,
                "step",
                side_effect=lambda: setattr(self.session.series, "phase", "done"),
            ) as step,
            patch(
                "rogue_bot.application.session.time.sleep", side_effect=lambda _: flag.unlink()
            ),
        ):
            self.session.play()
        step.assert_called_once()
