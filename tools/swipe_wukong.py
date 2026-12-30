"""Development only. Compare guarded swipes against v5 and the step 9 pilot."""

import argparse
import json
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.domain.time_attack import SWIPE_QUEUES_MS, Controls, _forecast, intersects
from tools.audit_wukong import chosen, forecast, replay
from tools.compare_wukong import differences, interval
from tools.confirm_wukong import PILOTS
from tools.evaluate_mixed_wukong import validate
from tools.trial_wukong import sha

VARIANTS = {
    **PILOTS,
    "guarded": replace(PILOTS["waves"], swipe_guard=True),
    "no_exits": Controls(swipe_guard=True, blink=True),
}


class Review:
    """Keep the preceding eight observations for inspection after a confirmed flash."""

    def __init__(self):
        self.previous = deque(maxlen=8)
        self.windows = {}
        self.totals = defaultdict(Counter)

    def __call__(self, row, frame, decisions, flash):
        if flash:
            self.windows[row["frame_id"]] = [
                dict(before_ms=round(1000 * (frame.capture - capture)), **step)
                for capture, step in self.previous
                if step
            ]
        step = {}
        self.previous.append((frame.capture, step))
        if not decisions:
            return
        planning = row["planning"]
        counts = defaultdict(Counter)
        for _, ms, hits in forecast(frame, planning, *decisions.values()):
            counts[ms].update(dict(zip(decisions, hits, strict=True)))
        step.update(
            frame=row["frame_id"],
            warnings=bool(frame.arena.warnings),
            offset=[
                a - b
                for a, b in zip(decisions["current"].origin, frame.arena.hero, strict=True)
            ],
        )
        hazards = [
            _forecast(frame.arena, frame.shots, frame.enemies, planning + q / 1000)
            for q in SWIPE_QUEUES_MS
        ]
        for name, decision in decisions.items():
            total = self.totals[name]
            total["decisions"] += 1
            total["changed"] += decision.path[:1] != decisions["current"].path[:1]
            total["better"] += counts[700][name] < counts[700]["current"]
            total["worse"] += counts[700][name] > counts[700]["current"]
            for ms, group in counts.items():
                total[f"hits_{ms}"] += group[name]
            delta = decision.path[0] if decision.path else (0, 0)
            visible = sum(intersects(frame.arena.hero, delta, h) for h in hazards)
            total["visible_hits_0"] += visible
            step[name] = dict(
                move=chosen(frame, decision),
                guard=decision.guard,
                projected=counts[0][name],
                visible=visible,
            )


def recorded(directory, policy, variants):
    review = Review()
    result = replay(directory, policy, variants, "current", observe=review)
    if result["issues"] or not review.totals:
        raise ValueError(f"Cannot reproduce control: {result['issues']}")
    return dict(
        samples_sha256=sha(directory / "samples.jsonl"),
        totals=review.totals,
        windows=review.windows,
        guards=result["guards"],
        timings_ms=result["timings_ms"],
    )


def run(job):
    index, wave, ms, profile, weights, name = job
    row = validate(
        DodgePolicy.load(BytesIO(weights)),
        index,
        profile,
        wave,
        protection=ms,
        controls=VARIANTS[name],
    )
    row.pop("changes")
    return dict(name=name, **row)


def validation(split, weights, workers):
    folds = split["folds"]
    cases = [(1, 1000), *((w, ms) for w in (6, 12, 13, 18, 24) for ms in (1000, 450))]
    jobs = [
        (i, wave, ms, folds[i % len(folds)]["profile"], weights, name)
        for wave, ms in cases
        for i in range(30)
        for name in VARIANTS
    ]
    with ProcessPoolExecutor(workers) as pool:
        runs = list(pool.map(run, jobs))
    summary = {}
    for wave, ms in cases:
        section = summary[f"{wave}/{ms}"] = {}
        rows = [r for r in runs if r["wave"] == wave and r["protection_ms"] == ms]
        baseline = [r for r in rows if r["name"] == "current"]
        for name in VARIANTS:
            group = [r for r in rows if r["name"] == name]
            pairs = list(zip(baseline, group, strict=True))
            section[name] = dict(
                damage=sum(r["damage"] for r in group),
                deaths=sum(r["died"] for r in group),
                worst_p99_ms=max(r["p99"] for r in group),
                paired=differences(pairs)
                if wave == 1
                else interval([b["damage"] - a["damage"] for a, b in pairs]),
            )
    return dict(summary=summary, runs=runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("weights", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--recording", type=Path, help="Replay a control log instead of simulation"
    )
    args = parser.parse_args()
    split = json.loads(args.split.read_bytes())
    report = dict(
        actor_sha256=sha(args.weights),
        split_id=split["split_id"],
        pilots={k: asdict(v) for k, v in VARIANTS.items()},
    )
    if args.recording:
        report.update(
            recorded(args.recording, DodgePolicy.load(args.weights), report["pilots"])
        )
    else:
        report.update(validation(split, args.weights.read_bytes(), args.workers))
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
