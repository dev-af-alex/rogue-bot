import subprocess
import time
import traceback
from contextlib import ExitStack, closing

from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import ocr
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import (
    claim_visible,
    combat_position,
    combat_watch,
    shop_watch,
)
from rogue_bot.adapters.vision.verification import preview
from rogue_bot.application.actions import (
    ActionExecutor,
    ActionVerifier,
    InputResult,
    Transition,
    same_screen,
)
from rogue_bot.application.context import DeviceContext, GameContext
from rogue_bot.application.planning import plan as plan
from rogue_bot.application.recognition import RecognitionService
from rogue_bot.application.session_journal import SessionJournal, StepTiming
from rogue_bot.bootstrap.config import Options, data_dir
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.decisions import TAPS
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.layout import layout_of
from rogue_bot.domain.modes import DEFAULT_LEVEL, SCROLL
from rogue_bot.domain.navigation import OverlayHandler
from rogue_bot.domain.series import FINISH, create_activity

SECONDS_PER_ATTEMPT = 20 * 60
MAX_IDLE_SECONDS = 120
COMBAT_SAMPLE_SECONDS = 3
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
        allow_codex,
        count=1,
        *,
        phone,
        mode="adventure",
        level=DEFAULT_LEVEL,
        join=False,
        release_rare=False,
        recorder=None,
        clock=None,
        device_lock=None,
        game=None,
    ):
        Options(mode=mode, level=level, runs=count, join=join, local_only=not allow_codex)
        self.clock = time.monotonic if clock is None else clock
        self.pause_wait = None
        self.recover = None
        self.recorder = recorder or Recorder()
        self.folder = folder
        if mode == "fishing":
            count = None
        self.game = game or GameContext()
        device = DeviceContext(phone.serial, phone.mode)
        if self.game.device.identity != device.identity:
            self.game.connect(device)
        self.ready_attempts = 0
        self.previous = None
        self.series = create_activity(count, mode=mode, level=level, release_rare=release_rare)
        self.snap = self.path = None
        self.last_action = 0
        self.last_progress = 0
        self.combat_position = None
        self.pending_round = None
        self.next_combat_sample = 0
        with ExitStack() as stack:
            if device_lock is None:
                stack.enter_context(closing(lock_phone(data_dir() / "phone.lock")))
            folder.mkdir(parents=True, exist_ok=True)
            self.db = stack.enter_context(closing(journal.open_journal(folder / "run.db")))
            journal.bind_series(self.db, mode, level, count)
            self.history = SessionJournal(self.db)
            self.verifier = ActionVerifier(self.game)
            self.executor = ActionExecutor(self.folder, self.db)
            self.timing = StepTiming()
            self.recognition = RecognitionService(
                self.game, self.recorder, self.db, allow_codex=allow_codex
            )
            self.restore()
            self.phone = phone
            if join:
                if journal.has_history(self.db):
                    raise ValueError(Message("join_folder"))
                if entry_screen(self.phone.frame(), level):
                    raise RuntimeError(Message("join_run"))
                self.apply({"screen": "join"}, "join")
            journal.launch(self.db, count, join)
            stack.callback(self.recorder.close)
            self.resources = stack.pop_all()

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
        self.pending_round = None
        self.game.reset_observation()
        self.recognition.reset()
        self.recorder.reset()

    def restore(self):
        self.history.restore(self.game)

    def apply(self, view, action, *, observed=False):
        self.recognition.reset()
        self.last_action = self.clock()
        self.combat_position = None
        self.pending_round = None
        self.next_combat_sample = self.last_action + COMBAT_SAMPLE_SECONDS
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
            previous_action=self.previous[0] if self.previous else None,
            last_action=self.last_action,
        )

    def record(self, view, action=None):
        start = time.monotonic()
        self.recorder.observe(self.snap, view, action)
        self.timing.details["recording"] = time.monotonic() - start
        self.waiting = view.get("screen") == "wait"
        self.history.record(self.path, self.series, view, action, self.timing)
        if action:
            self.apply(view, action, observed=True)

    def stale(self, view, point):
        stale = self.verifier.stale(
            self.phone, self.snap, view, point, metrics=self.timing.details
        )
        self.timing.capture_metrics(self.phone, "verification")
        return stale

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
        if notice["screen"] != "notice" or journal.input_pending(self.db):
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

    def observe_combat(self, frame):
        if self.series.phase != "playing" or self.series.mode == "fishing":
            return
        now = self.clock()
        if now < self.next_combat_sample:
            return
        self.next_combat_sample = now + COMBAT_SAMPLE_SECONDS
        position = combat_position(frame)
        pending, self.pending_round = self.pending_round, None
        if position is None:
            return
        if self.combat_position is None:
            self.combat_position = position
            return
        previous_round, previous_wave = self.combat_position
        current_round, wave = position
        # A single plausible OCR spike must not hide subsequent real progress.
        if current_round > previous_round + 1 and current_round != pending:
            self.pending_round = current_round
            self.next_combat_sample = now + 0.5
            return
        if current_round > previous_round:
            self.combat_position = position
            self.last_progress = now
        elif current_round == previous_round and wave is not None:
            # Some battles show only Round. Establish a wave baseline without
            # treating the appearance of the label itself as progress.
            if previous_wave is None or wave > previous_wave:
                self.combat_position = position
                if previous_wave is not None:
                    self.last_progress = now

    def process_observation(self, frame, view):
        screen = view["screen"]
        self.game.observe(view)
        if screen == "wait":
            if not view.get("reason"):
                self.observe_combat(frame)
                if (
                    self.series.phase == "playing"
                    and self.series.mode != "fishing"
                    and self.phone.mode in ("scrcpy", "grpc", "grpc-rgb")
                ):
                    self.watch = combat_watch(frame)
            self.game.navigation.uncertain_since = None
            self.record(view)
            return
        action, point = plan(view, self.series, self.series.owned_skills, frame)
        if screen in FINISH and point:
            view = {**view, "verified_continue": list(point)}
        if not action:
            self.record(view)
            if (
                screen == "lake"
                and view.get("cost") == 1
                and isinstance(self.series, FishingActivity)
                and self.series.context.exchange
            ):
                raise RuntimeError(Message("exchange_balance"))
            if screen == "lake":
                raise RuntimeError(Message("fishing_cost"))
            now = self.clock()
            if self.game.navigation.uncertain_since is None:
                self.game.navigation.uncertain_since = now
            elif now - self.game.navigation.uncertain_since >= UNKNOWN_SECONDS:
                if (
                    screen == "elite"
                    and self.series.phase != "playing"
                    and self.series.selected
                    and "cost" not in view
                ):
                    raise RuntimeError(Message("elite_cost"))
                reason = view.get("reason") or view.get("error") or screen
                raise RuntimeError(Message("uncertain", seconds=UNKNOWN_SECONDS, reason=reason))
            return
        self.game.navigation.uncertain_since = None
        if self.animation_pending(frame, view):
            return
        self.verify_and_execute(view, action, point)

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
        reason = self.verifier.animation_wait(
            frame,
            view,
            capture=self.phone.mode,
            previous=self.previous,
            clock=self.clock,
            last_action=self.last_action,
        )
        if reason:
            self.record({"screen": "wait", "reason": reason})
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
        # Resolve earlier encoding failures before verifying a fresh frame and
        # issuing a gesture. An error after the tap would leave an open receipt.
        self.recorder.drain()
        start = time.monotonic()
        stale = self.stale(view, point)
        self.timing.verification = time.monotonic() - start
        if stale:
            self.game.navigation.challenge_seen = None
            self.game.navigation.home_seen = None
            if action == "cast":
                self.record({"screen": "wait", "reason": "aim"})
                return
            if self.timing.details.get("shop_rejection") == "balance":
                self.watch = shop_watch(layout_of(view), self.clock)
            self.record({"stale": view})
            return
        if self.executor.cancelled():
            return
        transition = self.verifier.transition(
            self.previous,
            self.snap,
            view,
            action,
            point,
            self.clock() - self.last_action if self.previous and action != "reel" else 0,
        )
        if transition is Transition.WAIT:
            self.record({"screen": "wait", "reason": "transition"})
            return
        self.recorder.keep()
        if action in SCROLL:
            if self.series.scrolls >= 40 or (
                self.previous and same_screen(self.previous[2], view)
            ):
                raise RuntimeError(Message("chapter_unavailable", level=self.series.level))
        elif action == "done":
            self.record(view, action)
            return
        elif action == "ready" and self.ready_attempts:
            # READY overlaps START. Only retry an unchanged button and listing once.
            if (
                self.ready_attempts != 1
                or not self.series.selected
                or transition is not Transition.UNCHANGED
                or self.previous[2] != view
            ):
                self.record(view)
                raise RuntimeError(Message("no_transition", action=action))
        elif transition is Transition.UNCHANGED:
            if action in {"stat", "refresh"}:
                # Leave the shop rather than spend again without an inventory change.
                action, point = "exit", TAPS["exit"]
                if self.stale(view, point):
                    self.record({"stale": view})
                    return
            elif action not in {"dismiss", "minigame"}:
                self.record(view)
                raise RuntimeError(Message("no_transition", action=action))
        result = self.executor.send(
            self.phone,
            self.series,
            self.path.name,
            view,
            action,
            point,
            cast_at=self.verifier.cast_at,
        )
        if result is InputResult.CANCELLED:
            return
        if result is InputResult.MISSED_CAST:
            self.record({"screen": "wait", "reason": "aim"})
            return
        self.game.navigation.challenge_seen = None
        self.ready_attempts = self.ready_attempts + 1 if action == "ready" else 0
        self.previous = action, self.snap, view
        self.wait_point = point
        self.spinning = action == "spin"
        if view["screen"] == "shop" and action != "exit":
            self.watch = shop_watch(layout_of(view), self.clock)
        self.record(view, action)

    def reward_visible(self, frame):
        self.recorder.animation(self.folder, frame)
        return claim_visible(frame)

    def play(self):
        self.last_action = self.clock()
        self.deadline = self.last_action + SECONDS_PER_ATTEMPT * (self.series.limit or 1)
        try:
            while True:
                try:
                    self._play()
                    self.recorder.drain()
                    return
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
                self.last_action += elapsed
                self.last_progress += elapsed
                self.deadline += elapsed
                self.previous = None
                self.phone.before_input = None
                continue
            now = self.clock()
            if now >= self.deadline:
                raise RuntimeError(Message("time_limit"))
            if now - max(self.last_action, self.last_progress) >= MAX_IDLE_SECONDS:
                raise RuntimeError(Message("idle", seconds=MAX_IDLE_SECONDS))
            self.waiting = None
            completed = self.series.completed
            self.step()
            if self.series.mode == "fishing" and self.series.completed > completed:
                self.deadline = self.clock() + SECONDS_PER_ATTEMPT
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
                    timeout=0.6,
                    interval=0.04,
                )
            else:
                self.phone.wait_for_update(
                    self.wait_point, self.waiting, self.clock() - self.last_action
                )
