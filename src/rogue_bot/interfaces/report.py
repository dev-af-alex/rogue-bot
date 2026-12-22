"""Read-only series timings. Include interrupted model calls without a log row."""

import argparse
import json
from pathlib import Path


def call_stats(db, start, end):
    return db.execute(
        """
        SELECT coalesce(screen, 'незавершённый'), count(*), coalesce(sum(duration),0)
        FROM calls WHERE started BETWEEN ? AND ?
        GROUP BY screen ORDER BY sum(duration) DESC
    """,
        (start, end),
    ).fetchall()


def report(db, selected=None):
    if selected is None:
        print("Запуски процесса (PID, лимит забегов)")
        for pid, limit in db.execute("SELECT pid, requested FROM launches ORDER BY ts"):
            print(pid, limit)
        calls, seconds = db.execute(
            "SELECT count(*), coalesce(sum(duration),0) FROM calls"
        ).fetchone()
        print(f"Всего вызовов Codex: {calls}, {seconds:.1f} с")
        for screen, count, duration in call_stats(db, 0, float("inf")):
            print(f"  {screen}: {count}, {duration:.1f} с")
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
    print("Забег | этап | кадров | захват | OCR | Codex | проверка | обработка всего, с")
    for attempt, phase, count, *stats in db.execute(
        """
        SELECT attempt, CASE WHEN action='home' THEN 'start' ELSE phase END AS stage,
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
        elapsed = f"{end - start:.1f} с" if end else "—"
        print(
            f"Забег {attempt} · {result or 'нет результата'} · {elapsed} · перезапусков {restarts} · Codex {calls} ({duration:.1f} с)"
        )
        if selected is not None:
            for screen, count, duration in breakdown:
                print(f"  {screen}: {count}, {duration:.1f} с")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--attempt", type=int)
    args = parser.parse_args()
    from rogue_bot.adapters.storage.journal import reader

    with reader(args.folder) as db:
        report(db, args.attempt)
