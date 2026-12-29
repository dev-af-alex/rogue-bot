"""Coordinate a series, from capture to verified input and journal confirmation."""

import subprocess
import time
import traceback
from contextlib import ExitStack, closing
from pathlib import Path

from rogue_bot.adapters.device.gestures import send_gesture
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import ocr
from rogue_bot.adapters.vision.combat import combat_position, combat_watch
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.minigames import claim_visible
from rogue_bot.adapters.vision.shops import shop_watch
from rogue_bot.adapters.vision.verification import preview
from rogue_bot.application.actions import (
    ActionExecutor,
    ActionVerifier,
    InputOutcomeUnknown,
    Rejected,
)
from rogue_bot.application.commands import NotSent, RecordOnly, Uncertain, Wait, command_for
from rogue_bot.application.context import DeviceContext, GameContext
from rogue_bot.application.planning import plan as plan
from rogue_bot.application.repetition import PreviousStep, Repeat, repeat_policy
from rogue_bot.application.run_budget import RunBudget
from rogue_bot.application.session_journal import StepTiming
from rogue_bot.bootstrap.config import Options, data_dir
from rogue_bot.bootstrap.messages import Message
from rogue_bot.bootstrap.session import create_recognition, open_history, series_limit
from rogue_bot.domain.decisions import TAPS, Decision
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.modes import DEFAULT_LEVEL
from rogue_bot.domain.navigation import OverlayHandler
from rogue_bot.domain.series import FINISH, create_activity

UNKNOWN_SECONDS = 6
CHALLENGE_STABLE_SECONDS = 3
HOME_STABLE_SECONDS = 2
# Promotions can appear three seconds after START becomes visible on return.
POST_RUN_HOME_STABLE_SECONDS = 4


def log_failure(folder, stage, exc):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "errors.log").open("a", encoding="utf-8") as log:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), stage, file=log)
            traceback.print_exception(exc, file=log)
    except OSError:
        # A full disk must not hide the original error or prevent cleanup.
        traceback.print_exception(exc)


