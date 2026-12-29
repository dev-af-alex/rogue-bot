"""Read consistent snapshots of local series, without touching phone or images."""

import json
import math
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from threading import Lock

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
    mode, level = db.execute("SELECT mode,level FROM settings").fetchone()
    return {
        chapter_name(mode, level, json.loads(raw))
        for (raw,) in db.execute("SELECT view FROM log WHERE action IN ('home','join','cast')")
    }


@dataclass
class AttemptLog:
    # Only the append-only log and its timing rows can be reused. Calls can
    # change independently, including while a frame has no log entry yet.
    attempts: list = field(default_factory=list)
    current: dict | None = None
    last_row: int = 0
    last_time: float = float("-inf")


def call_rows(db):
    return db.execute("SELECT started,duration,screen FROM calls ORDER BY started,rowid")


def read_attempts(db, name, log=None, *, calls=None):
    log = log or AttemptLog()
    mode, level = db.execute("SELECT mode,level FROM settings").fetchone()
    attempts = log.attempts
    current = log.current
    for ts, raw, action, number, phase, *times in db.execute(
        """
        SELECT ts,view,action,attempt,phase,capture,local,codex,verify,total
        FROM log LEFT JOIN timing USING(frame)
        WHERE log.rowid>? AND (action IN ('home','join','cast') OR phase='playing')
        ORDER BY ts,log.rowid
    """,
        (log.last_row,),
    ):
        log.last_time = max(log.last_time, ts)
        view = json.loads(raw)
        if action in {"home", "join", "cast"}:
            chapter = chapter_name(mode, level, view)
            current = {
                "series": name,
                "number": 1 if action == "join" else number,
                "partial": action == "join",
                "chapter": chapter,
                "start": ts,
                "result": None,
                "seconds": None,
                "skills": set(),
                "picks": [],
                "stats": Counter(),
                "frames": [],
                "calls": [],
            }
            attempts.append(current)
            if action == "join":
                continue
        if current is None or current["number"] != number:
            continue
        screen = "stale" if "stale" in view else view.get("screen", "unknown")
        current["frames"].append((screen, times))
        if action:
            before = current["skills"].copy()
            update_skills(current["skills"], view, action)
            current["picks"].extend(sorted(current["skills"] - before))
            if action == "stat":
                current["stats"][view.get("stat") or "?"] += 1
            if action in FINISH or (mode == "fishing" and action in RESULTS):
                current["result"] = action
                current["seconds"] = round(ts - current["start"], 1)
                current["end"] = ts
                current = None
    log.current = current
    latest = db.execute("SELECT rowid,ts FROM log ORDER BY rowid DESC LIMIT 1").fetchone()
    if latest:
        log.last_row, stamp = latest
        log.last_time = max(log.last_time, stamp)
    # Read calls once. A call exactly at the next start belongs to that attempt.
    calls = iter(call_rows(db) if calls is None else calls)
    call = next(calls, None)
    for i, item in enumerate(attempts):
        following = attempts[i + 1]["start"] if i + 1 < len(attempts) else float("inf")
        end = item.get("end", following)
        item["calls"] = []
        while call and call[0] < following:
            started, duration, screen = call
            if item["start"] <= started <= end:
                item["calls"].append((duration, screen))
            call = next(calls, None)
    return attempts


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
    return attempts, series, sorted(chapters), skipped


def summarize(root, run="", *, cache=None):
    chapter = ""
    if run.startswith("chapter:"):
        chapter, run = run[8:], ""
    attempts, series, chapters, skipped = collect(root, run, cache=cache)
    if chapter:
        attempts = [r for r in attempts if r["chapter"] == chapter]
    return aggregate(attempts, series, chapters, skipped)


def reports(root, *, cache=None):
    """Prepare every selectable view from the same journal snapshot."""
    attempts, series, chapters, skipped = collect(root, cache=cache)
    groups = {name: [] for name in series}
    groups.update({"chapter:" + chapter: [] for chapter in chapters})
    for item in attempts:
        groups[item["series"]].append(item)
        groups["chapter:" + item["chapter"]].append(item)
    groups[""] = attempts
    return {scope: aggregate(rows, series, chapters, skipped) for scope, rows in groups.items()}


def aggregate(attempts, series, chapters, skipped):
    attempts = [item.copy() for item in attempts]
    stages = defaultdict(list)
    screens = defaultdict(list)
    model = defaultdict(list)
    played, won = Counter(), Counter()
    durations = []
    wins = pending = 0
    for item in attempts:
        skills = item["skills"] = sorted(item["skills"])
        if item["result"] and not item["partial"]:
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
        "wins": wins,
        "finished": len(durations),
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
