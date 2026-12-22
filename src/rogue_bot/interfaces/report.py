"""Read-only series timings. Include interrupted model calls without a log row."""

import argparse
import json
from pathlib import Path


def call_stats(db, start, end):
    return db.execute(
        """
        SELECT coalesce(screen, 'incomplete'), count(*), coalesce(sum(duration),0)
        FROM calls WHERE started BETWEEN ? AND ?
        GROUP BY screen ORDER BY sum(duration) DESC
    """,
        (start, end),
    ).fetchall()


def report(db, selected=None):
    if selected is None:
        print("Process launches (PID, run limit)")
        for pid, limit in db.execute("SELECT pid, requested FROM launches ORDER BY ts"):
            print(pid, limit if limit is not None else "until bait runs out")
        calls, seconds = db.execute(
            "SELECT count(*), coalesce(sum(duration),0) FROM calls"
        ).fetchone()
        print(f"Total Codex calls: {calls}, {seconds:.1f} s")
        for screen, count, duration in call_stats(db, 0, float("inf")):
            print(f"  {screen}: {count}, {duration:.1f} s")
    for frame, raw in db.execute(
        """
        SELECT frame,metrics FROM call_details LEFT JOIN timing USING(frame)
        WHERE ? IS NULL OR attempt=? ORDER BY frame
    """,
        (selected, selected),
    ):
        stats = json.loads(raw)
        if "turn.started" in stats and "answer" in stats:
            stats["turn_to_answer"] = round(stats["answer"] - stats["turn.started"], 3)
        print("Codex", frame, stats)
    print(
        "Run | stage | frames | capture | OCR | Codex | verification | total processing time (s)"
    )
    for attempt, phase, count, *stats in db.execute(
        """
        SELECT attempt, CASE WHEN action IN ('home','cast') THEN 'start' ELSE phase END AS stage,
            count(*), sum(capture), sum(local), sum(codex), sum(verify), sum(total)
        FROM timing JOIN log USING(frame)
        WHERE ? IS NULL OR attempt=?
        GROUP BY attempt, stage ORDER BY min(ts)
    """,
        (selected, selected),
    ):
        print(attempt, phase, count, *(round(x, 1) for x in stats))
    from rogue_bot.application.analytics import read_attempts

    for run in read_attempts(db, ""):
        attempt = run["number"]
        start = run["start"]
        end = run.get("end")
        result = run["result"]
        if selected is not None and attempt != selected:
            continue
        until = end or float("inf")
        breakdown = call_stats(db, start, until)
        calls = sum(row[1] for row in breakdown)
        duration = sum(row[2] for row in breakdown)
        restarts = db.execute(
            "SELECT count(*) FROM launches WHERE ts BETWEEN ? AND ?", (start, until)
        ).fetchone()[0]
        elapsed = f"{end - start:.1f} s" if end else "—"
        print(
            f"Run {attempt} · {result or 'no result'} · {elapsed} · "
            f"Restarts {restarts} · Codex {calls} ({duration:.1f} s)"
        )
        if selected is not None:
            for screen, count, duration in breakdown:
                print(f"  {screen}: {count}, {duration:.1f} s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--attempt", type=int)
    args = parser.parse_args()
    from rogue_bot.adapters.storage.journal import reader

    with reader(args.folder) as db:
        report(db, args.attempt)
