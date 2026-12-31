"""Read consistent snapshots of local series, without touching phone or images."""

import math
import re
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from threading import Lock

from rogue_bot.adapters.storage import queries
from rogue_bot.adapters.storage.journal import can_extend, journal_key, reader
from rogue_bot.application.skills import update_skills
from rogue_bot.domain.fishing import RESULTS
from rogue_bot.domain.series import FINISH


def distribution(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return {
        "count": len(values),
        "total": round(sum(values), 2),
        "median": round(median, 2),
        "p95": round(ordered[math.ceil(len(values) * 0.95) - 1], 2),
    }


def chapter_name(mode, level, view):
    if mode == "fishing":
        return "Fishing Journey"
    if mode == "elite":
        return f"Elite · {level}"
    return "Adventure · " + (view.get("chapter") or "—")


def chapter_index(db):
    mode, level = queries.settings(db)
    return {chapter_name(mode, level, view) for view in queries.starting_views(db)}


@dataclass
class BaitBalance:
    start: int | None = None
    end: int | None = None
    spent: int = 0
    exchanged: int = 0

    def record(self, view, action):
        if self.start is None and not self.spent and not self.exchanged and action != "done":
            self.start = view.get("bait")
        if action == "cast":
            self.spent += 1
        # Only the reward receipt confirms a purchase. Selecting Max can be cancelled.
        elif action == "claim_bait":
            self.exchanged += view.get("quantity", 1)
        elif action == "done":
            self.end = view.get("bait")

    def rewards(self):
        # A committed cast costs one bait. Ignore incomplete or inconsistent balances.
        if self.start is None or self.end is None:
            return None
        gain = self.end - self.start + self.spent - self.exchanged
        return gain if gain >= 0 else None


def record_cast(cast, view, action):
    if view.get("grade") in ("Perfect", "Good"):
        cast["grade"] = view["grade"]
    if view.get("rarity"):
        cast["rarity"] = view["rarity"]
    if view.get("reason") == "release_rare":
        cast["planned"] = True
    if action == "escaped":
        cast["released"] = cast.get("planned", False)
    if action == "caught":
        cast["fish"] = view.get("fish")
        if match := re.fullmatch(r"([0-9]+)\s*kg", view.get("weight") or ""):
            cast["kg"] = int(match[1])


def fishing_summary(attempts, balances):
    casts = [item for item in attempts if "fishing" in item]
    if not casts:
        return None
    runs = [balances[name] for name in {item["series"] for item in casts}]
    caught = [item["fishing"] for item in casts if item["result"] == "caught"]
    grades = Counter(item["fishing"].get("grade") for item in casts)
    released = sum(item["fishing"]["released"] for item in casts)
    weights = [fish["kg"] for fish in caught if "kg" in fish]
    rewards = [run.rewards() for run in runs]
    return {
        "casts": len(casts),
        "perfect": grades["Perfect"],
        "good": grades["Good"],
        "caught": len(caught),
        "released": released,
        "lost": sum(item["result"] == "escaped" for item in casts) - released,
        "kg": sum(weights),
        "weighed": len(weights),
        "start": runs[0].start if len(runs) == 1 else None,
        "end": runs[0].end if len(runs) == 1 else None,
        "exchanged": sum(run.exchanged for run in runs),
        "rewards": sum(rewards) if None not in rewards else None,
    }


@dataclass
class AttemptLog:
    # Only the append-only log and its timing rows can be reused. Calls can
    # change independently, including while a frame has no log entry yet.
    attempts: list = field(default_factory=list)
    current: dict | None = None
    last_row: int = 0
    last_time: float = float("-inf")
    clock_changed: bool = False
    bait: BaitBalance = field(default_factory=BaitBalance)

    def start(self, series, chapter, number, stamp, *, partial, fishing=False):
        self.current = {
            "series": series,
            "number": 1 if partial else number,
            "partial": partial,
            "chapter": chapter,
            "start": stamp,
            "result": None,
            "seconds": None,
            "skills": set(),
            "picks": [],
            "stats": Counter(),
            "frames": [],
            "calls": [],
        }
        if fishing:
            self.current["fishing"] = {"released": False}
        self.attempts.append(self.current)
        self.clock_changed = False

    def _active_attempt(self) -> dict:
        if self.current is None:
            raise RuntimeError("No active attempt in the journal")
        return self.current

    def record(self, view, action, times):
        current = self._active_attempt()
        screen = "stale" if "stale" in view else view.get("screen", "unknown")
        current["frames"].append((screen, times))
        if "fishing" in current:
            record_cast(current["fishing"], view, action)
            return
        if action:
            before = current["skills"].copy()
            update_skills(current["skills"], view, action)
            current["picks"].extend(sorted(current["skills"] - before))
            if action == "stat":
                current["stats"][view.get("stat") or "?"] += 1

    def finish(self, result, stamp):
        current = self._active_attempt()
        current["result"] = result
        current["end"] = stamp
        if not self.clock_changed:
            current["seconds"] = round(stamp - current["start"], 1)
        self.current = None


def attach_calls(attempts, calls):
    # Link by frame whenever possible. A call interrupted before the log write
    # has only a wall-clock timestamp. Never guess across reversed start times.
    indexed = {attempt["number"]: attempt for attempt in attempts}
    starts = [attempt["start"] for attempt in attempts]
    ordered = all(a <= b for a, b in zip(starts, starts[1:]))
    for attempt in attempts:
        attempt["calls"] = []
    for call in calls:
        if call.phase not in (None, "playing"):
            continue
        attempt = indexed.get(call.attempt)
        if call.attempt is None and ordered:
            position = bisect_right(starts, call.started) - 1
            if position >= 0:
                candidate = attempts[position]
                if call.started <= candidate.get("end", float("inf")):
                    attempt = candidate
        if attempt:
            attempt["calls"].append((call.duration, call.screen))


def read_attempts(db, name, log=None, *, calls=None):
    log = log or AttemptLog()
    mode, level = queries.settings(db)
    results = RESULTS if mode == "fishing" else FINISH
    for stamp, view, action, number, times in queries.attempt_rows(
        db, log.last_row, fishing=mode == "fishing"
    ):
        if stamp < log.last_time:
            log.clock_changed = True
        log.last_time = stamp
        if mode == "fishing" and action:
            log.bait.record(view, action)
        if action in {"home", "join", "cast"}:
            chapter = chapter_name(mode, level, view)
            log.start(
                name,
                chapter,
                number,
                stamp,
                partial=action == "join",
                fishing=mode == "fishing",
            )
            if action == "join":
                continue
        if log.current is None or log.current["number"] != number:
            continue
        log.record(view, action, times)
        if action in results:
            log.finish(action, stamp)
    if latest := queries.latest_row(db):
        log.last_row, log.last_time = latest
    attach_calls(log.attempts, queries.model_calls(db) if calls is None else calls)
    return log.attempts


class AnalyticsCache:
    """Panel-local, bounded cache. Never retain SQLite connections between requests."""

    def __init__(self):
        self.lock = Lock()
        self.logs = {}

    def summarize(self, root, run=""):
        with self.lock:
            return summarize(root, run, cache=self.logs)

    def reports(self, root):
        with self.lock:
            return reports(root, cache=self.logs)


def collect(root, run="", *, cache=None):
    series = sorted((p.parent.name for p in root.glob("*/run.db")), reverse=True)[:30]
    attempts = []
    balances = {}
    skipped = 0
    chapters = set()
    for name in series:
        folder = root / name
        try:
            with reader(folder) as db:
                if run and name != run:
                    chapters.update(chapter_index(db))
                    continue
                log = AttemptLog()
                if cache is not None:
                    key = journal_key(folder, db)
                    old = cache.pop(name, None)
                    if old and old[0] == key and can_extend(db, old[1]):
                        log = old[1]
                parsed = read_attempts(db, name, log)
                if parsed and "fishing" in parsed[0]:
                    balances[name] = log.bait
                if cache is not None:
                    cache[name] = (key, log)
                chapters.update(item["chapter"] for item in parsed)
                attempts.extend(
                    dict(item, picks=item["picks"].copy(), stats=item["stats"].copy())
                    for item in reversed(parsed)
                )
        except (
            sqlite3.Error,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            skipped += 1
    if cache is not None:
        # Keep the newest journals within a fixed observation budget.
        remaining = 100_000
        for name in sorted(list(cache), reverse=True):
            rows = cache[name][1].last_row
            if name not in series or rows > remaining:
                del cache[name]
            else:
                remaining -= rows
    return attempts, series, sorted(chapters), skipped, balances


def summarize(root, run="", *, cache=None):
    chapter = ""
    if run.startswith("chapter:"):
        chapter, run = run[8:], ""
    attempts, series, chapters, skipped, balances = collect(root, run, cache=cache)
    if chapter:
        attempts = [r for r in attempts if r["chapter"] == chapter]
    return aggregate(attempts, series, chapters, skipped, balances)


def reports(root, *, cache=None):
    """Prepare every selectable view from the same journal snapshot."""
    attempts, series, chapters, skipped, balances = collect(root, cache=cache)
    groups = {name: [] for name in series}
    groups.update({"chapter:" + chapter: [] for chapter in chapters})
    for item in attempts:
        groups[item["series"]].append(item)
        groups["chapter:" + item["chapter"]].append(item)
    groups[""] = attempts
    return {
        scope: aggregate(rows, series, chapters, skipped, balances)
        for scope, rows in groups.items()
    }


def aggregate(attempts, series, chapters, skipped, balances=None):
    attempts = [item.copy() for item in attempts]
    stages = defaultdict(list)
    screens = defaultdict(list)
    model = defaultdict(list)
    played, won = Counter(), Counter()
    durations = []
    finished = wins = pending = 0
    for item in attempts:
        if "fishing" in item:
            item["fishing"] = item["fishing"].copy()
            item["fishing"].pop("planned", None)
        skills = item["skills"] = sorted(item["skills"])
        if item["result"] and not item["partial"]:
            finished += 1
            if item["seconds"] is not None:
                durations.append(item["seconds"])
            played.update(skills)
            if item["result"] in {"victory", "caught"}:
                wins += 1
                won.update(skills)
        frames = item.pop("frames")
        item["frames"] = len(frames)
        item["p95"] = distribution([t[-1] for _, t in frames])["p95"] if frames else None
        for screen, times in frames:
            screens[screen].append(times[-1])
            for name, value in zip(("capture", "local", "codex", "verify", "total"), times):
                if value or name not in ("codex", "verify"):
                    stages[name].append(value)
        calls = item.pop("calls")
        item["calls"] = len(calls)
        item["codex"] = round(sum(d or 0 for d, _ in calls), 1)
        for duration, screen in calls:
            if duration is None:
                pending += 1
            else:
                model[screen or "unknown"].append(duration)

    def breakdown(groups):
        return {key: distribution(values) for key, values in groups.items()}

    return {
        "series": series,
        "chapters": chapters,
        "skipped": skipped,
        "attempts": attempts,
        "fishing": fishing_summary(attempts, balances) if balances else None,
        "wins": wins,
        "finished": finished,
        "pending": pending,
        "duration": distribution(durations) if durations else None,
        "skills": [
            {"name": name, "count": count, "wins": won[name]}
            for name, count in played.most_common()
        ],
        "stages": breakdown(stages),
        "screens": breakdown(screens),
        "model": breakdown(model),
    }
