"""Check the latest frame and serialize cancellable gestures with input receipts."""

from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from sqlite3 import Connection

from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.vision import fishing, miner, verification
from rogue_bot.application.context import GameContext
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.modes import SCROLL
from rogue_bot.domain.observations import CampaignObservation, ShopObservation


class Transition(Enum):
    READY = auto()
    WAIT = auto()
    UNCHANGED = auto()


def same_screen(before, after):
    if before.get("screen") in {"home", "challenge"}:
        # A flickering optional counter does not prove that the tap took effect.
        return CampaignObservation.from_view(before) == CampaignObservation.from_view(after)
    if before.get("screen") == after.get("screen") == "shop":
        old = ShopObservation.from_view(before)
        new = ShopObservation.from_view(after)
        if old.balance_label is None or new.balance_label is None:
            return old.same_offer(new)
    return before == after


@dataclass
class ActionVerifier:
    game: GameContext
    cast_at: float | None = None
    dialog_seen: tuple[str, float] | None = None

    def stale(self, phone, snapshot, view, point, *, metrics=None):
        self.cast_at = None
        if self.game.activity.mode == "fishing" and view["screen"] == "aim":
            first = phone.last
            latest = phone.frame()
            current = phone.last
            if first.generation != current.generation:
                return True
            delay = verification.verified_cast_delay(
                latest, view, current.timestamp - first.timestamp
            )
            if delay is None:
                return True
            self.cast_at = current.timestamp + delay
            return False
        return verification.stale(
            phone.frame(),
            view,
            point,
            self.game.activity,
            snapshot,
            profile=self.game.device.profile,
            metrics=metrics,
        )

    def animation_wait(self, frame, view, *, capture, previous, clock, last_action):
        screen = view["screen"]
        if screen == "speed" and previous and previous[0] == "speed":
            # The battle keeps moving even if the speed control did not respond.
            if clock() - last_action < 0.6:
                return "transition"
            if view["multiplier"] <= previous[2]["multiplier"]:
                raise RuntimeError(Message("no_transition", action="speed"))
        # NEXT and Continue appear before the dialog accepts taps.
        if screen in {"power_next", "modifiers"} and capture in ("grpc", "grpc-rgb"):
            now = clock()
            if self.dialog_seen is None or self.dialog_seen[0] != screen:
                self.dialog_seen = screen, now
            if now - self.dialog_seen[1] < 0.6:
                return "transition"
        self.dialog_seen = None
        # On the emulator the names become legible before cards accept taps.
        if screen == "skills" and capture in ("grpc", "grpc-rgb"):
            if not self.game.activity.attempt.encounter.selection.accepting_input(
                view, clock()
            ):
                return "dealing"
        # Treasure Miner accepts no input while the reveal/reward animation
        # runs, even though its footer and the next tile are already visible.
        if screen == "miner" and previous:
            event = self.game.activity.attempt.encounter
            last = previous[0]
            age = clock() - last_action
            # A pause can clear the visual state while the last confirmed dig
            # still needs its reveal delay. Recover only the input, never a board.
            if last == "dig" and not event.miner:
                event.confirmed(previous[2], last)
            state = event.miner
            if (last == "dismiss" and age < 1.4) or (
                last == "dig"
                and state
                and state.reveal_pending(
                    view["picks"], age, lambda: miner.scan(frame, layout_of(view))[0]
                )
            ):
                return "miner animation"
        if screen == "revive" and previous and previous[2] == view:
            return "revive animation"
        if screen == "dice" and previous:
            last, _, prior = previous
            if last in {"throw", "stand"} and prior.get("points") == view["points"]:
                return "dice animation"
        return None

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


class InputResult(Enum):
    SENT = auto()
    CANCELLED = auto()
    MISSED_CAST = auto()


@dataclass(frozen=True)
class ActionExecutor:
    folder: Path
    db: Connection

    def cancelled(self):
        return any((self.folder / flag).exists() for flag in ("pause", "stop"))

    def send(self, phone, activity, frame_name, view, action, point, *, cast_at):
        # Only a known cancellation can clear an intent without a receipt.
        journal.begin_input(self.db, frame_name, action)
        if self.cancelled():
            journal.cancel_input(self.db, frame_name)
            return InputResult.CANCELLED
        if action in SCROLL:
            sent = phone.scroll_chapters(action, cancelled=self.cancelled)
        elif action == "cast":
            sent = phone.cast(point, cast_at, self.cancelled)
        elif action == "reel":
            samples = phone.reel(
                point, activity.context.line.rates, fishing.line_sample, self.cancelled
            )
            sent = samples is not None
            if samples:
                origin = samples[0][0]
                view["hold_ms"] = round((samples[-1][0] - origin) * 1000)
                view["samples"] = [
                    (round(ts - origin, 3), color, level) for ts, color, level in samples
                ]
        else:
            sent = phone.tap(point, action == "roll", cancelled=self.cancelled)
        if not sent:
            journal.cancel_input(self.db, frame_name)
            if action == "cast" and not self.cancelled():
                return InputResult.MISSED_CAST
            return InputResult.CANCELLED
        return InputResult.SENT
