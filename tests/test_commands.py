"""Automatic input contracts, without a device or capture session."""

import subprocess
import unittest
from unittest.mock import Mock, patch

from rogue_bot.adapters.device.capture import FrameBuffer
from rogue_bot.adapters.device.gestures import send_gesture
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage import journal
from rogue_bot.application.actions import (
    ActionVerifier,
    InputOutcomeUnknown,
    Rejected,
    Transition,
    Verified,
)
from rogue_bot.application.commands import (
    Cast,
    Hold,
    NotSent,
    RecordOnly,
    Reel,
    ScrollChapters,
    Sent,
    Tap,
    command_for,
)
from rogue_bot.application.context import GameContext
from rogue_bot.application.device_errors import InputNotStarted, TransportInterrupted
from rogue_bot.application.repetition import PreviousStep, Repeat, repeat_policy
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.decisions import Decision
from rogue_bot.domain.fishing import REEL
from rogue_bot.domain.series import Series
from tests.support import make_session, simulated_phone


class CommandTest(unittest.TestCase):
    def test_verification_without_an_activity_rejects_before_capture(self):
        phone = Mock()
        result = ActionVerifier(GameContext()).verify(
            phone, None, {"screen": "camp"}, (150, 500)
        )
        self.assertEqual(result, Rejected("activity"))
        phone.frame.assert_not_called()

    def test_cannot_execute_without_a_frame(self):
        run = make_session(self)
        with self.assertRaisesRegex(RuntimeError, "observation"):
            run.verify_and_execute({"screen": "camp"}, "camp", (150, 500))
        run.phone.tap.assert_not_called()
        run.phone.frame.assert_not_called()

    def test_campaign_animation_requires_a_campaign(self):
        game = GameContext(activity=Series(None, mode="fishing"))
        with self.assertRaisesRegex(ValueError, "campaign"):
            ActionVerifier(game).animation_wait(
                None,
                {"screen": "skills"},
                capture="grpc",
                previous=None,
                clock=lambda: 0,
                last_action=0,
            )

    def test_only_explicit_non_taps_allow_missing_coordinates(self):
        campaign = Series(1)
        for action in ("done", "patrol_reset"):
            self.assertEqual(command_for(Decision(action, None), campaign), RecordOnly(action))
        for action in ("earlier", "later"):
            self.assertEqual(
                command_for(Decision(action, None), campaign), ScrollChapters(action)
            )
        for action in ("camp", "roll", "cast", "reel", None):
            with self.subTest(action=action), self.assertRaises(ValueError):
                command_for(Decision(action, None), campaign)

    def test_hold_and_named_skill_are_distinct_gestures(self):
        campaign = Series(1)
        point = (150, 500)
        hold = command_for(Decision("roll", point), campaign)
        if not isinstance(hold, Hold):
            self.fail(f"Expected a hold, got {hold!r}")
        self.assertEqual(hold, Hold(point, 1250))
        phone = simulated_phone()
        stop = Mock(return_value=False)
        self.assertEqual(send_gesture(phone, hold, stop), Sent())
        phone.hold.assert_called_once_with(point, 1250, cancelled=stop)
        self.assertEqual(command_for(Decision("Cleave", point), campaign), Tap("Cleave", point))

    def test_cast_deadline_comes_only_from_the_checked_frame(self):
        series = Series(None, mode="fishing", phase="aiming")
        verifier = ActionVerifier(GameContext(activity=series))
        phone = Mock()
        phone.last = Mock(generation=1, timestamp=1.0)
        frames = iter([Mock(generation=1, timestamp=1.1), Mock(generation=2, timestamp=1.2)])

        def read():
            phone.last = next(frames)

        phone.frame.side_effect = read
        view = {"screen": "aim"}
        decision = Decision("cast", REEL)
        with patch(
            "rogue_bot.adapters.vision.verification.verified_cast_delay", return_value=0.2
        ):
            first = verifier.verify(phone, None, view, REEL)
            second = verifier.verify(phone, None, view, REEL)
        if not isinstance(first, Verified):
            self.fail(f"Expected a verified cast, got {first!r}")
        self.assertEqual(first, Verified(cast_at=1.3))
        self.assertEqual(second, Rejected("generation"))
        self.assertEqual(command_for(decision, series, first.cast_at), Cast(REEL, 1.3))
        with self.assertRaises(ValueError):
            command_for(decision, series)

    def test_no_samples_after_touch_is_still_sent(self):
        phone = Mock()
        phone.reel.return_value = []
        self.assertEqual(send_gesture(phone, Reel(REEL, {}), lambda: False), Sent())
        phone.reel.return_value = None
        self.assertIs(send_gesture(phone, Reel(REEL, {}), lambda: False), NotSent.CANCELLED)

    def test_reel_results_do_not_modify_the_recognized_view(self):
        view = {"screen": "tension", "hold_ms": 400}
        receipt = Sent(((1.0, "red", 20), (1.1, "green", 24)))
        recorded = receipt.observation(view)
        self.assertEqual(recorded["hold_ms"], 100)
        self.assertEqual(recorded["samples"], [(0.0, "red", 20), (0.1, "green", 24)])
        self.assertEqual(view, {"screen": "tension", "hold_ms": 400})


