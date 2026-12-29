import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.adapters.device import managed
from rogue_bot.adapters.vision import entry, verification
from rogue_bot.application.autonomy import Autonomy, PreparationCancelled
from rogue_bot.domain.navigation import Navigator
from rogue_bot.domain.series import Series


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.phone = Mock(serial=managed.SERIAL, mode="grpc")
        self.device = Mock(game_screen_timeout=managed.BaseAVD.game_screen_timeout)
        self.report = Mock()
        self.cancel = False
        self.bot = Autonomy(self.device, lambda: self.cancel, self.report)
        self.dialog = np.zeros((2772, 1272, 3), np.uint8)
        self.dialog[375 * 4, [110 * 4, 208 * 4]] = (59, 224, 192)
        self.home = np.zeros_like(self.dialog)
        self.labels = {(100, 238, 218, 263): "New Update", (110, 360, 208, 388): "UPDATE"}
        self.enterContext(patch.object(entry, "read", self.read))
        self.enterContext(patch("rogue_bot.application.autonomy.time.sleep"))
        self.menu = self.enterContext(
            patch(
                "rogue_bot.application.autonomy.entry_screen",
                side_effect=lambda frame, level: (
                    {"screen": "home"} if frame is self.home else None
                ),
            )
        )

    def read(self, frame, box, *args):
        return self.labels.get(box, "")

    def prepare(self, *frames):
        self.phone.frame.side_effect = frames
        self.bot.prepare(self.phone, 82, playing=False, allow_update=True)

    def test_update_then_require_fresh_menu(self):
        self.prepare(self.dialog, self.dialog, self.home)
        self.phone.tap.assert_called_once_with((159, 375), False, cancelled=self.bot.cancelled)
        self.device.install_update.assert_called_once_with(
            self.device.game_version.return_value, self.bot.cancelled
        )
        self.assertIs(self.menu.call_args.args[0], self.home)

    def test_no_tap_on_changed_or_incomplete_prompt(self):
        self.prepare(self.dialog, self.home, self.home)
        for text in ("Buy", "Update 99", "Play"):
            self.labels[110, 360, 208, 388] = text
            self.prepare(self.dialog, self.home)
        self.phone.tap.assert_not_called()
        self.device.install_update.assert_not_called()

    def test_cancel_before_tap(self):
        def frame():
            if self.phone.frame.call_count == 2:
                self.cancel = True
            return self.dialog

        self.phone.frame.side_effect = frame
        with self.assertRaises(PreparationCancelled):
            self.bot.prepare(self.phone, 82, playing=False, allow_update=True)
        self.phone.tap.assert_not_called()
        self.device.install_update.assert_not_called()

    def test_no_second_attempt_when_prompt_returns(self):
        with self.assertRaises(RuntimeError):
            self.prepare(self.dialog, self.dialog, self.dialog)
        self.phone.tap.assert_called_once()
        self.device.install_update.assert_called_once()

    def test_news_carousel_needs_dots_and_dismiss_text_on_both_frames(self):
        image = self.home
        self.labels[110, 655, 208, 674] = "Tap to continue"
        self.assertIsNone(entry.entry_screen(image, 82))
        image[550 * 4, [145 * 4, 159 * 4, 173 * 4]] = (170, 134, 135)
        view = entry.entry_screen(image, 82)
        self.assertEqual(view["screen"], "notice")
        series = Series(1)
        self.assertEqual(Navigator(series).next_step(view), ("close_notice", (159, 665)))
        self.labels.clear()
        self.assertTrue(verification.stale(image, view, (159, 665), series, None))

    def test_no_store_transition_on_join_or_resume(self):
        for playing in (True, False):
            self.phone.frame.return_value = self.dialog
            with self.assertRaises(RuntimeError):
                self.bot.prepare(self.phone, 82, playing=playing)
        self.phone.tap.assert_not_called()
        self.device.game_version.assert_not_called()

    def test_uncertain_tap_does_not_trigger_recovery(self):
        import subprocess

        self.phone.tap.side_effect = subprocess.TimeoutExpired("adb", 1)
        with self.assertRaises(RuntimeError):
            self.prepare(self.dialog, self.dialog)
        self.device.ensure.assert_not_called()
        self.phone.tap.assert_called_once()

    def test_preparing_a_new_series_waits_for_update_before_creating_run(self):
        from rogue_bot.application.controller import create_run
        from rogue_bot.bootstrap.config import Options

        self.phone.frame.side_effect = [self.dialog, self.dialog, self.home]
        with patch("rogue_bot.application.controller.Run") as run:
            self.device.install_update.side_effect = lambda *_: run.assert_not_called()
            create_run(
                None, Options(mode="elite"), self.phone, Mock(), resume=False, autonomy=self.bot
            )
        self.device.install_update.assert_called_once()
        run.assert_called_once()

    def test_view_stays_read_only_until_check_finishes(self):
        from rogue_bot.application.controller import Controller, SessionConflict

        root = Path(self.enterContext(TemporaryDirectory()))
        control = Controller(root, device=self.device)
        control.device_action = "updating"
        view = Mock(manual=False)
        control.attach(view)
        with self.assertRaises(SessionConflict):
            control.handover(view.token, True)
        view.enable.assert_not_called()
        control.device_action = None
        control.handover(view.token, True)
        view.enable.assert_called_once_with(False)

    def test_device_only_launch_checks_for_updates_without_a_run(self):
        from rogue_bot.application.controller import Controller

        root = Path(self.enterContext(TemporaryDirectory()))
        control = Controller(root, device=self.device)
        self.phone.frame.side_effect = [self.dialog, self.dialog, self.home]

        def installing(version, cancelled):
            self.assertEqual(control.device_action, "updating")
            control.stop()
            self.assertTrue(cancelled())

        self.device.install_update.side_effect = installing
        with (
            patch("rogue_bot.application.controller.lock_phone"),
            patch("rogue_bot.application.controller.Phone", return_value=self.phone),
            patch("rogue_bot.application.controller.Run") as run,
        ):
            control._device_worker("start")
        self.device.install_update.assert_called_once()
        run.assert_not_called()
        self.phone.close.assert_called_once()
        self.assertIsNone(control.device_action)
        self.assertIsNone(control.device_error)


