import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from rogue_bot.adapters.device.drag import Drag
from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.application.time_attack import play
from rogue_bot.domain.time_attack import Arena, Motion, Tracker, choose_skill, steer


def battlefield(*, boss=False, low=False):
    image = np.zeros((693, 318, 3), np.uint8)
    image[60, 177] = image[59, 271] = (45, 21, 26)
    if boss:
        image[50, 35] = (186, 194, 227)
        image[55, 27] = (162, 170, 203)
        image[81, 300] = (42, 19, 24)
    else:
        image[50, 110] = (186, 194, 227)
        image[55, 102] = (157, 164, 198)
        image[52, 36] = (48, 147, 73)
        image[50, 221] = (45, 21, 26)
    if low:
        image[465:468, 113:119] = (74, 75, 255)
    else:
        image[465:468, 113:146] = (94, 223, 94)
    image[510:525, 144:174] = (64, 200, 248)
    image[170:190, 81:111] = (230, 145, 60)
    image[321:329, 80:91] = (40, 255, 140)
    for x, color in [(110, (110, 46, 255)), (170, (0, 140, 255))]:
        cv2.circle(image, (x, 422), 4, color, -1)
        cv2.circle(image, (x, 422), 2, (255, 255, 255), -1)
    return cv2.resize(image, (1272, 2772), interpolation=cv2.INTER_NEAREST)


def frost_crescent(image, x, y):
    rows, cols = np.ogrid[: image.shape[0], : image.shape[1]]
    radius = np.hypot(cols - x, rows - y)
    hollow = np.hypot(cols - x, rows - y - 12) > 28
    image[hollow & (radius <= 34) & (rows < y + 20)] = (180, 176, 147)
    image[hollow & (radius <= 27)] = (193, 159, 97)


