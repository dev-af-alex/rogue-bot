"""Replay recorded Codex decisions. Only --model sends masked copies to the CLI."""

import argparse
import json
import statistics
import subprocess
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import cv2

from rogue_bot.adapters.codex import Settings, codex_executable, inspect_game
from rogue_bot.adapters.storage.journal import reader
from rogue_bot.adapters.vision.screens import local
from rogue_bot.application.context import apply_action
from rogue_bot.application.planning import plan
from rogue_bot.application.replay import frame_path
from rogue_bot.domain.series import create_activity


def samples(folder, selected):
    folder = folder.resolve()
    with reader(folder) as db:
        rows = db.execute("""
            SELECT log.rowid, frame, view, action, screen, phase
            FROM log LEFT JOIN calls USING(frame) LEFT JOIN timing USING(frame)
            WHERE action IS NOT NULL OR calls.screen IS NOT NULL
            ORDER BY log.ts, log.rowid
        """).fetchall()
        mode, level = db.execute("SELECT mode, level FROM settings WHERE id=1").fetchone()
        limit = db.execute(
            "SELECT requested FROM launches ORDER BY ts DESC LIMIT 1"
        ).fetchone()[0]
    series = create_activity(limit, mode=mode, level=level)
    for index, frame, raw, action, screen, phase in rows:
        if action == "join":
            series.apply(action)
            continue
        if screen and frame and (not selected or index in selected):
            image = frame_path(folder, frame)
            snapshot = deepcopy(series)
            snapshot.phase = phase
            yield (
                index,
                image,
                screen,
                action,
                snapshot.owned_skills,
                snapshot,
            )
        if action:
            view = json.loads(raw)
            apply_action(series, view, action)


def benchmark(folder, selected, models, repeat):
    cases = list(samples(folder.resolve(), selected))
    if not cases or selected - {case[0] for case in cases}:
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
        durations = []
        matched = failures = 0
        for _ in range(repeat):
            for index, image, screen, action, owned, series in cases:
                stats = {}
                raw = cv2.imread(str(image)) if image.is_file() else None
                if raw is None:
                    print(name, index, "missing or damaged PNG")
                    failures += 1
                    continue
                frame = cv2.resize(raw, (1272, 2772))
                start = time.monotonic()
                try:
                    if models:
                        view = inspect_game(
                            image,
                            owned,
                            series.phase,
                            prefer_shop=series.prefer_shop,
                            settings=settings,
                            stats=stats,
                        )
                    else:
                        view = local(frame, prefer_shop=series.prefer_shop)
                    result = (
                        (view["screen"], plan(view, series, owned, frame)[0])
                        if view
                        else (None, None)
                    )
                    matched += result == (screen, action)
                except (
                    ValueError,
                    RuntimeError,
                    OSError,
                    subprocess.SubprocessError,
                ) as exc:
                    failures += 1
                    result = type(exc).__name__
                durations.append(time.monotonic() - start)
                print(
                    name,
                    index,
                    result,
                    "logged",
                    (screen, action),
                    round(durations[-1], 2),
                    stats,
                    flush=True,
                )
        print(
            name,
            "median",
            round(statistics.median(durations) if durations else None, 2),
            "matched",
            matched,
            "/",
            len(durations),
            "errors",
            failures,
            flush=True,
        )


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
