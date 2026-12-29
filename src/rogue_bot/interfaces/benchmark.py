"""Replay recorded Codex decisions. Only --model sends masked copies to the CLI."""

import argparse
import json
import statistics
import subprocess
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from rogue_bot.adapters.codex import Settings, codex_executable, inspect_game
from rogue_bot.adapters.storage.queries import benchmark_snapshot, read_recorded_frame
from rogue_bot.adapters.vision.screens import local
from rogue_bot.application.planning import observed_view, policy_for
from rogue_bot.application.recognition import safe_model_view
from rogue_bot.application.replay import frame_path
from rogue_bot.domain.series import CampaignActivity, create_activity


class Sample(NamedTuple):
    row: int
    image: Path
    screen: str
    action: str | None
    owned: set[str]
    series: CampaignActivity


@dataclass
class Measurements:
    durations: list[float] = field(default_factory=list)
    matched: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def processed(self):
        return len(self.durations)

    @property
    def median(self):
        return statistics.median(self.durations) if self.durations else None


def samples(folder, selected):
    folder = folder.resolve()
    (mode, level, limit), rows = benchmark_snapshot(folder)
    series = create_activity(limit, mode=mode, level=level)
    if not isinstance(series, CampaignActivity):
        return
    policy = policy_for(series)
    for index, frame, raw, action, screen, phase in rows:
        if screen and frame and (not selected or index in selected):
            image = frame_path(folder, frame)
            snapshot = deepcopy(series)
            if phase:
                snapshot.phase = phase
            yield Sample(index, image, screen, action, snapshot.owned_skills, snapshot)
        if action:
            policy.confirm(json.loads(raw), action)


def recognize(sample, frame, settings, stats):
    series = sample.series
    if settings is None:
        view = local(frame, prefer_shop=series.prefer_shop)
    else:
        view = inspect_game(
            sample.image,
            sample.owned,
            series.phase,
            prefer_shop=series.prefer_shop,
            settings=settings,
            stats=stats,
        )
    if not view:
        return None, None
    # calls.screen stores the original answer before local safety checks.
    observation = view if settings is None else safe_model_view(view, frame)
    decision = policy_for(series).plan(observed_view(observation, frame))
    return view["screen"], decision.action


def measure(sample, settings, measurements):
    frame = read_recorded_frame(sample.image) if sample.image.is_file() else None
    if frame is None:
        measurements.skipped += 1
        return "missing or damaged PNG"
    stats = {}
    expected = sample.screen, sample.action
    start = time.monotonic()
    try:
        result = recognize(sample, frame, settings, stats)
        measurements.matched += result == expected
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        measurements.failed += 1
        result = type(exc).__name__
    elapsed = time.monotonic() - start
    measurements.durations.append(elapsed)
    return f"{result} logged {expected} {round(elapsed, 2)} {stats}"


def print_summary(name, measurements):
    median = measurements.median
    print(
        name,
        "median",
        round(median, 2) if median is not None else "no measurements",
        "selected",
        measurements.processed + measurements.skipped,
        "processed",
        measurements.processed,
        "skipped",
        measurements.skipped,
        "matched",
        measurements.matched,
        "/",
        measurements.processed,
        "errors",
        measurements.failed,
        flush=True,
    )


def benchmark(folder, selected, models, repeat):
    cases = list(samples(folder, selected))
    if not cases or selected - {case.row for case in cases}:
        raise ValueError("Select logged Codex calls by log.rowid")
    if models:
        print(
            subprocess.check_output(
                [codex_executable(), "--version"], text=True, timeout=10
            ).strip()
        )
    for name in models or ["local"]:
        settings = (
            replace(Settings.load(), model="" if name == "auto" else name) if models else None
        )
        measurements = Measurements()
        for _ in range(repeat):
            for case in cases:
                print(name, case.row, measure(case, settings, measurements), flush=True)
        print_summary(name, measurements)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rows", nargs="+", type=int, default=[])
    parser.add_argument(
        "--model",
        action="append",
        help="Send masked frames via Codex. Use auto for CLI default.",
    )
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    benchmark(args.folder, set(args.rows), args.model, args.repeat)
