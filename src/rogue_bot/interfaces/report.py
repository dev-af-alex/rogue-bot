"""Read-only series timings. Include interrupted model calls without a log row."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import median

from rogue_bot.adapters.storage import queries
from rogue_bot.adapters.storage.journal import reader
from rogue_bot.application.analytics import read_attempts


def call_stats(calls):
    counts = Counter()
    seconds = Counter()
    for duration, screen in calls:
        key = screen or "incomplete"
        counts[key] += 1
        seconds[key] += duration or 0
    return [(key, counts[key], duration) for key, duration in seconds.most_common()]


def step_details(metrics):
    reasons = Counter()
    transports = Counter()
    samples = defaultdict(list)

    for details in metrics:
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
            for reading in details.get(stage, []):
                transports[stage, reading["transport"]] += 1
                for key in ("focus", "frame_wait", "refocus"):
                    if key in reading:
                        samples[f"{stage}.{key}"].append(reading[key])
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


def process_summary(launches, calls):
    print("Process launches (PID, run limit)")
    for _, pid, limit in launches:
        print(pid, limit if limit is not None else "until bait runs out")
    seconds = sum(call.duration or 0 for call in calls)
    print(f"Total Codex calls: {len(calls)}, {seconds:.1f} s")
    for screen, count, duration in call_stats((c.duration, c.screen) for c in calls):
        print(f"  {screen}: {count}, {duration:.1f} s")


def call_details(metrics):
    for frame, stats in metrics:
        if "turn.started" in stats and "answer" in stats:
            stats["turn_to_answer"] = round(stats["answer"] - stats["turn.started"], 3)
        print("Codex", frame, stats)


def stage_timings(rows):
    print(
        "Run | stage | frames | capture | local processing | OCR (overlapping) | Codex | verification | total processing time (s)"
    )
    for attempt, phase, count, *stats in rows:
        print(attempt, phase, count, *(round(x, 1) for x in stats))


def restart_count(launch_times, run, following):
    # Launches lack a log link. Only use timestamps inside a valid interval.
    start = run["start"]
    if following < start or ("end" in run and run["seconds"] is None):
        return "—"
    stop = bisect_left(launch_times, following)
    if "end" in run:
        stop = min(stop, bisect_right(launch_times, run["end"]))
    return stop - bisect_left(launch_times, start)


def attempt_summary(attempts, launches, selected):
    launch_times = sorted(row[0] for row in launches)
    for i, run in enumerate(attempts):
        attempt = run["number"]
        if selected is not None and attempt != selected:
            continue
        following = attempts[i + 1]["start"] if i + 1 < len(attempts) else float("inf")
        breakdown = call_stats(run["calls"])
        calls = len(run["calls"])
        duration = sum(row[2] for row in breakdown)
        restarts = restart_count(launch_times, run, following)
        elapsed = f"{run['seconds']:.1f} s" if run["seconds"] is not None else "—"
        print(
            f"Run {attempt} · {run['result'] or 'no result'} · {elapsed} · "
            f"Restarts {restarts} · Codex {calls} ({duration:.1f} s)"
        )
        if selected is not None:
            for screen, count, duration in breakdown:
                print(f"  {screen}: {count}, {duration:.1f} s")


def report(db, selected=None):
    launches = queries.launches(db)
    calls = queries.model_calls(db)
    if selected is None:
        process_summary(launches, calls)
    step_details(queries.step_metrics(db, selected))
    call_details(queries.call_metrics(db, selected))
    stage_timings(queries.stage_totals(db, selected))
    attempt_summary(read_attempts(db, "", calls=calls), launches, selected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--attempt", type=int)
    args = parser.parse_args()

    with reader(args.folder) as db:
        report(db, args.attempt)