SHEET = "com.android.vending/com.google.android.finsky.transparentmainactivity.TransparentMainActivityPrivate"
SHEET_RECORD = (
    f"* Hist  #1: ActivityRecord{{123 u0 {SHEET} t13}}\n"
    "launchedFromPackage=com.android.vending userId=0\n"
    "Intent { act=com.google.android.finsky.launchInStoreBottomSheetDetailsPage (has extras) }\n"
    "* Hist  #0: ActivityRecord{456 u0 com.android.vending/com.google.android.finsky.activities.MainActivity t13}\n"
    "launchedFromPackage=com.pockethaven.roguelegend userId=0\n"
    "Intent { dat=https://play.google.com/store/apps/details?id=com.pockethaven.roguelegend }"
)

STORE_UI = """<hierarchy>
<node package="com.android.vending" text="PocketHaven"/>
<node package="com.android.vending" text="Rogue Legend - Roguelike RPG"/>
<node package="com.android.vending" text="Uninstall"/>
<node package="com.android.vending" clickable="true" enabled="true" bounds="[654,907][1200,1051]">
  <node content-desc="Update"><node text="Update"/></node>
  <node class="android.widget.Button"/>
</node></hierarchy>UI hierchary dumped to: /dev/tty"""

NOTIFICATIONS = """<hierarchy>
<node package="com.google.android.permissioncontroller"
      resource-id="com.android.permissioncontroller:id/permission_message"
      text="Allow Rogue Legend to send you notifications?"/>
<node package="com.google.android.permissioncontroller"
      resource-id="com.android.permissioncontroller:id/permission_deny_and_dont_ask_again_button"
      enabled="true" clickable="true" bounds="[152,1670][1120,1814]"/>
</hierarchy>"""


