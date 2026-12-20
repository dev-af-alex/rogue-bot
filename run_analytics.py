"""Read consistent snapshots of local series, without touching phone or images."""

import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from statistics import median

from bot import FINISH, update_skills


def distribution(values):
    ordered = sorted(values)
    return {
        "count": len(values),
        "total": round(sum(values), 2),
        "median": round(median(ordered), 2),
        "p95": round(ordered[math.ceil(len(values) * 0.95) - 1], 2),
    }


def read_series(path):
    attempts = []
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)
    ) as db:
        db.execute("BEGIN")
        mode, level = db.execute("SELECT mode,level FROM settings").fetchone()
        current = None
        for ts, raw, action, number, phase, *times in db.execute("""
            SELECT ts,view,action,attempt,phase,capture,local,codex,verify,total
            FROM log LEFT JOIN timing USING(frame)
            WHERE action IN ('home','join') OR phase='playing' ORDER BY ts,log.rowid
        """):
            view = json.loads(raw)
            if action in {"home", "join"}:
                chapter = (
                    f"Elite · {level}"
                    if mode == "elite"
                    else "Adventure · " + (view.get("chapter") or "—")
                )
                current = {
                    "series": path.parent.name,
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
                if action in FINISH:
                    current["result"] = action
                    current["seconds"] = round(ts - current["start"], 1)
                    current["end"] = ts
                    current = None
        # A call can be recorded before its frame, or interrupted before logging.
        for item, following in zip(attempts, attempts[1:] + [None]):
            end = item.pop("end", following["start"] if following else float("inf"))
            item["calls"] = db.execute(
                "SELECT duration,screen FROM calls WHERE started>=? AND started<=?",
                (item["start"], end),
            ).fetchall()
    return attempts


def summarize(root, run="", *, extra=None):
    chapter = ""
    if run.startswith("chapter:"):
        chapter, run = run[8:], ""
    journals = {p.parent.name: p for p in root.glob("*/run.db")}
    if extra and extra.resolve() != root.resolve():
        for path in extra.glob("*/run.db"):
            journals.setdefault(path.parent.name, path)
    series = sorted(journals, reverse=True)[:30]
    attempts = []
    skipped = 0
    for name in series:
        try:
            attempts.extend(reversed(read_series(journals[name])))
        except (
            sqlite3.Error,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            skipped += 1
    chapters = sorted({r["chapter"] for r in attempts})
    if run:
        attempts = [r for r in attempts if r["series"] == run]
    if chapter:
        attempts = [r for r in attempts if r["chapter"] == chapter]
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
            if item["result"] == "victory":
                wins += 1
                won.update(skills)
        frames = item.pop("frames")
        item["frames"] = len(frames)
        item["p95"] = distribution([t[-1] for _, t in frames])["p95"] if frames else None
        for screen, times in frames:
            screens[screen].append(times[-1])
            for name, value in zip(
                ("capture", "local", "codex", "verify", "total"), times
            ):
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
