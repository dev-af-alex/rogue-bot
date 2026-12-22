import argparse
import json
import os
import sqlite3
import subprocess
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from recording import Recorder
import miner
import vision
from codex_bridge import Settings, inspect_game
from modes import (
    ENTRY_SCREENS,
    MODES,
    SCROLL,
    challenge_screen,
    entry_action,
    entry_screen,
    map_name_from_title,
)
from phone import Phone
from strategy import (
    SKILLS,
    always_take_shop,
    canonical,
    choose,
    score,
    shop_action,
    shop_or_camp,
    vendor_side,
)
from vision import (
    chest_prompt,
    continue_point,
    cursed_vendor,
    dice_battle,
    level_modifiers,
    local,
    revive_offer,
    reward,
    shop_path,
    treasure_cards,
    treasure_miner,
)

TAPS = {
    "revive": (159, 413),
    "revive_video": (226, 413),
    "modifiers": (159, 542),
    "leave": (159, 641),
    "dice_leave": (159, 660),
    "spin": (158, 599),
    "anvil": (100, 630),
    "camp": (215, 555),
    "dismiss": (157, 406),
    "power_next": (159, 601),
    "roll": (157, 589),
    "claim": (91, 655),
    "stand": (91, 655),
    "throw": (224, 655),
    "reroll": (158, 601),
    "refresh": (195, 656),
    "exit": (79, 654),
    "stat": (178, 283),
}
FINISH = {"victory", "defeat"}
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


def settled_offer(view, previous):
    cards = view.get("cards")
    if cards and cards == previous:
        return {"screen": "skills", "skills": cards, "settled": True}
    return None


def decide(view, owned, *, prefer_shop=False):
    screen = view["screen"]
    if screen == "revive":
        if view.get("video_free") is True:
            return "revive_video"
        left = view.get("free_left")
        return "revive" if type(left) is int and left > 0 else None
    if screen == "vendor":
        return vendor_side(*view["curses"])
    if screen == "miner":
        if view.get("leave") and view.get("picks") == 0:
            return "leave"
        if view.get("picks", 0) > 0 and tuple(view.get("cell", ())) in miner.GRID:
            return "dig"
        return None
    if screen in {
        "home",
        "modifiers",
        "camp",
        "dismiss",
        "power_next",
        "roll",
        "claim",
        "anvil",
        "spin",
        "dice_leave",
    }:
        return screen
    if screen == "dice" and 0 <= view["points"] <= 21:
        return "stand" if view["points"] >= 16 else "throw"
    if screen == "path" and view.get("shop_side") in ("left", "right"):
        if prefer_shop or view.get("alternative") in ("empty", "house"):
            return view["shop_side"]
        if isinstance(view.get("tokens"), int):
            return shop_or_camp(view["shop_side"], view["tokens"])
    if screen == "event" and view.get("learn_side") in ("left", "right"):
        skill = canonical(view.get("learn", ""))
        if skill and score(skill, owned) >= 70:
            return view["learn_side"]
    if screen in ("path", "event"):
        return view["side"] if view.get("side") in ("left", "right") else None
    if screen not in ("skills", "shop"):
        return None
    offers = view["skills"]
    if screen == "skills" and view.get("settled") and offers == ["Trash"]:
        return "forced_trash"
    if screen == "shop":
        offers = ["" if name == "Trash" else name for name in offers]
    names = [canonical(name) if name else None for name in offers]
    special_offer = screen == "skills" and view.get("settled") and len(names) in (1, 2, 4)
    if (len(names) != 3 and not special_offer) or any(
        raw and not name for raw, name in zip(offers, names, strict=True)
    ):
        return None
    if screen == "shop":
        return shop_action(
            list(filter(None, names)),
            owned,
            view.get("stat"),
            view.get("refresh") is True,
        )
    if not all(names):
        return None
    best = choose(names, owned)
    if score(best, owned) < 70 and view.get("reroll") is True:
        return "reroll"
    return best if score(best, owned) >= 0 else None


