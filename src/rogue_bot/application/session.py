import subprocess
import time
import traceback
from contextlib import ExitStack, closing

from rogue_bot.adapters.codex import Settings, inspect_game
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.storage.journal import open_journal
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import miner, ocr, verification
from rogue_bot.adapters.vision import screens as vision
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import (
    continue_point,
    local,
    treasure_miner,
)
from rogue_bot.adapters.vision.verification import (
    button_changed,
    changed,
    preview,
    shop_progress,
)
from rogue_bot.application.skills import policy, update_skills
from rogue_bot.bootstrap.config import Options, data_dir
from rogue_bot.domain import decisions
from rogue_bot.domain.decisions import TAPS, settled_offer
from rogue_bot.domain.miner import treasure_complete
from rogue_bot.domain.modes import MODES, SCROLL
from rogue_bot.domain.series import FINISH, Series
from rogue_bot.domain.strategy import vendor_side


def decide(view, owned, *, prefer_shop=False):
    return decisions.decide(view, owned, policy(), prefer_shop=prefer_shop)


def target(view, action):
    return decisions.target(view, action, policy())


# Long Elite fights generate many observations between decisions.
SECONDS_PER_ATTEMPT = 20 * 60
MAX_IDLE_SECONDS = 120
UNKNOWN_SECONDS = 6
MAX_CODEX_PER_SCREEN = 2


def log_failure(folder, stage, exc):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "errors.log").open("a", encoding="utf-8") as log:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), stage, file=log)
            traceback.print_exception(exc, file=log)
    except OSError:
        # A full disk must not hide the original error or prevent cleanup.
        traceback.print_exception(exc)


def plan(view, series, owned, frame):
    button = None
    if view["screen"] in FINISH:
        button = continue_point(frame) if frame is not None else view.get("verified_continue")
    return decisions.plan(view, series, owned, policy(), button)