class StoreTest(unittest.TestCase):
    def setUp(self):
        from rogue_bot.adapters.device import play_store

        self.avd = managed.ManagedAVD()
        self.window = f"Window{{123 u0 {play_store.PLAY}}}"
        self.ui = STORE_UI
        self.record = (
            f"* Hist  #0: ActivityRecord{{12 u0 {play_store.PLAY} t37}}\n"
            f"Intent {{ dat=https://play.google.com/store/apps/details?id={play_store.PACKAGE} }}"
        )
        self.inputs = []
        self.version = 17063
        self.adb = self.enterContext(patch.object(self.avd, "adb", side_effect=self.command))
        self.launch = self.enterContext(patch.object(self.avd, "launch_game"))
        self.sleep = self.enterContext(patch.object(play_store.time, "sleep"))
        self.enterContext(patch.object(play_store.time, "monotonic", side_effect=range(1000)))

    def command(self, *args, **kwargs):
        match args:
            case ("emu", "avd", "name"):
                return managed.AVD
            case ("shell", "dumpsys window | grep mCurrentFocus"):
                return self.window
            case ("shell", "dumpsys activity activities"):
                return self.record
            case ("exec-out", "uiautomator", "dump", "/dev/tty"):
                return self.ui
            case ("shell", "input", "tap", x, y):
                self.inputs.append((x, y))
            case ("shell", "dumpsys", "package", "com.pockethaven.roguelegend"):
                return f"versionCode={self.version} minSdk=32\ninstallerPackageName=com.android.vending"
            case _:
                self.fail(args)

    def test_wait_for_new_package_before_reopening(self):
        def advance(seconds):
            if seconds == 1:
                self.launch.assert_not_called()
                self.version += 1

        self.sleep.side_effect = advance
        with patch.object(self.avd, "ensure") as ensure:
            self.avd.install_update(self.avd.game_version(), lambda: False)
        self.assertEqual(self.inputs, [("927", "979")])
        self.launch.assert_called_once()
        ensure.assert_called_once()

    def test_update_from_play_details_sheet(self):
        self.window = f"Window{{123 u0 {SHEET}}}"
        self.record = SHEET_RECORD
        self.ui = STORE_UI.replace("[654,907][1200,1051]", "[654,1141][1200,1285]")
        with patch.object(self.avd, "ensure"):
            self.avd.install_update(17062, lambda: False)
        self.assertEqual(self.inputs, [("927", "1213")])
        self.launch.assert_called_once()

    def test_only_play_can_transition_to_the_details_sheet(self):
        from rogue_bot.adapters.device import play_store

        sheet = f"Window{{123 u0 {SHEET}}}"
        self.assertTrue(play_store.opens_details_sheet(play_store.PLAY, sheet))
        for activity, window in (
            (play_store.GRANT, sheet),
            (SHEET, sheet),
            (SHEET, self.window),
            (play_store.PLAY, sheet.replace("Private", "Other")),
        ):
            with self.subTest(activity=activity, window=window):
                self.assertFalse(play_store.opens_details_sheet(activity, window))

    def test_sheet_opening_during_confirmation_needs_two_new_readings(self):
        readings = []

        def transition(*args, **kwargs):
            if args[0] == "exec-out":
                readings.append(self.window)
                if len(readings) == 2:
                    self.window = f"Window{{123 u0 {SHEET}}}"
                    self.record = SHEET_RECORD
            return self.command(*args, **kwargs)

        self.adb.side_effect = transition
        with patch.object(self.avd, "ensure"):
            self.avd.install_update(17062, lambda: False)
        self.assertEqual(len(readings), 4)
        self.assertEqual(self.inputs, [("927", "979")])

    def test_sheet_requires_immediate_game_listing_in_same_task(self):
        self.window = f"Window{{123 u0 {SHEET}}}"
        history = self.record
        for old, new in (
            ("t13", "t99"),
            ("id=com.pockethaven.roguelegend", "id=other"),
            ("launchInStoreBottomSheetDetailsPage", "purchase"),
            ("launchedFromPackage=com.android.vending", "launchedFromPackage=other"),
            ("launchedFromPackage=com.pockethaven.roguelegend", "launchedFromPackage=other"),
        ):
            self.record = SHEET_RECORD.replace(old, new, 1) + history
            with self.subTest(old=old), self.assertRaises(RuntimeError):
                self.avd.install_update(17062, lambda: False)
            self.assertFalse(self.inputs)

    def test_wrong_listing_in_foreground_even_with_correct_page_in_history(self):
        self.record = self.record.replace("roguelegend", "other") + self.record
        with self.assertRaises(RuntimeError):
            self.avd.install_update(17063, lambda: False)
        self.assertFalse(self.inputs)

    def test_changed_window_cancels_store_tap(self):
        def switch(seconds):
            self.window = "Window{123 u0 other/Activity}"

        self.sleep.side_effect = switch
        with self.assertRaises(RuntimeError):
            self.avd.install_update(17063, lambda: False)
        self.assertFalse(self.inputs)

    def test_device_replaced_while_store_page_is_open(self):
        with (
            patch.object(self.avd, "matches_avd", side_effect=[True, False]),
            self.assertRaises(RuntimeError),
        ):
            self.avd.install_update(17063, lambda: False)
        self.assertFalse(self.inputs)

    def test_cancel_before_store_tap(self):
        stopped = False

        def stop(seconds):
            nonlocal stopped
            stopped = True

        self.sleep.side_effect = stop
        self.avd.install_update(17063, lambda: stopped)
        self.assertFalse(self.inputs)
        self.launch.assert_not_called()

    def test_changed_button_or_missing_page_never_gets_a_tap(self):
        for ui in (
            "broken",
            STORE_UI.replace("Update", "Play"),
            STORE_UI.replace("PocketHaven", "Other"),
            STORE_UI.replace('enabled="true"', 'enabled="false"'),
        ):
            self.ui = STORE_UI
            self.sleep.side_effect = lambda _: setattr(self, "ui", ui)
            with self.assertRaises(RuntimeError):
                self.avd.install_update(17063, lambda: False)
        self.assertFalse(self.inputs)

    def test_five_minutes_of_installation_only_tap_once(self):
        from rogue_bot.adapters.device import play_store
        from tests.support import Clock

        clock = Clock()
        self.sleep.side_effect = clock.advance
        with (
            patch.object(play_store.time, "monotonic", clock),
            patch.object(self.avd, "game_version", wraps=self.avd.game_version) as version,
            self.assertRaises(RuntimeError),
        ):
            self.avd.install_update(17063, lambda: False)
        self.assertEqual(version.call_count, 300)
        self.assertEqual(self.inputs, [("927", "979")])
        self.launch.assert_not_called()

    def test_timeout_and_stop_never_replay_or_relaunch(self):
        with self.assertRaises(RuntimeError):
            self.avd.install_update(17063, lambda: False)
        self.assertEqual(self.inputs, [("927", "979")])
        self.inputs.clear()
        self.avd.install_update(17063, lambda: bool(self.inputs))
        self.assertEqual(self.inputs, [("927", "979")])
        self.launch.assert_not_called()

    def test_permission_dialog_must_be_for_game_notifications(self):
        from rogue_bot.adapters.device import play_store

        self.window = f"Window{{123 u0 {play_store.GRANT}}}"
        self.record = (
            f"* Hist  #1: ActivityRecord{{12 u0 {play_store.GRANT} t36}}\n"
            f"launchedFromPackage={play_store.PACKAGE} userId=0"
        )
        with patch.object(
            self.avd, "inspect", side_effect=["permission", "permission", "game"]
        ):
            self.ui = NOTIFICATIONS.replace("send you notifications", "record audio")
            with self.assertRaises(RuntimeError):
                self.avd.ensure(lambda: False)
            self.assertFalse(self.inputs)
            self.ui = NOTIFICATIONS
            self.avd.ensure(lambda: False)
        self.assertEqual(self.inputs, [("636", "1742")])