class VerificationTest(unittest.TestCase):
    def test_stream_reset_between_frames_invalidates_an_unchanged_target(self):
        verifier = ActionVerifier(GameContext(activity=Series(1)))
        for mode in ("scrcpy", "grpc", "grpc-rgb"):
            for reset in (True, False):
                phone = Phone.__new__(Phone)
                phone.mode = mode
                phone.verify = Mock()
                phone.after_input = 0
                frames = FrameBuffer(mode)
                phone.source = Mock(frames=frames)
                frames.publish("same", 1.0)
                phone.last = frames.latest
                if reset:
                    frames.reset()
                frames.publish("same", 1.1)
                with (
                    self.subTest(mode=mode, reset=reset),
                    patch("time.monotonic", return_value=1.05),
                    patch(
                        "rogue_bot.adapters.vision.verification.rejection", return_value=None
                    ) as check,
                ):
                    result = verifier.verify(phone, None, {"screen": "camp"}, (215, 555))
                    self.assertEqual(result, Rejected("generation") if reset else Verified())
                    self.assertEqual(check.call_count, int(not reset))
                    phone.verify.assert_called_once()

    def test_adb_screenshots_have_no_stream_metadata(self):
        verifier = ActionVerifier(GameContext(activity=Series(1)))
        phone = Mock(spec=["mode", "frame"], mode="adb")
        with patch(
            "rogue_bot.adapters.vision.verification.rejection", return_value=None
        ) as check:
            self.assertEqual(
                verifier.verify(phone, None, {"screen": "camp"}, (215, 555)), Verified()
            )
        phone.frame.assert_called_once()
        check.assert_called_once()

    def test_screenshot_alone_cannot_authorize_cast(self):
        verifier = ActionVerifier(
            GameContext(activity=Series(None, mode="fishing", phase="aiming"))
        )
        phone = Mock(spec=["mode", "frame"], mode="adb")
        self.assertEqual(
            verifier.verify(phone, None, {"screen": "aim"}, REEL), Rejected("generation")
        )
        phone.frame.assert_called_once()


class InputBoundaryTest(unittest.TestCase):
    def simulated_run(self):
        run = make_session(self)
        phone = run.phone = Phone.__new__(Phone)
        phone.mode = "grpc"
        phone.executable = "adb"
        phone.serial = "test"
        phone.verify = Mock()
        phone.adb = Mock()
        phone.source = Mock()
        phone.last = Mock(generation=1)
        return run

    def test_failed_focus_check_or_missing_stream_does_not_leave_an_intent(self):
        for command in (
            Tap("camp", (215, 555)),
            Hold(REEL, 1250),
            ScrollChapters("earlier"),
            Cast(REEL, 0),
            Reel(REEL, {}),
        ):
            for failure in (
                TransportInterrupted(Message("foreground")),
                subprocess.TimeoutExpired("adb", 1),
                None,
            ):
                run = self.simulated_run()
                phone = run.phone
                phone.verify.side_effect = failure
                if failure is None:
                    phone.source = None
                with (
                    self.subTest(command=command, failure=failure),
                    patch("subprocess.Popen") as start,
                ):
                    with self.assertRaises(InputNotStarted) as error:
                        run.executor.send("first.png", command)
                    phone.adb.assert_not_called()
                    start.assert_not_called()
                    self.assertFalse(journal.input_pending(run.db))
                    self.assertFalse(journal.has_history(run.db))
                    self.assertIs(error.exception.__cause__, failure)

    def test_transport_interruption_after_dispatch_still_blocks_retry(self):
        run = self.simulated_run()
        run.phone.adb.side_effect = TransportInterrupted("disconnected")
        with self.assertRaises(InputOutcomeUnknown) as error:
            run.executor.send("first.png", Tap("home", (1, 2)))
        self.assertIs(error.exception.__cause__, run.phone.adb.side_effect)
        run.phone.adb.assert_called_once()
        self.assertTrue(journal.input_pending(run.db))

    def test_only_a_boolean_receipt_can_confirm_a_tap(self):
        for receipt in (None, 0, 1, "sent", Mock()):
            run = make_session(self)
            run.phone.tap.return_value = receipt
            with self.subTest(receipt=receipt):
                with self.assertRaises(InputOutcomeUnknown):
                    run.executor.send("first.png", Tap("home", (1, 2)))
                self.assertTrue(journal.input_pending(run.db))


class RepeatTest(unittest.TestCase):
    def test_ready_can_repeat_once_with_the_same_listing_and_energy(self):
        series = Series(1, mode="elite", selected=True)
        view = {"screen": "challenge", "level": 82, "energy": 15}
        previous = PreviousStep("ready", None, view)
        for attempts, energy, expected in (
            (1, 15, Repeat.PROCEED),
            (2, 15, Repeat.STOP),
            (1, 0, Repeat.STOP),
        ):
            with self.subTest(attempts=attempts, energy=energy):
                self.assertIs(
                    repeat_policy(
                        "ready",
                        Transition.UNCHANGED,
                        previous,
                        dict(view, energy=energy),
                        series,
                        attempts,
                    ),
                    expected,
                )

    def test_unchanged_purchase_requires_a_separate_check_before_exit(self):
        run = make_session(self)
        run.series.phase = "playing"
        run.clock = lambda: 5
        view = {"screen": "shop", "skills": ["", "", ""], "stat": "HP"}
        run.previous = PreviousStep("stat", None, view)
        run.path = run.folder / "shop.png"
        run.record = Mock()
        with (
            patch.object(run.verifier, "transition", return_value=Transition.UNCHANGED),
            patch.object(
                run.verifier, "verify", side_effect=[Verified(), Rejected("button")]
            ) as verify,
        ):
            run.verify_and_execute(view, "stat", (178, 283))
        self.assertEqual(
            [call.args[-1] for call in verify.call_args_list], [(178, 283), (79, 654)]
        )
        run.phone.tap.assert_not_called()
        run.record.assert_called_once_with({"stale": view})