class Run:
    def __init__(
        self,
        folder,
        allow_codex: bool | None = None,
        count=1,
        *,
        phone,
        options: Options | None = None,
        mode="adventure",
        level=DEFAULT_LEVEL,
        join=False,
        release_rare=False,
        recorder=None,
        clock=None,
        history_factory=open_history,
        device_lock=None,
        defer_launch=False,
        game=None,
    ):
        if options is None:
            # Direct callers may still supply the original scalar arguments.
            if type(allow_codex) is not bool:
                raise TypeError("Pass options or an explicit allow_codex flag")
            options = Options(
                mode=mode,
                level=level,
                runs=count,
                join=join,
                release_rare=release_rare,
                local_only=not allow_codex,
            )
        elif (
            allow_codex is not None
            or count != 1
            or mode != "adventure"
            or level != DEFAULT_LEVEL
            or join
            or release_rare
        ):
            raise TypeError("Do not mix options with individual launch parameters")
        mode, level, join = options.mode, options.level, options.join
        count = series_limit(options)
        self.clock = time.monotonic if clock is None else clock
        self.pause_wait = None
        self.recover = None
        self.recorder = recorder or Recorder(options.frames, options.context_seconds)
        self.folder = folder
        self.game = game or GameContext()
        device = DeviceContext(phone.serial, phone.mode)
        if self.game.device.identity != device.identity:
            self.game.connect(device)
        self.ready_attempts = 0
        self.previous = None
        self.series = create_activity(
            count, mode=mode, level=level, release_rare=options.release_rare
        )
        self.snap = None
        self.path: Path | None = None
        self.budget = RunBudget()
        with ExitStack() as stack:
            if device_lock is None:
                stack.enter_context(closing(lock_phone(data_dir() / "phone.lock")))
            folder.mkdir(parents=True, exist_ok=True)
            self.history = stack.enter_context(history_factory(folder, options))
            self.verifier = ActionVerifier(self.game)
            self.executor = ActionExecutor(self.folder, self.history, self._dispatch)
            self.timing = StepTiming()
            self.recognition = create_recognition(
                self.game, self.recorder, self.history, allow_codex=not options.local_only
            )
            self.restore()
            self.phone = phone
            if join:
                if self.history.has_history():
                    raise ValueError(Message("join_folder"))
                if entry_screen(self.phone.frame(), level):
                    raise RuntimeError(Message("join_run"))
                self.apply({"screen": "join"}, "join")
            self._pending_launch = (count, join)
            if not defer_launch:
                self.commit_launch()
            stack.callback(self.recorder.close)
            self.resources = stack.pop_all()

    def commit_launch(self):
        """Publish the launch and optional join together after all startup checks."""
        if self._pending_launch is not None:
            self.history.commit_launch(*self._pending_launch)
            self._pending_launch = None

    @property
    def db(self):
        """Compatibility access for clients reading the SQLite journal directly."""
        return self.history.db

    def _dispatch(self, command, cancelled):
        return send_gesture(self.phone, command, cancelled)

    @property
    def previous(self) -> PreviousStep | None:
        return self._previous

    @previous.setter
    def previous(self, step):
        self._previous = PreviousStep(*step) if type(step) is tuple else step

    @property
    def series(self):
        return self.game.activity

    @series.setter
    def series(self, activity):
        self.game.activity = activity

    def close(self):
        self.resources.close()

    def reset_observation(self):
        """Discard incomplete detections without forgetting the last confirmed input."""
        self.budget.pending_round = None
        self.game.reset_observation()
        self.recognition.reset()
        self.recorder.reset()

    def restore(self):
        self.history.restore(self.game)

    def apply(self, view, action, *, observed=False):
        self.recognition.reset()
        self.budget.action_taken(self.clock())
        if not observed:
            self.game.observe(view)
        self.game.confirm(view, action)

    @property
    def event(self):
        return self.series.attempt.encounter

    def recheck(self, view):
        return self.event.recheck(view, self.clock)

    def recognize(self, frame):
        return self.recognition.recognize(
            frame,
            path=self.path,
            snapshot=self.snap,
            timing=self.timing,
            clock=self.clock,
            previous_action=self.previous.action if self.previous else None,
            last_action=self.budget.last_action,
        )

    def record(self, view, action=None):
        start = time.monotonic()
        self.recorder.observe(self.snap, view, action)
        self.timing.details["recording"] = time.monotonic() - start
        # Keep the home observation in the journal but throttle scans during the notice window.
        self.waiting = view.get("screen") == "wait" or (
            view.get("screen") == "home" and action is None
        )
        self.history.record(self.path, self.series, view, action, self.timing)
        if action:
            self.apply(view, action, observed=True)
            if self.recognition.daily:
                self.recognition.daily.confirm(view, action)

    def stale(self, view, point):
        return isinstance(self._verify(view, point), Rejected)

    def _verify(self, view, point):
        start = time.monotonic()
        result = self.verifier.verify(self.phone, self.snap, view, point)
        self.timing.verification += time.monotonic() - start
        self.timing.capture_metrics(self.phone, "verification")
        if isinstance(result, Rejected) and view["screen"] == "shop":
            self.timing.details["shop_rejection"] = result.reason
        return result

    def begin_observation(self, frame=None):
        self.wait_point = None
        self.spinning = False
        self.watch = None
        ocr.reset_ocr_stats()
        self.timing = StepTiming()
        if frame is None:
            frame = self.phone.frame()
            self.timing.capture_metrics(self.phone, "capture")
        self.timing.capture = time.monotonic() - self.timing.start
        self.snap = preview(frame)
        self.path = self.folder / f"{time.time_ns()}.png"
        self.recorder.capture(self.path, self.snap)
        return frame

    def dismiss_recovery_notice(self, frame, notice):
        if notice["screen"] != "notice" or self.history.input_pending():
            raise RuntimeError(Message("input_unknown"))
        self.begin_observation(frame)
        self.recognition.reset()
        action, point = OverlayHandler.close_notice(notice)
        if not action:
            raise RuntimeError(Message("resume_run"))
        self.verify_and_execute(notice, action, point)

    def step(self):
        frame = self.begin_observation()
        view = self.recognize(frame)
        self.process_observation(frame, view)

    def watch_balance(self, view, *, bought_skill=False):
        # Larger deductions can keep the last digit moving for almost a second.
        self.watch = shop_watch(layout_of(view), self.clock)
        self.watch_timeout = 1.0 if bought_skill else 0.9

    def _next_step(self, frame, view) -> Wait | Uncertain | Decision:
        if view["screen"] == "wait":
            return Wait(view.get("reason"))
        decision = self.game.plan(view, frame)
        if not decision.action:
            return Uncertain(view.get("reason") or view.get("error") or view["screen"])
        return decision

    def process_observation(self, frame, view):
        self.game.observe(view)
        step = self._next_step(frame, view)
        if isinstance(step, Uncertain):
            self._record_uncertain(view, step.reason)
            return
        self.game.navigation.uncertain_since = None
        if isinstance(step, Wait):
            if (
                not step.reason
                and self.series.phase == "playing"
                and self.series.mode != "fishing"
            ):
                self._watch_combat(frame)
            self.record(view)
            return
        if view["screen"] in FINISH and step.point:
            view = {**view, "verified_continue": list(step.point)}
        if not self.animation_pending(frame, view):
            self.verify_and_execute(view, step.action, step.point)

    def _watch_combat(self, frame):
        now = self.clock()
        if self.budget.combat_sample_due(now):
            self.budget.observe_combat(combat_position(frame), now)
        if self.phone.mode in ("scrcpy", "grpc", "grpc-rgb"):
            self.watch = combat_watch(frame)
            self.watch_timeout = 0.6

    def _record_uncertain(self, view, reason):
        self.record(view)
        screen = view["screen"]
        if screen == "lake":
            if (
                view.get("cost") == 1
                and isinstance(self.series, FishingActivity)
                and self.series.context.exchange
            ):
                raise RuntimeError(Message("exchange_balance"))
            raise RuntimeError(Message("fishing_cost"))
        now = self.clock()
        nav = self.game.navigation
        if nav.uncertain_since is None:
            nav.uncertain_since = now
        elif now - nav.uncertain_since >= UNKNOWN_SECONDS:
            if (
                screen == "elite"
                and self.series.phase != "playing"
                and self.series.selected
                and "cost" not in view
            ):
                raise RuntimeError(Message("elite_cost"))
            raise RuntimeError(Message("uncertain", seconds=UNKNOWN_SECONDS, reason=reason))

    def animation_pending(self, frame, view):
        if view["screen"] == "challenge":
            # The list can be legible before the reward overlay disappears.
            nav = self.game.navigation
            now = self.clock()
            if nav.challenge_seen is None:
                nav.challenge_seen = view, now
            if now - nav.challenge_seen[1] < CHALLENGE_STABLE_SECONDS:
                self.record({"screen": "wait", "reason": "transition"})
                return True
        wait = self.verifier.animation_wait(
            frame,
            view,
            capture=self.phone.mode,
            previous=self.previous,
            clock=self.clock,
            last_action=self.budget.last_action,
        )
        if wait:
            self.record({"screen": "wait", "reason": wait.reason})
            return True
        if view["screen"] == "home" and self.wait_for_home():
            self.record(view)
            return True
        return False

    def wait_for_home(self):
        nav = self.game.navigation
        now = self.clock()
        if nav.home_seen is None:
            nav.home_seen = now
        delay = HOME_STABLE_SECONDS
        if self.series.phase == "returning":
            delay = POST_RUN_HOME_STABLE_SECONDS
        return now - nav.home_seen < delay

    def verify_and_execute(self, view, action, point):
        if self.path is None:
            raise RuntimeError("Start an observation before verifying input")
        # Resolve earlier encoding failures before opening an input receipt.
        self.recorder.drain()
        checked = self._verify(view, point)
        if isinstance(checked, Rejected):
            self._record_rejection(view, action, checked.reason)
            return
        if self.executor.cancelled():
            return
        repeat = self._repeat_policy(view, action, point)
        if repeat is Repeat.WAIT:
            self.record({"screen": "wait", "reason": "transition"})
            return
        self.recorder.keep()
        if repeat is Repeat.CHAPTER_UNAVAILABLE:
            raise RuntimeError(Message("chapter_unavailable", level=self.series.level))
        if repeat is Repeat.STOP:
            self.record(view)
            raise RuntimeError(Message("no_transition", action=action))
        if repeat is Repeat.EXIT_SHOP:
            # Leave instead of spending again. The new target needs a fresh guard.
            action, point = "exit", TAPS["exit"]
            checked = self._verify(view, point)
            if isinstance(checked, Rejected):
                self.record({"stale": view})
                return
        command = command_for(Decision(action, point), self.series, checked.cast_at)
        if isinstance(command, RecordOnly):
            self.record(view, command.action)
            return
        result = self.executor.send(self.path.name, command)
        if result is NotSent.CANCELLED:
            return
        if result is NotSent.MISSED_CAST:
            self.record({"screen": "wait", "reason": "aim"})
            return
        self._record_input(result.observation(view), command)

    def _repeat_policy(self, view, action, point):
        age = (
            self.clock() - self.budget.last_action if self.previous and action != "reel" else 0
        )
        transition = self.verifier.transition(
            self.previous, self.snap, view, action, point, age
        )
        return repeat_policy(
            action, transition, self.previous, view, self.series, self.ready_attempts
        )

    def _record_rejection(self, view, action, reason):
        self.game.navigation.challenge_seen = None
        self.game.navigation.home_seen = None
        if action == "cast":
            self.record({"screen": "wait", "reason": "aim"})
            return
        if reason == "balance":
            self.watch_balance(view)
        self.record({"stale": view})

    def _record_input(self, view, command):
        self.game.navigation.challenge_seen = None
        self.ready_attempts = self.ready_attempts + 1 if command.action == "ready" else 0
        self.previous = PreviousStep(command.action, self.snap, view)
        self.wait_point = command.point
        self.spinning = command.action == "spin"
        if view["screen"] == "shop" and command.action != "exit":
            self.watch_balance(view, bought_skill=command.action not in {"stat", "refresh"})
        self.record(view, command.action)

    def reward_visible(self, frame):
        self.recorder.animation(self.folder, frame)
        return claim_visible(frame)

    def play(self):
        self.budget.start(self.clock(), self.series.limit)
        try:
            while True:
                try:
                    self._play()
                    self.recorder.drain()
                    return
                except InputOutcomeUnknown:
                    raise
                except (RuntimeError, subprocess.SubprocessError) as exc:
                    if not self.recover or self.series.phase == "done":
                        raise
                    self.recover(self, exc)
        except Exception as exc:
            try:
                self.recorder.flush()
            except OSError as error:
                exc.add_note(f"Cannot save error context: {error}")
            raise

    def _play(self):
        stop = self.folder / "stop"
        pause = self.folder / "pause"
        while not stop.exists():
            if pause.exists():
                paused = self.clock()
                if self.pause_wait:
                    self.pause_wait()
                else:
                    while pause.exists() and not stop.exists():
                        time.sleep(0.1)
                elapsed = self.clock() - paused
                self.reset_observation()
                self.budget.exclude_pause(elapsed)
                self.previous = None
                self.phone.before_input = None
                continue
            self.budget.check(self.clock())
            self.waiting = None
            completed = self.series.completed
            self.step()
            if self.series.mode == "fishing" and self.series.completed > completed:
                self.budget.restart_fishing_timer(self.clock())
            if self.series.phase == "done" or stop.exists():
                return
            if self.waiting is None or pause.exists():
                continue
            if self.series.mode == "fishing" and self.series.phase in {"aiming", "playing"}:
                # The moving needle and line pressure need every fresh frame.
                continue
            if self.spinning:
                # Watch pixels instead of invoking OCR on every intermediate screen.
                self.phone.wait_for_signal(
                    self.reward_visible, lambda: pause.exists() or stop.exists(), timeout=9
                )
            elif self.watch:
                self.phone.wait_for_signal(
                    self.watch,
                    lambda: pause.exists() or stop.exists(),
                    timeout=self.watch_timeout,
                    interval=0.04,
                )
            else:
                self.phone.wait_for_update(
                    self.wait_point, self.waiting, self.clock() - self.budget.last_action
                )
