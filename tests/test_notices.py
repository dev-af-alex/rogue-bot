import unittest
from unittest.mock import Mock, patch

from rogue_bot.application.session import plan
from rogue_bot.domain.series import Series
from tests.support import make_session


class EventNoticeTest(unittest.TestCase):
    def test_returning_home_uses_wait_cadence_until_start_is_safe(self):
        import numpy as np

        from tests.support import Clock

        clock = Clock()
        run = make_session(self, clock=clock)
        run.series = Series(2, phase="returning", completed=1)
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        home = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV")
        run.recognize = Mock(side_effect=[home, home])

        def wait(point, waiting, idle):
            if not point:
                self.assertTrue(waiting)
                run.phone.tap.assert_not_called()
                clock.advance(4)
            else:
                self.assertFalse(waiting)
                (run.folder / "stop").touch()

        run.phone.wait_for_update.side_effect = wait
        with patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=home):
            run.play()
        self.assertEqual(run.recognize.call_count, 2)
        run.phone.tap.assert_called_once()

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
        import numpy as np

        run = make_session(self)
        run.phone.frame.return_value = np.zeros((2772, 1272, 3), dtype=np.uint8)
        run.clock = Mock(return_value=0)
        run.record = Mock()
        home = dict(screen="home", mode="adventure", chapter="2-100. Atlantis XXV")
        run.recognize = Mock(return_value=home)
        notice = dict(screen="notice", footer_y=637)
        with patch("rogue_bot.adapters.vision.verification.entry_screen", return_value=notice):
            run.step()
            run.clock.return_value = 2
            run.step()
            run.record.assert_called_with({"stale": home})
        run.verify_and_execute = Mock()
        run.clock.return_value = 2.2
        run.step()
        run.verify_and_execute.assert_not_called()
        run.phone.tap.assert_not_called()

    def test_rating_dialog_requires_title_and_cross_below_the_stars(self):
        self.check_titled_notice(444, (100, 288, 218, 320), "Please Rate Us!")

    def test_daily_login_requires_title_and_cross_below_the_calendar(self):
        self.check_titled_notice(560, (102, 122, 216, 150), "Daily Login")

    def check_titled_notice(self, y, title_box, title):
        import numpy as np

        from rogue_bot.adapters.vision import entry, verification

        image = np.zeros((2772, 1272, 3), dtype=np.uint8)
        image[4 * (y - 18) : 4 * (y + 18), 560:712] = (69, 38, 50)
        for dx in range(-9, 10):
            for sign in (-1, 1):
                image[4 * (y + sign * dx), 4 * (159 + dx)] = (195, 228, 255)
        labels = {title_box: title}
        series = Series(2, phase="returning", completed=1)
        with patch.object(entry, "read", lambda _, box, *args: labels.get(box, "")):
            view = entry.entry_screen(image, 82)
            self.assertEqual(view, {"screen": "notice", "footer_y": y})
            self.assertEqual(plan(view, series, set(), None), ("close_notice", (159, y)))
            self.assertFalse(verification.stale(image, view, (159, y), series, None))
            labels.clear()
            self.assertTrue(verification.stale(image, view, (159, y), series, None))
            labels[title_box] = title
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

    def test_bounty_season_requires_the_close_hint_at_its_footer(self):
        from rogue_bot.adapters.vision import entry, verification

        series = Series(2, phase="returning", completed=1)
        labels = {(92, 627, 226, 647): "Tap anywhere to close"}
        with patch.object(entry, "read", lambda _, box, *args: labels.get(box, "")):
            view = entry.entry_screen(None, 82)
            self.assertEqual(view, {"screen": "notice", "footer_y": 637})
            self.assertEqual(plan(view, series, set(), None), ("close_notice", (159, 637)))
            self.assertFalse(verification.stale(None, view, (159, 637), series, None))
            labels[(92, 627, 226, 647)] = "Go Now"
            self.assertTrue(verification.stale(None, view, (159, 637), series, None))

    def test_waits_until_dismiss_hint_is_visible(self):
        from rogue_bot.adapters.vision.entry import event_notice

        with patch(
            "rogue_bot.adapters.vision.entry.read",
            side_effect=["Go Now", "", "Album Ending Soon!"],
        ):
            self.assertEqual(event_notice(None)["screen"], "wait")
        with patch(
            "rogue_bot.adapters.vision.entry.read", side_effect=["Go Now", "", "Other", ""]
        ):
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
