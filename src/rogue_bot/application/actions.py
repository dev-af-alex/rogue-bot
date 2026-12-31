"""Check the latest frame and serialize cancellable gestures with input receipts."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rogue_bot.adapters.vision import miner, verification
from rogue_bot.application.commands import Gesture, NotSent, Sent, Wait
from rogue_bot.application.context import GameContext
from rogue_bot.application.device_errors import InputNotStarted
from rogue_bot.application.repetition import PreviousStep, Transition, same_screen
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.series import CampaignActivity


@dataclass(frozen=True)
class Verified:
    cast_at: float | None = None


@dataclass(frozen=True)
class Rejected:
    reason: str


@dataclass
class ActionVerifier:
    game: GameContext
    dialog_seen: tuple[dict, float] | None = None

    def verify(self, phone, snapshot, view, point) -> Verified | Rejected:
        activity = self.game.activity
        if activity is None:
            return Rejected("activity")
        streaming = phone.mode != "adb"
        first = phone.last if streaming else None
        latest = phone.frame()
        current = phone.last if streaming else None
        cast = activity.mode == "fishing" and view["screen"] == "aim"
        if streaming or cast:
            if first is None or current is None or first.generation != current.generation:
                return Rejected("generation")
            if cast:
                return self._verify_cast(latest, view, first, current, phone.cast_latency)
        reason = verification.rejection(
            latest,
            view,
            point,
            activity,
            snapshot,
            profile=self.game.device.profile,
        )
        return Rejected(reason) if reason else Verified()

    @staticmethod
    def _verify_cast(latest, view, first, current, latency):
        if latency is None:
            raise RuntimeError(Message("cast_latency"))
        delay = verification.verified_cast_delay(
            latest, view, current.timestamp - first.timestamp, latency
        )
        if delay is None:
            return Rejected("aim")
        return Verified(cast_at=current.timestamp + delay)

    def _campaign_encounter(self):
        activity = self.game.activity
        if not isinstance(activity, CampaignActivity):
            raise ValueError("A campaign is required for this animation")
        return activity.attempt.encounter

    def animation_wait(
        self, frame, view, *, capture, previous, clock, last_action
    ) -> Wait | None:
        screen = view["screen"]
        if screen == "speed" and previous and previous.action == "speed":
            # The battle keeps moving even if the speed control did not respond.
            if clock() - last_action < 0.6:
                return Wait("transition")
            if view["multiplier"] <= previous.view["multiplier"]:
                raise RuntimeError(Message("no_transition", action="speed"))
        # NEXT and Continue appear before the dialog accepts taps.
        if screen in {
            "power_next",
            "modifiers",
            "dive_modifiers",
            "dive_skills",
        } and capture in ("grpc", "grpc-rgb"):
            now = clock()
            if self.dialog_seen is None or self.dialog_seen[0] != view:
                self.dialog_seen = view, now
            if now - self.dialog_seen[1] < 0.6:
                return Wait("transition")
        self.dialog_seen = None
        # On the emulator the names become legible before cards accept taps.
        if screen == "skills" and capture in ("grpc", "grpc-rgb"):
            if not self._campaign_encounter().selection.accepting_input(view, clock()):
                return Wait("dealing")
        if screen == "miner" and previous:
            if self._miner_animation(frame, view, previous, clock() - last_action):
                return Wait("miner animation")
        if screen == "revive" and previous and previous.view == view:
            return Wait("revive animation")
        if screen == "dice" and previous:
            if (
                previous.action in {"throw", "stand"}
                and previous.view.get("points") == view["points"]
            ):
                return Wait("dice animation")
        return None

    def _miner_animation(self, frame, view, previous: PreviousStep, age):
        if previous.action == "dismiss":
            return age < 1.4
        if previous.action != "dig":
            return False
        event = self._campaign_encounter()
        if not event.miner:
            # Restore only the last confirmed dig, never a board from before a pause.
            event.confirmed(previous.view, previous.action)
        state = event.miner
        if not state:
            return False
        board = (
            miner.scan(frame, layout_of(view))[0]
            if state.needs_scan(view["picks"], age)
            else None
        )
        return state.reveal_pending(age, board)

    @staticmethod
    def transition(previous, snapshot, view, action, point, age):
        if not previous or action == "reel":
            return Transition.READY
        old_action, old_snapshot, old_view = previous
        same = old_action == action and same_screen(old_view, view)
        if same and not verification.shop_progress(
            old_snapshot, snapshot, action, view.get("shifted")
        ):
            if age < 1.5:
                return Transition.WAIT
            if (
                point
                and not verification.changed(snapshot, old_snapshot)
                and not verification.button_changed(snapshot, old_snapshot, point)
            ):
                return Transition.UNCHANGED
        return Transition.READY


class InputJournal(Protocol):
    def begin_input(self, frame: str, action: str) -> None: ...
    def cancel_input(self, frame: str) -> None: ...


class InputOutcomeUnknown(RuntimeError):
    """The device may have received this command. Never retry it automatically."""


@dataclass(frozen=True)
class ActionExecutor:
    folder: Path
    journal: InputJournal
    dispatch: Callable[[Gesture, Callable[[], bool]], Sent | NotSent]

    def cancelled(self):
        return any((self.folder / flag).exists() for flag in ("pause", "stop"))

    def send(self, frame_name: str, command: Gesture) -> Sent | NotSent:
        self.journal.begin_input(frame_name, command.action)
        if self.cancelled():
            result = NotSent.CANCELLED
        else:
            try:
                result = self.dispatch(command, self.cancelled)
            except InputNotStarted:
                self.journal.cancel_input(frame_name)
                raise
            except Exception as exc:
                raise InputOutcomeUnknown(Message("input_unknown")) from exc
        # The receipt stays open until the step transaction, even for an empty reel.
        if isinstance(result, NotSent):
            self.journal.cancel_input(frame_name)
        elif not isinstance(result, Sent):
            raise InputOutcomeUnknown(Message("input_unknown"))
        return result
