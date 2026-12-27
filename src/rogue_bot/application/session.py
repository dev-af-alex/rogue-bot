import subprocess
import time
import traceback
from contextlib import ExitStack, closing
from dataclasses import asdict

from rogue_bot.adapters.codex import Settings, inspect_game
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.adapters.vision import fishing, miner, ocr, verification
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import (
    claim_visible,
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
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain import decisions
from rogue_bot.domain.decisions import TAPS, settled_offer
from rogue_bot.domain.fishing import RESULTS, Exchange, Line, pull_ms
from rogue_bot.domain.miner import treasure_complete
from rogue_bot.domain.modes import MODES, SCROLL
from rogue_bot.domain.series import FINISH, Series
from rogue_bot.domain.strategy import vendor_side

SECONDS_PER_ATTEMPT = 20 * 60
MAX_IDLE_SECONDS = 120
UNKNOWN_SECONDS = 6
CHALLENGE_STABLE_SECONDS = 3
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
        phone,
        mode="adventure",
        level=82,
        join=False,
        release_rare=False,
        recorder=None,
        clock=time.monotonic,
        device_lock=None,
    ):
        Options(mode=mode, level=level, runs=count, join=join, local_only=not allow_codex)
        self.clock = clock
        self.pause_wait = None
        self.recover = None
        self.recorder = recorder or Recorder()
        self.folder = folder
        if mode == "fishing":
            count = None
        self.series = Series(count, mode=mode, level=level)
        self.owned = set()
        self.previous = None
        self.uncertain_since = None
        self.retry_reason = None
        self.retry_since = None
        self.partial_cards = None
        self.home_seen = None
        self.challenge_seen = None
        self.ready_attempts = 0
        self.skill_offer = None
        self.exchange = Exchange() if release_rare else None
        self.bait_cost = None
        self.allow_codex = allow_codex
        self.snap = None
        self.codex_snap = None
        self.codex_settings = Settings.load() if allow_codex else None
        with ExitStack() as stack:
            if device_lock is None:
                stack.enter_context(closing(lock_phone(data_dir() / "phone.lock")))
            folder.mkdir(parents=True, exist_ok=True)
            self.db = stack.enter_context(closing(journal.open_journal(folder / "run.db")))
            journal.bind_series(self.db, mode, level, count)
            self.restore()
            self.phone = phone
            if join:
                if journal.has_history(self.db):
                    raise ValueError(Message("join_folder"))
                if entry_screen(self.phone.frame(), level):
                    raise RuntimeError(Message("join_run"))
                self.apply({"screen": "join"}, "join")
            journal.launch(self.db, count, join)
            self.resources = stack.pop_all()

    def close(self):
        self.resources.close()

    def restore(self):
        for view, action in journal.actions(self.db):
            self.apply(view, action)
        self.series.selected = False
        if self.exchange and self.exchange.used is None:
            self.exchange = Exchange()
        if self.series.phase == "done":
            raise RuntimeError(Message("finished"))

    def apply(self, view, action):
        self.codex_snap = None
        self.last_action = self.clock()
        self.series.apply(action, view.get("map_name"))
        if self.exchange and "exchange" in view:
            self.exchange = Exchange(**view["exchange"])
            self.exchange.apply(view, action)
        if self.exchange and action == "escaped":
            self.exchange.apply(view, action)
        if action == "aim":
            self.bait_cost = view.get("cost")
        if action == "cast":
            self.cast_grade = None
            self.let_go = None
            self.line = Line()
        if action == "reel":
            self.let_go = False
            self.line.floor = view.get("floor")
            self.line.learn(view.get("samples", ()))
        if action == "home":
            self.owned.clear()
        update_skills(self.owned, view, action)

    def recheck(self, view):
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
        grace = {"moving": 4.0, "bandit dice": 2.5, "dealing": 1.5}.get(reason, 0.75)
        if not self.partial_cards and now - self.retry_since >= grace:
            return None
        return {"screen": "wait", "reason": reason}

    def recognize_fishing(self, frame):
        age = self.clock() - self.last_action
        if (
            self.previous
            and self.previous[0]
            in {
                "open_pass",
                "close_pass",
                "open_packs",
                "close_packs",
                "claim_event_reward",
                "open_tasks",
                "close_tasks",
                "claim_task",
                "claim_task_reward",
                "leave_exchange",
                "leave_lake",
                "claim_bait",
                "claim_progress",
                "select_max",
                "exchange_max",
                "visit_exchange",
                "select_bait",
            }
            and age < 0.7
        ):
            return {"screen": "wait", "reason": "transition"}
        if (
            self.previous
            and self.previous[0]
            in RESULTS | {"next_lake", "claim_progress", "claim_pass", "claim_ad_pack"}
            and age < 1.6
        ):
            return {"screen": "wait", "reason": "transition"}
        view = fishing.detect(frame, self.series.phase)
        if (
            self.exchange
            and view
            and view["screen"]
            in {"lake", "fishing_event", "exchange_shop", "exchange_bait", "bait_reward"}
        ):
            view["exchange"] = asdict(self.exchange)
        if view and view["screen"] == "tension":
            floor = self.line.observe(view["tension"])
            view.update(
                floor=floor,
                rarity=self.line.rarity(self.bait_cost),
                rates=self.line.rates,
            )
            if self.let_go is None and floor is not None:
                self.let_go = bool(
                    self.exchange and self.exchange.remaining and view["rarity"] == "Rare"
                )
            if self.let_go:
                return dict(
                    view,
                    screen="wait",
                    reason="release_rare",
                    remaining=self.exchange.remaining,
                )
            view["hold_ms"] = pull_ms(view)
            if not view["hold_ms"]:
                return dict(view, screen="wait", reason="release")
        if not view and self.series.phase == "playing" and age < 9:
            if self.previous and self.previous[0] == "cast" and not self.cast_grade:
                self.cast_grade = fishing.grade(frame)
                if self.cast_grade:
                    self.recorder.keep()
                    return {"screen": "wait", "reason": "bite", "grade": self.cast_grade}
            return {"screen": "wait", "reason": "bite"}
        return view or {"screen": "unknown"}

    def recognize(self, frame):
        start = time.monotonic()
        if self.series.mode == "fishing":
            view = self.recognize_fishing(frame)
            self.local_time = time.monotonic() - start
            return view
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
        self.recorder.observe(self.snap, view, action)
        self.waiting = view.get("screen") == "wait"
        print(time.strftime("%H:%M:%S"), self.path.name, view, action, flush=True)
        attempt = (
            self.series.completed + 1
            if self.series.phase in {"aiming", "playing"} or action in {"home", "aim"}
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
        if self.series.mode == "fishing" and view["screen"] == "aim":
            first = self.phone.last
            latest = self.phone.frame()
            current = self.phone.last
            if first.generation != current.generation:
                return True
            delay = verification.verified_cast_delay(
                latest, view, current.timestamp - first.timestamp
            )
            if delay is None:
                return True
            self.cast_at = current.timestamp + delay
            return False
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
        self.recorder.capture(self.path, self.snap)
        view = self.recognize(frame)
        self.process_observation(frame, view)

    def process_observation(self, frame, view):
        screen = view["screen"]
        if screen != "home":
            self.home_seen = None
        if self.challenge_seen and self.challenge_seen[0] != view:
            self.challenge_seen = None
        if screen != "skills":
            self.skill_offer = None
        if screen == "wait":
            self.uncertain_since = None
            self.record(view)
            return
        action, point = plan(view, self.series, self.owned, frame)
        if screen in FINISH and point:
            view = {**view, "verified_continue": list(point)}
        if not action:
            self.record(view)
            if screen == "lake" and view.get("cost") == 1 and self.exchange:
                raise RuntimeError(Message("exchange_balance"))
            if screen == "lake":
                raise RuntimeError(Message("fishing_cost"))
            if (
                screen == "challenge"
                and view.get("energy") is not None
                and view["energy"] < MODES["elite"].energy
            ):
                raise RuntimeError(Message("elite_energy"))
            if (
                screen == "elite"
                and self.series.phase != "playing"
                and self.series.selected
                and "cost" not in view
            ):
                raise RuntimeError(Message("elite_cost"))
            now = self.clock()
            if self.uncertain_since is None:
                self.uncertain_since = now
            elif now - self.uncertain_since >= UNKNOWN_SECONDS:
                reason = view.get("reason") or view.get("error") or screen
                raise RuntimeError(Message("uncertain", seconds=UNKNOWN_SECONDS, reason=reason))
            return
        self.uncertain_since = None
        if self.animation_pending(frame, view):
            return
        self.verify_and_execute(view, action, point)

    def animation_pending(self, frame, view):
        screen = view["screen"]
        if screen == "challenge":
            # Rewards and loading tiles can still cover an already legible list.
            now = self.clock()
            if self.challenge_seen is None:
                self.challenge_seen = view, now
            if now - self.challenge_seen[1] < CHALLENGE_STABLE_SECONDS:
                self.record({"screen": "wait", "reason": "transition"})
                return True
        # On the emulator the names become legible before cards accept taps.
        if screen == "skills" and self.phone.mode in ("grpc", "grpc-rgb"):
            now = self.clock()
            if not self.skill_offer or self.skill_offer[0] != view:
                self.skill_offer = view, now
            if now - self.skill_offer[1] < 0.4:
                self.record({"screen": "wait", "reason": "dealing"})
                return True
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
            self.challenge_seen = None
            if action == "cast":
                self.record({"screen": "wait", "reason": "aim"})
                return
            self.record({"stale": view})
            return
        if (self.folder / "pause").exists() or (self.folder / "stop").exists():
            return
        if action == "reel":
            self.recorder.keep()
            self.execute(view, action, point)
            return
        # An animation can leave the tapped button visible.
        if self.previous and self.clock() - self.last_action < 1.5:
            old_action, old_snap, old_view = self.previous
            if (
                old_action == action
                and old_view == view
                and not shop_progress(old_snap, self.snap, action)
            ):
                self.record({"screen": "wait", "reason": "transition"})
                return
        self.recorder.keep()
        if action in SCROLL:
            if self.series.scrolls >= 40 or (self.previous and self.previous[2] == view):
                raise RuntimeError(Message("chapter_unavailable", level=self.series.level))
            self.execute(view, action, None)
            return
        if action == "done":
            self.record(view, action)
            return
        if action == "ready" and self.ready_attempts:
            # READY overlaps START in the next dialog. Retry only the same verified row.
            if (
                self.ready_attempts != 1
                or not self.series.selected
                or not self.previous
                or self.previous[2] != view
                or changed(self.snap, self.previous[1])
                or button_changed(self.snap, self.previous[1], point)
            ):
                self.record(view)
                raise RuntimeError(Message("no_transition", action=action))
            self.execute(view, action, point)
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
                    raise RuntimeError(Message("no_transition", action=action))
        self.execute(view, action, point)

    def execute(self, view, action, point):
        journal.begin_input(self.db, self.path.name, action)

        def cancelled():
            return any((self.folder / flag).exists() for flag in ("pause", "stop"))

        if cancelled():
            journal.cancel_input(self.db, self.path.name)
            return
        if action in SCROLL:
            self.phone.scroll_chapters(action)
        elif action == "cast":
            if not self.phone.cast(point, self.cast_at, cancelled):
                journal.cancel_input(self.db, self.path.name)
                self.record({"screen": "wait", "reason": "aim"})
                return
        elif action == "reel":
            samples = self.phone.reel(point, self.line.rates, fishing.line_sample, cancelled)
            if samples:
                origin = samples[0][0]
                view["hold_ms"] = round((samples[-1][0] - origin) * 1000)
                view["samples"] = [
                    (round(ts - origin, 3), color, level) for ts, color, level in samples
                ]
        else:
            self.phone.tap(point, action == "roll")
        self.challenge_seen = None
        self.ready_attempts = self.ready_attempts + 1 if action == "ready" else 0
        self.previous = action, self.snap, view
        self.wait_point = point
        self.spinning = action == "spin"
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
                    return self._play()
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
                self.recorder.reset()
                self.last_action += elapsed
                self.deadline += elapsed
                self.series.selected = False
                self.retry_reason = self.partial_cards = self.uncertain_since = None
                self.home_seen = None
                self.challenge_seen = None
                self.skill_offer = None
                self.previous = self.codex_snap = None
                self.phone.before_input = None
                continue
            now = self.clock()
            if now >= self.deadline:
                raise RuntimeError(Message("time_limit"))
            if now - self.last_action >= MAX_IDLE_SECONDS:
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
            else:
                self.phone.wait_for_update(
                    self.wait_point, self.waiting, self.clock() - self.last_action
                )