class TimeAttackTest(unittest.TestCase):
    def test_own_crescents_are_not_four_enemies(self):
        image = vision._small(battlefield())
        frost_crescent(image, 127, 570)
        frost_crescent(image, 145, 570)
        cv2.circle(image, (145, 551), 4, (110, 46, 255), -1)
        cv2.circle(image, (145, 551), 2, (255, 255, 255), -1)
        original = vision.observe(image)
        arena = vision.observe(image, frost_filter=True)
        assert original and arena
        self.assertEqual(len(original.enemies), 5)
        self.assertIn((145, 551), arena.shots)
        self.assertEqual(len(arena.enemies), 1)
        self.assertEqual(arena.shots, original.shots)
        image[59, 271] = 0
        self.assertIsNone(vision.observe(image, frost_filter=True))

    def test_frost_filter_keeps_overlapping_enemies_and_boss(self):
        for boss, width in ((False, 28), (True, 96)):
            with self.subTest(boss=boss):
                image = vision._small(battlefield(boss=boss))
                frost_crescent(image, 150, 300)
                image[290 : 290 + width, 130 : 130 + width] = (230, 145, 60)
                original = vision.observe(image)
                assert original
                if boss:
                    self.assertIsNotNone(original.boss_center)
                else:
                    self.assertGreater(len(original.enemies), 1)
                self.assertEqual(vision.observe(image, frost_filter=True), original)

    def test_frost_filter_keeps_shield_and_solid_blue_sprites(self):
        image = vision._small(battlefield())
        cv2.circle(image, (159, 500), 38, (200, 180, 95), 2)
        frost_crescent(image, 160, 300)
        cv2.circle(image, (160, 312), 29, (193, 159, 97), -1)
        original = vision.observe(image)
        assert original
        self.assertEqual(original.hero, (159, 500))
        self.assertGreater(len(original.enemies), 1)
        self.assertEqual(vision.observe(image, frost_filter=True), original)

    def test_shield_confirms_occluded_hero_before_cloud_decoy(self):
        image = vision._small(battlefield(boss=True))
        image[81:90, 109:210] = 255
        image[542:545, 206:215] = (74, 75, 255)
        cv2.circle(image, (252, 577), 38, (200, 180, 95), 2)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.hero, (252, 577))
        self.assertEqual(arena.hp_width, 9)
        # A shield cannot authorize input without a matching bar and HUD.
        image[542:545, 206:215] = 0
        fallback = vision.observe(image)
        assert fallback
        self.assertEqual(fallback.hero, (159, 500))
        image[465:468, 113:146] = 0
        self.assertIsNone(vision.observe(image))
        image[542:545, 206:215] = (74, 75, 255)
        image[59, 271] = 0
        self.assertIsNone(vision.observe(image))

    def test_lantern_shelter_requires_red_field_and_inner_ring(self):
        image = vision._small(battlefield(boss=True))
        image[81:90, 116:203] = 255
        image[300:450] = (52, 40, 119)
        image[540:] = (52, 40, 119)
        white = (250, 250, 250)
        cv2.circle(image, (63, 616), 108, white, 2)
        field = vision.observe(image)
        assert field
        self.assertEqual(field.boss, "Lantern Demon")
        self.assertIsNone(field.shelter)
        cv2.circle(image, (63, 616), 56, white, 2)
        field = vision.observe(image)
        assert field and field.shelter
        self.assertLessEqual(abs(field.shelter[0] - 63), 1)
        self.assertLessEqual(abs(field.shelter[1] - 616), 1)
        image[300:450] = 0
        field = vision.observe(image)
        assert field
        self.assertIsNone(field.shelter)

    def test_shelter_overrides_aim_and_neural_move_until_blast(self):
        policy = Mock(return_value={(36, 0): 1.0})
        for motion in (
            Motion(),
            Motion(policy=policy),
            Motion(policy=policy, neural_boss=True),
        ):
            hero = (143, 508)
            for i in range(12):
                arena = Arena(hero, boss="Lantern Demon", shelter=(58, 452))
                move = motion.plan(arena, (), (), i / 20, i / 20).path[0]
                hero = (hero[0] + move[0], hero[1] + move[1])
                if i >= 3:
                    self.assertLessEqual((hero[0] - 58) ** 2 + (hero[1] - 452) ** 2, 40**2)
            gap = Arena(hero, boss="Lantern Demon")
            self.assertEqual(motion.plan(gap, (), (), 0.6, 0.6).tactic, "shelter")
            self.assertNotEqual(motion.plan(gap, (), (), 0.8, 0.8).tactic, "shelter")
            motion.plan(arena, (), (), 1, 1)
            motion.reset()
            self.assertNotEqual(motion.plan(gap, (), (), 1.05, 1.05).tactic, "shelter")

    def test_dodge_projectiles_inside_the_shelter(self):
        hero = (159, 500)
        arena = Arena(hero, shots=((159, 491),), boss="Lantern Demon", shelter=(128, 500))
        delta = steer(arena)
        assert delta
        self.assertLess(delta[0], 0)
        self.assertLessEqual((31 + delta[0]) ** 2 + delta[1] ** 2, 38**2)

    def test_cancel_before_shelter_move(self):
        phone, drag = Mock(), Mock()
        phone.last.timestamp = 1.0
        field = Arena((159, 525), boss="Lantern Demon", shelter=(58, 452))
        with (
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", return_value=field) as observe,
        ):
            self.assertEqual(play(phone, lambda: observe.call_count >= 2, drag=drag), 0)
        drag.move.assert_not_called()
        drag.release.assert_called()
        phone.tap.assert_not_called()

    def test_detect(self):
        field = vision.observe(battlefield())
        self.assertIsNotNone(field)
        assert field
        self.assertEqual(field.hero, (159, 500))
        self.assertEqual(field.shots, ((110, 422), (170, 422)))
        self.assertEqual(field.gems, ((85, 325),))
        self.assertEqual(len(field.enemies), 1)

    def test_boss_and_low_health(self):
        low = vision.observe(battlefield(boss=True, low=True))
        assert low
        self.assertEqual(low.hero, (159, 500))
        self.assertEqual(low.hp_width, 6)
        self.assertIsNotNone(vision.observe(battlefield(boss=True)))

    def test_subpixel_health_requires_bar_number_hero_cloud_and_hud(self):
        frame = battlefield()
        frame[1857:1878, 449:586] = (23, 12, 31)
        frame[1860:1874, 452:454] = (73, 72, 255)
        frame[1812:1832, 452:466] = 245
        frame[1930:1970, 616:656] = (45, 59, 230)
        # A two-pixel strip disappears when the frame is reduced fourfold.
        self.assertIsNone(vision._hero(vision._small(frame)))
        arena = vision.observe(frame)
        assert arena
        self.assertEqual((arena.hero, arena.hp_width), ((159, 500), 1))
        for region in (
            np.s_[1857:1878, 455:586],
            np.s_[1860:1874, 452:454],
            np.s_[1812:1832, 452:466],
            np.s_[1930:1970, 616:656],
            np.s_[2040:2100],
            np.s_[:400],
        ):
            with self.subTest(region=region):
                copy = frame.copy()
                copy[region] = 0
                self.assertIsNone(vision.observe(copy))

    def test_no_hud_or_hero(self):
        for region in [np.s_[:400], np.s_[1800:]]:
            frame = battlefield()
            frame[region] = 0
            self.assertIsNone(vision.observe(frame))

    def test_steer(self):
        hero = (159, 525)
        self.assertIsNone(steer(Arena(hero)))
        aim = steer(Arena(hero, enemies=((98, 210), (98, 260))))
        assert aim
        self.assertLess(aim[0], 0)
        dodge = steer(Arena(hero, shots=((151, 500),)))
        assert dodge
        self.assertGreater(dodge[0], 0)
        self.assertEqual(choose_skill(("Fire Rate", "Lightning Chain", "Fireworks")), 1)

    def test_ready_requires_game_title_and_instructions(self):
        frame = battlefield()
        with patch.object(vision.ocr, "read", side_effect=["Time Attack", "Play"]):
            self.assertFalse(vision.ready(frame))
        with patch.object(
            vision.ocr, "read", side_effect=["Time Attack", "Hold and drag below Wukong"]
        ):
            self.assertTrue(vision.ready(frame))

    def test_no_input_outside_ready_screen(self):
        phone = Mock()
        phone.last.timestamp = 1.0
        phone.frame.return_value = np.zeros_like(battlefield())
        self.assertEqual(play(phone, lambda: False, Mock(), drag=Mock()), 0)
        phone.send_input.assert_not_called()
        phone.tap.assert_not_called()

    def test_swipe_rechecks_hero_and_cancellation(self):
        field = battlefield()
        for latest, sent in [(np.zeros_like(field), False), (field, True)]:
            phone = Mock()
            phone.last.timestamp = 1.0
            phone.frame.side_effect = [field, field, field, latest]
            drag = Mock()
            drag.move.return_value = True
            with patch.object(vision, "ready", return_value=True):
                count = play(
                    phone,
                    lambda: drag.move.called or (not sent and phone.frame.call_count >= 4),
                    Mock(),
                    drag=drag,
                )
            self.assertEqual(count, int(sent))
            self.assertEqual(drag.move.called, sent)
            if sent:
                self.assertEqual(drag.move.call_args.args[0], (159, 500))
            self.assertTrue(drag.release.called)
            phone.tap.assert_not_called()

    def test_skill_rechecks_titles(self):
        names = ("Fire Rate", "Peach Missiles", "Fireworks")
        for latest in (names, ("Peach Missiles", "Fire Rate", "Fireworks"), None):
            phone = Mock()
            phone.last.timestamp = 1.0
            drag = Mock()
            with (
                patch.object(vision, "ready", return_value=True),
                patch.object(vision, "observe", return_value=None),
                patch.object(vision, "supplies", return_value=False),
                patch.object(vision, "skills", side_effect=[names, latest]),
            ):
                play(
                    phone,
                    lambda: (
                        phone.tap.called or (latest != names and phone.frame.call_count >= 4)
                    ),
                    Mock(),
                    drag=drag,
                )
            self.assertEqual(phone.tap.called, latest == names)
            if latest == names:
                self.assertEqual(phone.tap.call_args.args[0], (159, 250))
            phone.send_input.assert_not_called()

    def test_supply_chest_needs_free_take_button(self):
        frame = (battlefield() * 0.3).astype(np.uint8)
        frame[483 * 4 : 520 * 4, 97 * 4 : 221 * 4] = (59, 224, 192)
        for label in ("Take", "Buy", "Take 50"):
            with patch.object(vision.ocr, "read", side_effect=["Battle Supplies", label]):
                self.assertEqual(vision.supplies(frame), label == "Take")
        self.assertFalse(vision.supplies(battlefield()))

    def test_wait_for_supply_animation_after_boss(self):
        phone, drag = Mock(), Mock()
        phone.last.timestamp = 1.0
        drag.move.return_value = True
        boss = Arena((159, 525), boss="Bat Queen")
        with (
            patch.object(vision, "ready", return_value=True),
            patch.object(vision, "observe", side_effect=[boss, boss, None, None]),
            patch.object(vision, "supplies", side_effect=[False, True, True]),
            patch.object(vision, "skills", return_value=None),
            patch.object(vision, "result", return_value=None),
            patch(
                "rogue_bot.application.time_attack.monotonic",
                side_effect=lambda: 7.0 if phone.frame.call_count >= 5 else 0.0,
            ),
        ):
            play(phone, lambda: phone.tap.called, Mock(), drag=drag)
        phone.tap.assert_called_once()
        self.assertEqual(phone.tap.call_args.args[0], (159, 500))
        self.assertTrue(drag.release.called)

    def test_cancel_during_verification(self):
        phone = Mock()
        phone.last.timestamp = 1.0
        phone.frame.return_value = battlefield()
        with patch.object(vision, "ready", return_value=True):
            self.assertEqual(
                play(phone, lambda: phone.frame.call_count >= 4, Mock(), drag=Mock()), 0
            )
        phone.send_input.assert_not_called()
        phone.tap.assert_not_called()

    def test_skills_shift_up_with_synergies(self):
        frame = (battlefield() * 0.3).astype(np.uint8)
        # Star particles can cross the left edge of the timer.
        frame[240:244, 708:712] = (11, 34, 44)
        captions = {136: "Level Up!", 172: "Pick one skill", 270: "Fire Rate"}
        with patch.object(
            vision.ocr, "read", side_effect=lambda f, box: captions.get(box[1], "")
        ):
            self.assertEqual(vision.skills(frame), ("Fire Rate",) * 3)

    def test_full_boss_bar_distinguishes_flight_from_level_up(self):
        flight = vision._small(battlefield(boss=True))
        flight[78:94, 40:301] = (77, 47, 255)
        flight[82:92, 116:203] = 255
        menu = (flight * 0.3).astype(np.uint8)
        names = ("Critical", "Fire Rate", "Frost Tips")
        with patch.object(
            vision.ocr, "read", side_effect=["Level Up!", "Pick one skill", *names]
        ):
            self.assertEqual(vision.skills(menu), names)
        self.assertIsNone(vision.observe(menu))
        self.assertFalse(vision.supplies(menu))
        arena = vision.observe(flight)
        assert arena
        self.assertEqual(arena.boss, "Lantern Demon")
        with patch.object(vision.ocr, "read") as read:
            self.assertIsNone(vision.skills(flight))
            read.assert_not_called()
        with patch.object(vision.ocr, "read", return_value=""):
            self.assertIsNone(vision.skills(menu))

    def test_full_boss_bar_rejects_missing_hud_and_isolated_red(self):
        for dim in (False, True):
            image = vision._small(battlefield(boss=True))
            image[78:94, 40:301] = (77, 47, 255)
            if dim:
                image = (image * 0.3).astype(np.uint8)
            for x, y in ((35, 50), (27, 55), (271, 59)):
                missing = image.copy()
                missing[y, x] = 0
                self.assertFalse(vision._hud(missing, dim=dim))
            for start, stop in ((40, 100), (240, 300)):
                wrong = image.copy()
                wrong[78:94, start:stop] = (120, 110, 150)
                self.assertFalse(vision._hud(wrong, dim=dim))

    def test_purple_shot(self):
        frame = battlefield()
        cv2.circle(frame, (800, 1200), 28, (255, 76, 173), -1)
        cv2.circle(frame, (800, 1200), 16, (255, 255, 255), -1)
        arena = vision.observe(frame)
        assert arena
        self.assertIn((200, 300), arena.shots)

    def test_move_out_of_boss_warning(self):
        frame = battlefield(boss=True)
        frame[300 * 4 : 640 * 4, 145 * 4 : 174 * 4] = (60, 46, 153)
        # Keep the gold cloud visible through the warning.
        frame[510 * 4 : 525 * 4, 144 * 4 : 174 * 4] = (64, 200, 248)
        field = vision.observe(frame)
        assert field
        self.assertTrue(field.warnings)
        move = steer(Arena((159, 500), warnings=field.warnings))
        assert move
        self.assertGreaterEqual(abs(move[0]), 24)

    def test_lantern_demon_is_a_target(self):
        frame = battlefield(boss=True)
        frame[200 * 4 : 295 * 4, 160 * 4 : 280 * 4] = (23, 35, 200)
        arena = vision.observe(frame)
        assert arena
        assert arena.boss_center
        x, y = arena.boss_center
        self.assertTrue(205 <= x <= 235 and 230 <= y <= 260)

    def test_crossing_and_lost_tracks(self):
        tracker = Tracker()
        first = tracker.update(((120, 480), (160, 480)), 1.0)
        tracker.update(((134, 480), (146, 480)), 1.05)
        last = tracker.update(((132, 480), (148, 480)), 1.10)
        self.assertEqual(last[1].id, first[0].id)
        self.assertGreater(last[1].vx, 200)
        self.assertEqual(len(tracker.update((), 1.15)), 2)
        self.assertFalse(tracker.update((), 1.3))

    def test_anticipates_horizontal_shot(self):
        tracker = Tracker()
        tracker.update(((70, 525),), 1)
        shots = tracker.update(((90, 525),), 1.1)
        move = steer(Arena((159, 525)), shots, now=1.1)
        assert move
        self.assertNotEqual(move[1], 0)

    def test_touch_lifecycle(self):
        from time import monotonic

        phone, send = Mock(), Mock()
        frame = Mock(timestamp=monotonic())
        phone._guard_input_frame.return_value = (Mock(), frame)
        drag = Drag(phone, send)
        self.assertTrue(drag.move((152, 500), (20, 5), lambda: False))
        self.assertTrue(drag.move((172, 505), (-5, 0), lambda: False))
        self.assertFalse(drag.move((167, 505), (5, 0), lambda: True))
        self.assertEqual(
            [c.args for c in send.call_args_list],
            [((152, 580), 512), ((170, 584), 512), ((165, 584), 512), ((165, 584), 0)],
        )
        frame.timestamp -= 1
        self.assertFalse(drag.move((167, 505), (5, 0), lambda: False))
        self.assertEqual(send.call_count, 4)

    def test_first_dodge_survives_a_flash_on_the_next_frame(self):
        from time import monotonic

        phone, send = Mock(), Mock()
        phone._guard_input_frame.return_value = (Mock(), Mock(timestamp=monotonic()))
        drag = Drag(phone, send)
        drag.move((108, 590), (24, 0), lambda: False)
        drag.release()
        self.assertEqual(
            [c.args for c in send.call_args_list],
            [((108, 580), 512), ((129, 580), 512), ((129, 580), 0)],
        )

    def test_cancel_after_down_prevents_first_move(self):
        from time import monotonic

        phone, send = Mock(), Mock()
        phone._guard_input_frame.return_value = (Mock(), Mock(timestamp=monotonic()))
        drag = Drag(phone, send)
        drag.move((108, 590), (24, 0), lambda: send.called)
        self.assertEqual(
            [c.args for c in send.call_args_list], [((108, 580), 512), ((108, 580), 0)]
        )

    def test_drag_does_not_accumulate_while_waiting_for_frame(self):
        from time import monotonic

        phone, send = Mock(), Mock()
        phone._guard_input_frame.return_value = (Mock(), Mock(timestamp=monotonic()))
        drag = Drag(phone, send)
        for _ in range(5):
            drag.move((64, 520), (-12, 0), lambda: False)
        self.assertEqual(send.call_count, 2)

    def test_hero_bar_clamped_against_left_edge(self):
        f = battlefield()
        f[450 * 4 :] = 0
        f[500 * 4 : 503 * 4, 4 * 4 : 31 * 4] = (94, 223, 94)
        f[544 * 4 : 560 * 4, : 35 * 4] = (64, 200, 248)
        arena = vision.observe(f)
        assert arena
        self.assertLess(arena.hero[0], 26)

    def test_training_suppresses_brief_bar_occlusion(self):
        import json
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from rogue_bot.adapters.storage.time_attack import TrainingLog

        with TemporaryDirectory() as root:
            with closing(TrainingLog(Path(root))) as log:
                frame = battlefield()
                for i, width in enumerate([33, 33, 33, 23, 33, 33, 33] + [30] * 20):
                    arena = Arena((159, 500), hp_width=width)
                    log.sample(frame, log.start + i * 0.05, arena, (), (), (0, 0), False)
                log.event("skill", name="Lightning Chain")
                log.event("result", time="1:21.2")
            summary = json.loads((log.directory / "summary.json").read_text())
            self.assertEqual(summary["damage_events"], 1)
            self.assertEqual(summary["frames"], 27)
            self.assertEqual(summary["result"], "1:21.2")
            self.assertEqual(summary["skills"], ["Lightning Chain"])
            self.assertEqual(summary["images"], len(list(log.directory.glob("*.jpg"))))

    def test_wait_for_skill_card_animation(self):
        frame = (battlefield() * 0.3).astype(np.uint8)
        with patch.object(
            vision.ocr, "read", side_effect=["Level Up!", "Pick one skill", "OB", "OB", "OB"]
        ):
            self.assertIsNone(vision.skills(frame))

    def test_build_choices(self):
        names = ("Peach Storm", "Max HP", "Lightning Chain")
        self.assertEqual(choose_skill(names, {}, 14), 1)
        self.assertEqual(choose_skill(names, {}, 32), 0)
        self.assertEqual(
            choose_skill(("Fire Rate", "Lightning Chain", "Attack"), {"Peach Missiles": 3}), 0
        )
        self.assertEqual(choose_skill(("Attack", "Second Wind", "Fire Rate")), 1)

    def test_avoid_repeated_xp_when_weapon_is_offered(self):
        skills = {"Max HP": 1, "Attack": 1, "XP Boost": 1}
        self.assertEqual(
            choose_skill(("XP Boost", "Staff Shot", "Monkey Clones"), skills, 33), 1
        )
        skills["Staff Shot"] = 1
        self.assertEqual(choose_skill(("XP Boost", "Staff Shot", "Attack"), skills, 14), 1)

    def test_release_on_focus_loss(self):
        phone, drag = Mock(), Mock()
        phone.frame.side_effect = [battlefield()] * 4 + [RuntimeError("foreground")]
        phone.last.timestamp = 1.0
        drag.move.return_value = True
        with (
            patch.object(vision, "ready", return_value=True),
            self.assertRaisesRegex(RuntimeError, "foreground"),
        ):
            play(phone, lambda: False, drag=drag)
        self.assertTrue(drag.move.called)
        self.assertEqual(drag.method_calls[-1][0], "release")

    def test_touch_rpc_lifts_after_lost_reply(self):
        from time import monotonic

        import grpc

        from rogue_bot.adapters.device.drag import drag_session
        from rogue_bot.application.device_errors import TransportInterrupted

        phone = Mock()
        phone._guard_input_frame.return_value = (Mock(), Mock(timestamp=monotonic()))
        with (
            patch("rogue_bot.adapters.device.drag.endpoint", return_value=(8554, "test")),
            patch("grpc.insecure_channel") as channel,
        ):
            rpc = channel.return_value.__enter__.return_value.unary_unary.return_value
            rpc.side_effect = [grpc.RpcError(), b""]
            with self.assertRaises(TransportInterrupted), drag_session(phone) as drag:
                drag.move((160, 500), (5, 0), lambda: False)
            contacts = [c.args[0].touches[0] for c in rpc.call_args_list]
            self.assertEqual(
                [(c.x, c.y, c.pressure) for c in contacts], [(640, 2320, 512), (640, 2320, 0)]
            )

    def test_held_touch_releases_even_on_stationary_stale_frame(self):
        from time import monotonic

        phone, send = Mock(), Mock()
        frame = Mock(timestamp=monotonic())
        phone._guard_input_frame.return_value = (Mock(), frame)
        drag = Drag(phone, send)
        drag.move((152, 500), (0, 0), lambda: False)
        frame.timestamp -= 1
        drag.move((152, 500), (0, 0), lambda: False)
        self.assertIsNone(drag.point)
        self.assertEqual(send.call_args.args[1], 0)

    def test_ignore_false_health_bar_above_flight_zone(self):
        image = battlefield()
        image[304 * 4 : 307 * 4, 170 * 4 : 174 * 4] = (74, 75, 255)
        image[350 * 4 : 370 * 4, 195 * 4 : 236 * 4] = (64, 200, 248)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.hero, (159, 500))

    def test_one_pixel_hp_bar_at_low_health(self):
        image = battlefield(low=True)
        image[465 * 4 : 468 * 4, 114 * 4 : 120 * 4] = 0
        self.assertIsNotNone(vision.observe(image))

    def test_return_from_bottom_edge_after_chest(self):
        image = battlefield()
        image[590 * 4 :] = image[440 * 4 : 543 * 4]
        image[440 * 4 : 590 * 4] = 0
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.hero, (159, 650))
        move = steer(arena)
        assert move
        self.assertLess(move[1], 0)

    def test_disappearing_hero_does_not_trigger_score_ocr(self):
        with patch.object(vision.ocr, "read") as read:
            self.assertIsNone(vision.result(battlefield()))
            read.assert_not_called()

    def test_skill_ranking_recovers_distinctive_ocr_error(self):
        self.assertEqual(choose_skill(("Fireworks", "Staff Shot", "Claud Orhe")), 2)

    def test_frost_dragon_body_and_header(self):
        image = battlefield(boss=True)
        image[81 * 4 : 91 * 4, 123 * 4 : 196 * 4] = 255
        image[185 * 4 : 330 * 4, 142 * 4 : 296 * 4] = (230, 145, 60)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.boss, "Frost Dragon")
        assert arena.boss_center
        self.assertLess(abs(arena.boss_center[0] - 219), 3)
        self.assertFalse(any(y < 100 for x, y in arena.enemies))

    def test_center_marker_corrects_partial_bar(self):
        image = battlefield()
        image[465 * 4 : 468 * 4, 113 * 4 : 118 * 4] = 0
        cv2.circle(image, (159 * 4, 500 * 4), 22, (245, 245, 245), -1)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.hero, (159, 500))

    def test_detect_touching_bullets(self):
        image = battlefield()
        for x in (185, 194, 203):
            cv2.circle(image, (4 * x, 4 * 412), 19, (110, 46, 255), -1)
            cv2.circle(image, (4 * x, 4 * 412), 11, (255, 255, 255), -1)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(sum(y == 412 for x, y in arena.shots), 3)

    def test_plans_dodge_and_return(self):
        from rogue_bot.domain.time_attack import Track, plan_path

        route = plan_path(Arena((159, 525)), (Track(1, (90, 525), 200, 0, 0, 2),), (), 0)
        self.assertEqual(len(route), 4)
        self.assertGreater(abs(route[0][1]), 0)
        self.assertEqual(sum(dy for _, dy in route), 0)

    def test_continuous_collision_between_endpoints(self):
        from rogue_bot.domain.time_attack import _risk

        crossing = [(159.0, 500.0, 0.0, 50.0, 11)]
        hits, danger = _risk(139, 525, 40, 0, crossing)
        self.assertEqual(hits, 1)
        self.assertGreater(danger, 20)
        self.assertEqual(_risk(139, 525, -20, 0, crossing), (0, 0))

    def test_dragon_strategy_aims_then_escapes_charge(self):
        far = steer(Arena((159, 525), boss="Frost Dragon", boss_center=(100, 220)))
        near = steer(Arena((159, 525), boss="Frost Dragon", boss_center=(145, 462)))
        assert far and near
        self.assertLess(far[0], 0)
        self.assertGreater(near[0], 0)

    def test_spare_safe_bat_then_finish_after_sustained_damage(self):
        from rogue_bot.domain.time_attack import Pacing, plan_path

        pace = Pacing()
        queen = Arena((159, 545), boss="Bat Queen", boss_center=(159, 230), hp_width=33)
        for _ in range(10):
            self.assertEqual(pace.update(queen), "stall")
        route = plan_path(queen, (), (), 0, tactic="stall")
        self.assertGreaterEqual(abs(sum(dx for dx, _ in route)), 60)
        hit = Arena((239, 545), boss="Bat Queen", boss_center=(159, 230), hp_width=21)
        for _ in range(6):
            self.assertEqual(pace.update(hit), "stall")
        for _ in range(18):
            pace.update(hit)
        self.assertEqual(pace.update(hit), "finish")
        self.assertLess(plan_path(hit, (), (), 0, tactic="finish")[0][0], 0)
        self.assertEqual(pace.update(Arena((159, 525))), "wave")
        self.assertEqual(pace.update(queen), "stall")

    def test_partial_hp_bar_at_boss_entrance_does_not_lock_finish(self):
        from rogue_bot.domain.time_attack import Pacing

        pace = Pacing()
        for width in [13, 13, 13, 20, 8, 33, 33] + [26] * 25:
            tactic = pace.update(Arena((159, 545), boss="Bat Queen", hp_width=width))
        self.assertEqual(tactic, "stall")

    def test_survival_avoids_stalling_in_volley_or_against_dragon(self):
        from rogue_bot.domain.time_attack import Pacing

        pace = Pacing()
        shots = tuple((x, 450) for x in range(100, 220, 10))
        field = Arena((159, 545), shots=shots, boss="Bat Queen", hp_width=33)
        self.assertEqual(pace.update(field), "evade")
        self.assertEqual(pace.update(Arena((159, 550), boss="Frost Dragon")), "finish")
        self.assertEqual(pace.update(Arena((159, 550), boss="Boss", hp_width=33)), "finish")
        self.assertEqual(pace.update(Arena((159, 550), boss="Bat Queen", hp_width=9)), "finish")

    def test_first_three_bosses_yield_to_one_incoming_shot(self):
        from rogue_bot.domain.time_attack import Pacing, Track, plan_path

        pace = Pacing()
        for boss in ("Bat Queen", "Thunder Owl King", "Lantern Demon"):
            with self.subTest(boss=boss):
                field = Arena((260, 545), boss=boss, boss_center=(180, 220), hp_width=33)
                self.assertEqual(pace.update(field), "stall")
                shots = (Track(1, (265, 510), 0, 220, 0, 2),)
                tactic = pace.update(field, shots, (), 0)
                self.assertEqual(tactic, "evade")
                path = plan_path(field, shots, (), 0, tactic=tactic)
                self.assertLess(path[0][0], 0)
                self.assertEqual(pace.update(field), "stall")

    def test_stall_cannot_spend_clearance_to_avoid_firing(self):
        from rogue_bot.domain.time_attack import Track, plan_path

        field = Arena((159, 545), boss="Bat Queen", boss_center=(105, 200), hp_width=33)
        shots = (Track(1, (192, 545), 0, 0, 0, 2),)
        path = plan_path(field, shots, (), 0, tactic="stall")
        x, y = field.hero
        for dx, dy in path:
            x, y = x + dx, y + dy
            self.assertGreaterEqual((192 - x) ** 2 + (545 - y) ** 2, 23**2)

    def test_escape_from_one_overlap_avoids_second_projectile(self):
        from rogue_bot.domain.time_attack import Track, plan_path

        # A telegraphed lane on the left makes a rightward escape tempting.
        warning = tuple((x, y) for x in range(100, 166, 10) for y in range(490, 605, 10))
        field = Arena((159, 545), boss="Thunder Owl King", warnings=warning)
        shots = (Track(1, (159, 545), 0, 0, 0, 2), Track(2, (173, 545), 0, 0, 0, 2))
        dx, dy = plan_path(field, shots, (), 0)[0]
        self.assertLessEqual(dx, 0)
        self.assertGreater(dx**2 + dy**2, 13**2)

    def test_auto_damage_after_third_chest_without_sacrificing_healing(self):
        offers = ("Fire Rate", "Lightning Chain", "Critical")
        self.assertEqual(choose_skill(offers, {}, 33, supplies_taken=0), 0)
        self.assertEqual(choose_skill(offers, {}, 14, supplies_taken=0), 1)
        self.assertEqual(choose_skill(offers, {}, 33, supplies_taken=3), 1)
        names = ("Peach Missiles", "Staff Shot", "Frost Crescent")
        for chests in range(3):
            self.assertEqual(choose_skill(names, supplies_taken=chests), 2)
        self.assertEqual(choose_skill(names, supplies_taken=3), 0)
        self.assertEqual(
            choose_skill(("Peach Missiles", "Max HP", "Attack"), supplies_taken=3), 1
        )

    def test_defence_and_control_before_damage(self):
        self.assertEqual(choose_skill(("Peach Clones", "Peach Missiles", "Cloud Orbs")), 2)
        self.assertEqual(choose_skill(("Attack", "Peach Missiles", "Frost Crescent")), 2)
        self.assertEqual(choose_skill(("Peach Storm", "Nimbus Shield", "Attack")), 1)
        self.assertEqual(choose_skill(("Attack", "Max HP", "Peach Clones"), {}, 32), 1)

    def test_owl_wings_survive_damage_flash(self):
        image = battlefield(boss=True)
        image[81 * 4 : 91 * 4, 109 * 4 : 210 * 4] = 255
        image[170 * 4 : 272 * 4, 75 * 4 : 200 * 4] = (130, 110, 91)
        image[170 * 4 : 272 * 4, 75 * 4 : 90 * 4] = (127, 208, 240)
        arena = vision.observe(image)
        assert arena
        self.assertEqual(arena.boss, "Thunder Owl King")
        self.assertIsNotNone(arena.boss_center)
