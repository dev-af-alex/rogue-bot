"""Read-only series timings. Include interrupted model calls without a log row."""

import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import median

from rogue_bot.application.analytics import call_rows, read_attempts


def call_stats(calls):
    counts = Counter()
    seconds = Counter()
    for duration, screen in calls:
        key = screen or "incomplete"
        counts[key] += 1
        seconds[key] += duration or 0
    return [(key, counts[key], duration) for key, duration in seconds.most_common()]


def step_details(db, selected):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='step_details'"
    ).fetchone():
        return
    reasons = Counter()
    transports = Counter()
    samples = defaultdict(list)

    for (raw,) in db.execute(
        """
        SELECT metrics FROM step_details JOIN timing USING(frame)
        WHERE ? IS NULL OR attempt=?
    """,
        (selected, selected),
    ):
        details = json.loads(raw)
        for key in (
            "entry_screen",
            "local",
            "recheck",
            "fallback_diff",
            "fishing",
            "daily",
            "recording",
        ):
            if key in details:
                samples[key].append(details[key])
        for stage in ("capture", "verification"):
            for metrics in details.get(stage, []):
                transports[stage, metrics["transport"]] += 1
                for key in ("focus", "frame_wait", "refocus"):
                    if key in metrics:
                        samples[f"{stage}.{key}"].append(metrics[key])
        if "shop_rejection" in details:
            reasons[details["shop_rejection"]] += 1
    for (stage, transport), count in sorted(transports.items()):
        print(f"Transport {stage} {transport} · {count} frames")
    for reason, count in reasons.most_common():
        print(f"Shop rejection {reason} · {count}")
    for stage, values in sorted(samples.items()):
        values.sort()
        count = len(values)
        p95 = values[ceil(0.95 * count) - 1]
        print(
            f"Step detail {stage} · {count} calls · {sum(values):.3f} s · "
            f"median {median(values) * 1000:.3f} ms · p95 {p95 * 1000:.3f} ms"
        )


def report(db, selected=None):
    launches = db.execute("SELECT ts,pid,requested FROM launches ORDER BY ts").fetchall()
    launch_times = [row[0] for row in launches]
    all_calls = call_rows(db).fetchall()
    if selected is None:
        print("Process launches (PID, run limit)")
        for _, pid, limit in launches:
            print(pid, limit if limit is not None else "until bait runs out")
        seconds = sum(duration or 0 for _, duration, _ in all_calls)
        print(f"Total Codex calls: {len(all_calls)}, {seconds:.1f} s")
        for screen, count, duration in call_stats((d, s) for _, d, s in all_calls):
            print(f"  {screen}: {count}, {duration:.1f} s")
    step_details(db, selected)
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
        "Run | stage | frames | capture | local processing | OCR (overlapping) | Codex | verification | total processing time (s)"
    )
    for attempt, phase, count, *stats in db.execute(
        """
        SELECT attempt, CASE WHEN action IN ('home','cast') THEN 'start' ELSE phase END AS stage,
            count(*), sum(capture), sum(local), coalesce(sum(ocr_timing.seconds),0), sum(codex), sum(verify), sum(total)
        FROM timing JOIN log USING(frame) LEFT JOIN ocr_timing USING(frame)
        WHERE ? IS NULL OR attempt=?
        GROUP BY attempt, stage ORDER BY min(ts)
    """,
        (selected, selected),
    ):
        print(attempt, phase, count, *(round(x, 1) for x in stats))
    attempts = read_attempts(db, "", calls=all_calls)
    for i, run in enumerate(attempts):
        attempt = run["number"]
        start = run["start"]
        end = run.get("end")
        result = run["result"]
        if selected is not None and attempt != selected:
            continue
        following = attempts[i + 1]["start"] if i + 1 < len(attempts) else float("inf")
        breakdown = call_stats(run["calls"])
        calls = len(run["calls"])
        duration = sum(row[2] for row in breakdown)
        stop = bisect_left(launch_times, following)
        if end is not None:
            stop = min(stop, bisect_right(launch_times, end))
        restarts = stop - bisect_left(launch_times, start)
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