def target(view, action):
    if action == "forced_trash":
        return 156, 305
    if action == "dig":
        return miner.center(view["cell"])
    if action in TAPS:
        return TAPS[action]
    if action in ("left", "right"):
        if view["screen"] == "vendor":
            return (80 if action == "left" else 237, 657)
        return (103 if action == "left" else 215, 553)
    index = [canonical(name) for name in view["skills"]].index(action)
    if view["screen"] == "shop":
        return 270, 355 + 89 * index
    return 156, (280 if len(view["skills"]) == 4 else 305) + 83 * index


def preview(frame):
    return cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)


def changed(a, b):
    diff = cv2.absdiff(a, b)
    return (np.max(diff, axis=2) > 55).mean() > 0.09


def shop_progress(before, after, action):
    # The balance is rounded above 1000. Compare the stock digit or product names.
    if action == "stat":
        region = np.s_[420:450, 364:386]
    elif action == "refresh":
        region = np.s_[606:1140, 32:186]
    else:
        return False
    diff = cv2.absdiff(before[region], after[region])
    return (diff.max(axis=2) > 55).mean() > 0.035


def button_changed(before, after, point):
    x, y = [n * 2 for n in point]
    area = np.s_[y - 20 : y + 20, x - 36 : x + 36]
    return changed(before[area], after[area])


def update_skills(owned, view, action):
    if action in SKILLS:
        owned.add(action)
    if view.get("gained") in SKILLS:
        owned.add(view["gained"])
    owned.discard(view.get("lost"))


@dataclass
class Series:
    limit: int
    completed: int = 0
    phase: str = "initial"
    mode: str = "adventure"
    level: int = 82
    selected: bool = False
    scrolls: int = 0
    map_name: str | None = None

    @property
    def prefer_shop(self):
        return always_take_shop(self.map_name)

    def next_home(self):
        if self.phase == "playing":
            return None
        return "done" if self.completed >= self.limit else "home"

    def apply(self, action, map_name=None):
        if action == "ready" or (action == "home" and not self.selected):
            self.map_name = map_name
        # The confirmation dialog omits the chapter. Bind it to our last READY.
        if action != "increase":
            self.selected = action == "ready"
        self.scrolls = self.scrolls + 1 if action in SCROLL else 0
        if action in {"home", "join"}:
            self.phase = "playing"
        elif action in FINISH:
            if self.phase == "playing":
                self.completed += 1
            self.phase = "returning"
            self.map_name = None
        elif action == "done":
            self.phase = "done"


def restore_map_name(view, action, path):
    """Read the selected title from older journals that lack a map_name field."""
    if "map_name" in view:
        return view["map_name"]
    if action == "home" and view.get("chapter"):
        return map_name_from_title(view["chapter"])
    if action == "ready" and view.get("level") and path.is_file():
        image = cv2.imread(str(path))
        if image is not None:
            selection = challenge_screen(cv2.resize(image, (1272, 2772)), view["level"])
            return selection.get("map_name")
    return None


def popup_point(view):
    x, y = view.get("x"), view.get("y")
    if (
        not isinstance(x, int)
        or not isinstance(y, int)
        or not (8 < x < 310 and 40 < y < 677)
    ):
        return None
    button = view.get("button")
    if button == "X" and (x > 195 and y < 425):
        return x, y
    if button in ("Close", "No Thanks", "Later", "OK", "Continue", "Skip") and y > 260:
        return x, y
    return None


def plan(view, series, owned, frame):
    screen = view["screen"]
    if screen == "dismiss" and view.get("reason") == "tap anywhere to claim":
        return "dismiss", (159, 540)  # Empty space below the reward.
    if screen == "modifiers" and series.mode != "elite":
        return None, None
    if screen in ENTRY_SCREENS:
        return entry_action(view, series)
    if screen in FINISH:
        # Prefer the locally verified free button over the adjacent x2 offer.
        point = continue_point(frame)
        if point:
            return screen, point
        if view.get("button") == "Continue" and popup_point(view):
            return screen, popup_point(view)
        return None, None
    if series.phase != "playing":
        if screen == "popup" and popup_point(view):
            return "close", popup_point(view)
        if screen == "dismiss":
            return "dismiss", (159, 402)
        return None, None
    if screen == "minigame":
        x, y = view.get("x"), view.get("y")
        if isinstance(x, int) and isinstance(y, int) and 12 < x < 306 and 120 < y < 678:
            return "minigame", (x, y)
        return None, None
    action = decide(view, owned, prefer_shop=series.prefer_shop)
    return action, target(view, action) if action else None