class Run:
    def __init__(
        self,
        folder,
        allow_codex,
        count=1,
        *,
        phone=None,
        mode="adventure",
        level=82,
        join=False,
        recorder=None,
        clock=time.monotonic,
    ):
        Options(mode=mode, level=level, runs=count, join=join, local_only=not allow_codex)
        self.clock = clock
        self.recorder = recorder or Recorder()
        self.folder = folder
        self.series = Series(count, mode=mode, level=level)
        self.owned = set()
        self.previous = None
        self.uncertain_since = None
        self.retry_reason = None
        self.retry_since = None
        self.partial_cards = None
        self.home_seen = None
        self.allow_codex = allow_codex
        self.snap = None
        self.codex_snap = None
        self.codex_settings = Settings.load() if allow_codex else None
        self.resources = ExitStack()
        with ExitStack() as stack:
            lock_path = data_dir() / "phone.lock"
            self.lock = lock_phone(lock_path)
            stack.callback(self.lock.close)
            folder.mkdir(parents=True, exist_ok=True)
            self.db = stack.enter_context(closing(open_journal(folder / "run.db")))
            journal.bind_series(self.db, mode, level, count)
            self.restore()
            self.phone = phone if phone is not None else stack.enter_context(closing(Phone()))
            if join:
                if journal.has_history(self.db):
                    raise ValueError("Use a new folder for --join")
                if entry_screen(self.phone.frame(), level):
                    raise RuntimeError("Открой уже начатый забег или выбери запуск из меню.")
                self.apply({"screen": "join"}, "join")
            journal.launch(self.db, count, join)
            self.resources = stack.pop_all()

    def close(self):
        self.resources.close()

    def restore(self):
        for view, action in journal.actions(self.db):
            self.apply(view, action)
        self.series.selected = False
        if self.series.phase == "done":
            raise RuntimeError("Series already finished. Use a new folder.")

    def apply(self, view, action):
        self.codex_snap = None
        self.last_action = self.clock()
        self.series.apply(action, view.get("map_name"))
        if action == "home":
            self.owned.clear()
        update_skills(self.owned, view, action)

    def recheck(self, view):
        # Each new capture still checks for a free revive first.
        previous = self.partial_cards
        self.partial_cards = None
        if not view:
            reason = "unknown"
        elif view["screen"] == "settling":
            self.partial_cards = view.get("cards")
            offer = settled_offer(view, previous)
            if offer:
                self.retry_reason = None
                return offer
            reason = "dealing"
        elif view["screen"] == "retry":
            reason = view["reason"]
        elif view["screen"] == "vendor" and not vendor_side(*view["curses"]):
            reason = "unclear curses"
        else:
            self.retry_reason = None
            return view
        now = self.clock()
        if self.retry_reason != reason:
            self.retry_reason = reason
            self.retry_since = now
        grace = 2.5 if reason in {"moving", "bandit dice"} else 0.75
        if not self.partial_cards and now - self.retry_since >= grace:
            return None
        return {"screen": "wait", "reason": reason}

    def recognize(self, frame):
        start = time.monotonic()
        if self.codex_snap is not None and changed(self.codex_snap, self.snap):
            self.codex_snap = None
        view = None
        if self.series.phase != "playing":
            view = entry_screen(frame, self.series.level)
        if view is None:
            view = local(
                frame,
                prefer_shop=self.series.prefer_shop,
                retry_owned=self.owned if self.retry_reason == "dealing" else None,
            )
        view = self.recheck(view)
        self.local_time = time.monotonic() - start
        if view or not self.allow_codex:
            return view or {"screen": "unknown"}
        return self.recognize_with_codex(frame)

    def recognize_with_codex(self, frame):
        if self.codex_snap is None:
            self.codex_snap = self.snap
            self.codex_calls = 0
        if self.codex_calls >= MAX_CODEX_PER_SCREEN:
            return {"screen": "unknown", "reason": "Codex limit on unchanged screen"}
        if self.recorder:
            self.recorder.keep()
            self.recorder.update("codex")
        self.codex_calls += 1
        journal.begin_call(self.db, self.path.name)
        start = time.monotonic()
        stats = {}
        try:
            view = inspect_game(
                self.path,
                self.owned,
                self.series.phase,
                prefer_shop=self.series.prefer_shop,
                settings=self.codex_settings,
                stats=stats,
            )
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            stats["failure"] = type(exc).__name__
            view = {"screen": "unknown", "error": type(exc).__name__}
        self.codex_time = time.monotonic() - start
        journal.end_call(self.db, self.path.name, stats, self.codex_time, view["screen"])
        if view["screen"] == "miner":
            return treasure_miner(frame)
        return view

    def record(self, view, action=None):
        if self.recorder:
            self.recorder.observe(self.snap, view, action)
        self.waiting = view.get("screen") == "wait"
        print(time.strftime("%H:%M:%S"), self.path.name, view, action, flush=True)
        attempt = (
            self.series.completed + 1
            if self.series.phase == "playing" or action == "home"
            else self.series.completed
        )
        event = journal.Observation(
            self.path,
            view,
            action,
            self.path.is_file(),
            attempt,
            self.series.phase,
            (
                self.capture_time,
                self.local_time,
                self.codex_time,
                self.verify_time,
                time.monotonic() - self.start,
            ),
            ocr.ocr_stats(),
        )
        journal.append(self.db, event)
        if action:
            self.apply(view, action)

    def stale(self, view, point):
        return verification.stale(self.phone.frame(), view, point, self.series, self.snap)

    def step(self):
        self.wait_point = None
        self.spinning = False
        ocr.reset_ocr_stats()
        self.start = time.monotonic()
        self.codex_time = self.verify_time = 0
        frame = self.phone.frame()
        self.capture_time = time.monotonic() - self.start
        self.snap = preview(frame)
        self.path = self.folder / f"{time.time_ns()}.png"
        if self.recorder:
            self.recorder.capture(self.path, self.snap)
        view = self.recognize(frame)
        self.process_observation(frame, view)

    def process_observation(self, frame, view):
        screen = view["screen"]
        if screen != "home":
            self.home_seen = None
        if screen == "wait":
            self.uncertain_since = None
            self.record(view)
            return
        action, point = plan(view, self.series, self.owned, frame)
        if screen in FINISH and point:
            view = {**view, "verified_continue": list(point)}
        if not action:
            self.record(view)
            if (
                screen == "challenge"
                and view.get("energy") is not None
                and view["energy"] < MODES["elite"].energy
            ):
                raise RuntimeError("Для Elite нужно 15 энергии. Старт отменён.")
            if (
                screen == "elite"
                and self.series.phase != "playing"
                and self.series.selected
                and "cost" not in view
            ):
                raise RuntimeError("Не удалось подтвердить стоимость и множитель Elite.")
            now = self.clock()
            if self.uncertain_since is None:
                self.uncertain_since = now
            elif now - self.uncertain_since >= UNKNOWN_SECONDS:
                reason = view.get("reason") or view.get("error") or screen
                raise RuntimeError(f"Нет уверенного решения за {UNKNOWN_SECONDS} с: {reason}")
            return
        self.uncertain_since = None
        if self.animation_pending(frame, view):
            return
        self.verify_and_execute(view, action, point)

    def animation_pending(self, frame, view):
        screen = view["screen"]
        # Treasure Miner accepts no input while the reveal/reward animation
        # runs, even though its footer and the next tile are already visible.
        if screen == "miner" and self.previous:
            last, _, prior = self.previous
            age = self.clock() - self.last_action
            grace = {"dig": 0.85, "dismiss": 1.4}.get(last, 0)
            if last == "dig" and age < 3 and view["picks"] < prior["picks"]:
                board, _ = miner.scan(frame)
                if treasure_complete(board, prior["cell"]):
                    grace = 3  # Wait for the delayed treasure overlay.
            if age < grace:
                self.record({"screen": "wait", "reason": "miner animation"})
                return True
        if screen == "revive" and self.previous and self.previous[2] == view:
            self.record({"screen": "wait", "reason": "revive animation"})
            return True
        if screen == "dice" and self.previous:
            last, _, prior = self.previous
            if last in {"throw", "stand"} and prior.get("points") == view["points"]:
                self.record({"screen": "wait", "reason": "dice animation"})
                return True
        if screen == "home":
            # Let delayed post-run overlays appear before starting or stopping.
            if self.home_seen is None:
                self.home_seen = time.monotonic()
            if time.monotonic() - self.home_seen < 2:
                self.record(view)
                return True
        return False

    def verify_and_execute(self, view, action, point):
        start = time.monotonic()
        stale = self.stale(view, point)
        self.verify_time = time.monotonic() - start
        if stale:
            self.record({"stale": view})
            return
        if (self.folder / "pause").exists() or (self.folder / "stop").exists():
            return
        # A faster scan can still see the previous button during an animation.
        if self.previous and self.clock() - self.last_action < 1.5:
            old_action, old_snap, old_view = self.previous
            if (
                old_action == action
                and old_view == view
                and not shop_progress(old_snap, self.snap, action)
            ):
                self.record({"screen": "wait", "reason": "transition"})
                return
        if self.recorder:
            self.recorder.keep()
        if action in SCROLL:
            if self.series.scrolls >= 40 or (self.previous and self.previous[2] == view):
                raise RuntimeError(f"Глава {self.series.level} недоступна в Star Challenge")
            self.execute(view, action, None)
            return
        if action == "done":
            self.record(view, action)
            return
        if self.previous:
            old_action, old_snap, old_view = self.previous
            if (
                action == old_action
                and old_view == view
                and not shop_progress(old_snap, self.snap, action)
                and not changed(self.snap, old_snap)
                and not button_changed(self.snap, old_snap, point)
            ):
                if action in {"stat", "refresh"}:
                    # No inventory transition: leave this shop rather than spend again.
                    action = "exit"
                    point = TAPS["exit"]
                    if self.stale(view, point):
                        self.record({"stale": view})
                        return
                elif action not in {"dismiss", "minigame"}:
                    self.record(view)
                    raise RuntimeError(f"No transition after {action}")
        self.execute(view, action, point)

    def execute(self, view, action, point):
        journal.begin_input(self.db, self.path.name, action)
        if any((self.folder / flag).exists() for flag in ("pause", "stop")):
            journal.cancel_input(self.db, self.path.name)
            return
        if action in SCROLL:
            self.phone.scroll_chapters(action)
        else:
            self.phone.tap(point, action == "roll")
        self.previous = action, self.snap, view
        self.wait_point = point
        self.spinning = action == "spin"
        self.record(view, action)

    def reward_visible(self, frame):
        if self.recorder:
            self.recorder.animation(self.folder, frame)
        return vision.claim_visible(frame)

    def play(self):
        try:
            self._play()
        except Exception as exc:
            if self.recorder:
                try:
                    self.recorder.flush()
                except OSError as error:
                    exc.add_note(f"Cannot save error context: {error}")
            raise

    def _play(self):
        self.last_action = self.clock()
        deadline = self.last_action + SECONDS_PER_ATTEMPT * self.series.limit
        stop = self.folder / "stop"
        pause = self.folder / "pause"
        while not stop.exists():
            if pause.exists():
                paused = self.clock()
                while pause.exists() and not stop.exists():
                    time.sleep(0.1)
                elapsed = self.clock() - paused
                if self.recorder:
                    self.recorder.reset()
                self.last_action += elapsed
                deadline += elapsed
                self.series.selected = False
                self.retry_reason = self.partial_cards = self.uncertain_since = None
                self.home_seen = None
                continue
            now = self.clock()
            if now >= deadline:
                raise RuntimeError("Превышено время серии.")
            if now - self.last_action >= MAX_IDLE_SECONDS:
                raise RuntimeError(f"Нет действий {MAX_IDLE_SECONDS} с. Проверь экран игры.")
            self.waiting = None
            self.step()
            if self.series.phase == "done" or stop.exists():
                return
            if self.waiting is None or pause.exists():
                continue
            if self.spinning:
                # The reels took about seven seconds in the recorded game.
                # Watch pixels instead of invoking OCR on every intermediate screen.
                self.phone.wait_for_signal(
                    self.reward_visible, lambda: pause.exists() or stop.exists(), timeout=9
                )
            else:
                self.phone.wait_for_update(
                    self.wait_point, self.waiting, self.clock() - self.last_action
                )