def open_journal(path):
    db = sqlite3.connect(path, timeout=30)
    # Dashboard and replay readers must never hold up a post-tap commit.
    if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        db.close()
        raise RuntimeError("SQLite WAL mode unavailable")
    return db


def lock_phone(path):
    lock = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lock.close()
        raise RuntimeError("Cannot lock phone. Check for another running bot.") from exc
    return lock


class Run:
    recorder = None
    clock = staticmethod(time.monotonic)

    def __init__(
        self, folder, allow_codex, count=1, *, phone=None, mode="adventure", level=82,
        join=False, recorder=None,
    ):
        if mode not in MODES or type(level) is not int or not 1 <= level <= 999:
            raise ValueError("Invalid mode or chapter")
        if count < 1:
            raise ValueError("Expected a positive --runs count")
        Path("runs").mkdir(exist_ok=True)
        self.recorder = recorder or Recorder()
        self.owns_phone = phone is None
        self.lock = lock_phone("runs/phone.lock")
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.db = open_journal(folder / "run.db")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS log (ts,frame,view,action);
            CREATE TABLE IF NOT EXISTS timing (frame TEXT PRIMARY KEY, attempt, phase, capture, local, codex, verify, total);
            CREATE TABLE IF NOT EXISTS ocr_timing (frame TEXT PRIMARY KEY, calls, hits, seconds);
            CREATE TABLE IF NOT EXISTS calls (frame TEXT PRIMARY KEY, started, duration, screen);
            CREATE TABLE IF NOT EXISTS call_details (frame TEXT PRIMARY KEY, metrics TEXT);
            CREATE TABLE IF NOT EXISTS launches (ts,pid,requested);
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY,mode TEXT,level INTEGER);
        """)
        previous = self.db.execute(
            "SELECT mode,level FROM settings WHERE id=1"
        ).fetchone()
        if previous is None and self.db.execute("SELECT 1 FROM log LIMIT 1").fetchone():
            previous = ("adventure", 82)
        if previous and previous != (mode, level):
            self.close()
            raise ValueError("Mode or chapter differs from the saved series")
        self.db.execute("INSERT OR IGNORE INTO settings VALUES (1,?,?)", (mode, level))
        self.series = Series(count, mode=mode, level=level)
        self.owned = set()
        self.previous = None
        self.uncertain_since = None
        self.retry_reason = None
        self.retry_since = None
        self.partial_cards = None
        self.home_seen = None
        self.allow_codex = allow_codex
        self.codex_snap = None
        try:
            self.codex_settings = Settings.load() if allow_codex else None
            self.restore()
            self.series.selected = False
            self.phone = phone if phone is not None else Phone()
            if join:
                if self.db.execute("SELECT 1 FROM log LIMIT 1").fetchone():
                    raise ValueError("Use a new folder for --join")
                if entry_screen(self.phone.frame(), level):
                    raise RuntimeError("Открой уже начатый забег или выбери запуск из меню.")
                # This is a phase change, not a START tap or a timed frame.
                view = {"screen": "join"}
                self.db.execute(
                    "INSERT INTO log VALUES (?,NULL,?,'join')",
                    (time.time(), json.dumps(view)),
                )
                self.apply(view, "join")
        except BaseException:
            self.close()
            raise
        self.db.execute(
            "INSERT INTO launches VALUES (?,?,?)", (time.time(), os.getpid(), count)
        )
        self.db.commit()

    def close(self):
        self.db.close()
        self.lock.close()
        if self.owns_phone and getattr(self, "phone", None):
            self.phone.close()

    def restore(self):
        for filename, raw, action in self.db.execute(
            "SELECT frame,view,action FROM log WHERE action IS NOT NULL ORDER BY ts"
        ):
            view = json.loads(raw)
            if (
                action == "dismiss"
                and len(view) == 1
                and (self.folder / filename).is_file()
            ):
                image = cv2.imread(str(self.folder / filename))
                view = reward(cv2.resize(image, (1272, 2772))) or view
            if action in {"ready", "home"}:
                view["map_name"] = restore_map_name(
                    view, action, self.folder / filename
                )
            self.apply(view, action)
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
        if self.codex_snap is None:
            self.codex_snap = self.snap
            self.codex_calls = 0
        if self.codex_calls >= MAX_CODEX_PER_SCREEN:
            return {"screen": "unknown", "reason": "Codex limit on unchanged screen"}
        if self.recorder:
            self.recorder.keep()
            self.recorder.update("codex")
        self.codex_calls += 1
        self.db.execute(
            "INSERT INTO calls VALUES (?,?,NULL,NULL)", (self.path.name, time.time())
        )
        self.db.commit()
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
        self.db.execute(
            "INSERT INTO call_details VALUES (?,?)", (self.path.name, json.dumps(stats))
        )
        self.db.execute(
            "UPDATE calls SET duration=?,screen=? WHERE frame=?",
            (self.codex_time, view["screen"], self.path.name),
        )
        self.db.commit()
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
        with self.db:
            self.db.execute(
                "INSERT INTO log VALUES (?,?,?,?)",
                (time.time(), self.path.name, json.dumps(view), action),
            )
            self.db.execute(
                "INSERT INTO timing VALUES (?,?,?,?,?,?,?,?)",
                (
                    self.path.name,
                    attempt,
                    self.series.phase,
                    self.capture_time,
                    self.local_time,
                    self.codex_time,
                    self.verify_time,
                    time.monotonic() - self.start,
                ),
            )
            stats = vision.ocr_stats()
            self.db.execute(
                "INSERT INTO ocr_timing VALUES (?,?,?,?)",
                (self.path.name, stats["calls"], stats["hits"], stats["seconds"]),
            )
        if action:
            self.apply(view, action)

    def stale(self, frame, view, point):
        latest = self.phone.frame()
        screen = view["screen"]
        if screen in ENTRY_SCREENS:
            return entry_screen(latest, self.series.level) != view
        if screen == "revive":
            return revive_offer(latest) != view
        if screen == "vendor":
            return cursed_vendor(latest) != view
        if screen == "dismiss" and view.get("reason") == "tap anywhere to claim":
            return vision.claim_reward(latest) != view
        if screen == "dismiss" and view.get("reason") == "open chest":
            return chest_prompt(latest) != view
        if screen == "event" and view.get("reason") in {
            "Pay Them",
            "a deal you cannot refuse",
            "the fairy prince",
            "a disorienting vista",
        }:
            return local(latest) != view
        if screen == "modifiers":
            return not level_modifiers(latest)
        if screen == "power_next":
            from vision import power_next

            return not power_next(latest)
        if screen == "skills" and view.get("settled"):
            # A third card can arrive after two matching animation frames.
            offer = local(latest)
            return not offer or offer.get("cards") != view["skills"]
        if screen == "path" and "shop_side" in view and "side" not in view:
            # Dice and arrows can still move while both route cards stay put.
            return shop_path(latest, prefer_shop=self.series.prefer_shop) != view
        if screen == "miner":
            return treasure_miner(latest) != view
        if screen == "minigame" and view.get("game") == "treasure":
            return treasure_cards(latest) != view
        if screen in {"dice", "claim", "dice_leave"}:
            now = dice_battle(latest)
            return (
                not now
                or now["screen"] != screen
                or now.get("points") != view.get("points")
            )
        current = preview(latest)
        if screen in {
            "popup",
            "event",
            "camp",
            "path",
            "shop",
            "anvil",
            "skills",
            "victory",
            "defeat",
            "minigame",
        }:
            if button_changed(self.snap, current, point):
                return True
            if screen in {"event", "camp", "path"}:
                return changed(self.snap[740:], current[740:])
        return changed(self.snap, current)

    def step(self):
        self.wait_point = None
        self.spinning = False
        vision.reset_ocr_stats()
        self.start = time.monotonic()
        self.codex_time = self.verify_time = 0
        frame = self.phone.frame()
        self.capture_time = time.monotonic() - self.start
        self.snap = preview(frame)
        self.path = self.folder / f"{time.time_ns()}.png"
        if self.recorder:
            self.recorder.capture(self.path, self.snap)
        view = self.recognize(frame)
        screen = view["screen"]
        if screen != "home":
            self.home_seen = None
        if screen == "wait":
            self.uncertain_since = None
            self.record(view)
            return
        action, point = plan(view, self.series, self.owned, frame)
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
                raise RuntimeError(
                    "Не удалось подтвердить стоимость и множитель Elite."
                )
            now = self.clock()
            if self.uncertain_since is None:
                self.uncertain_since = now
            elif now - self.uncertain_since >= UNKNOWN_SECONDS:
                reason = view.get("reason") or view.get("error") or screen
                raise RuntimeError(f"Нет уверенного решения за {UNKNOWN_SECONDS} с: {reason}")
            return
        self.uncertain_since = None
        # Treasure Miner accepts no input while the reveal/reward animation
        # runs, even though its footer and the next tile are already visible.
        if screen == "miner" and self.previous:
            last, _, prior = self.previous
            age = self.clock() - self.last_action
            grace = {"dig": 0.85, "dismiss": 1.4}.get(last, 0)
            if last == "dig" and age < 3 and view["picks"] < prior["picks"]:
                board, _ = miner.scan(frame)
                if miner.treasure_complete(board, prior["cell"]):
                    grace = 3  # Wait for the delayed treasure overlay.
            if age < grace:
                self.record({"screen": "wait", "reason": "miner animation"})
                return
        if screen == "revive" and self.previous and self.previous[2] == view:
            self.record({"screen": "wait", "reason": "revive animation"})
            return
        if screen == "dice" and self.previous:
            last, _, prior = self.previous
            if last in {"throw", "stand"} and prior.get("points") == view["points"]:
                self.record({"screen": "wait", "reason": "dice animation"})
                return
        if screen == "home":
            # Let delayed post-run overlays appear before starting or stopping.
            if self.home_seen is None:
                self.home_seen = time.monotonic()
            if time.monotonic() - self.home_seen < 2:
                self.record(view)
                return
        start = time.monotonic()
        stale = self.stale(frame, view, point)
        self.verify_time = time.monotonic() - start
        if stale:
            self.record({"stale": view})
            return
        if (self.folder / "pause").exists() or (self.folder / "stop").exists():
            return
        # A faster scan can still see the previous button during an animation.
        if self.previous and self.clock() - self.last_action < 1.5:
            old_action, old_snap, old_view = self.previous
            if old_action == action and old_view == view and not shop_progress(old_snap, self.snap, action):
                self.record({"screen": "wait", "reason": "transition"})
                return
        if self.recorder:
            self.recorder.keep()
        if action in SCROLL:
            if self.series.scrolls >= 40 or (
                self.previous and self.previous[2] == view
            ):
                raise RuntimeError(
                    f"Глава {self.series.level} недоступна в Star Challenge"
                )
            self.previous = action, self.snap, view
            self.phone.scroll_chapters(action)
            self.record(view, action)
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
                elif action not in {"dismiss", "minigame"}:
                    self.record(view)
                    raise RuntimeError(f"No transition after {action}")
        self.previous = action, self.snap, view
        self.wait_point = point
        self.spinning = action == "spin"
        self.phone.tap(point, action == "roll")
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--run", type=Path, default=Path("runs") / time.strftime("%Y%m%d-%H%M%S")
    )
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--capture", choices=["scrcpy", "adb"])
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--join", action="store_true", help="Include the ongoing run as attempt 1")
    parser.add_argument("--mode", choices=MODES, default="adventure")
    parser.add_argument("--frames", choices=("all", "context", "decisions"), default="context")
    parser.add_argument("--context-seconds", type=int, default=12)
    parser.add_argument("--level", type=int, default=82)
    args = parser.parse_args()
    if args.capture:
        os.environ["ROGUE_CAPTURE"] = args.capture
    run = None
    try:
        run = Run(args.run, args.codex, args.runs, mode=args.mode, level=args.level, join=args.join,
                  recorder=Recorder(args.frames, args.context_seconds))
        run.play()
    except Exception as exc:
        log_failure(args.run, "play" if run else "startup", exc)
        raise
    finally:
        if run:
            run.close()
