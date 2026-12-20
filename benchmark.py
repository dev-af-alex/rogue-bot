"""Replay recorded Codex decisions. Only --model sends masked copies to the CLI."""

import argparse
import json
import sqlite3
import statistics
import subprocess
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import cv2

from bot import Series, plan, restore_map_name, update_skills
from codex_bridge import Settings, codex_executable, inspect_game
from vision import local


def samples(folder, selected):
    with closing(
        sqlite3.connect((folder / "run.db").resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        rows = db.execute("""
            SELECT log.rowid, frame, view, action, screen, phase
            FROM log LEFT JOIN calls USING(frame) LEFT JOIN timing USING(frame)
            ORDER BY log.ts
        """).fetchall()
        mode, level = db.execute(
            "SELECT mode, level FROM settings WHERE id=1"
        ).fetchone()
        limit = db.execute(
            "SELECT requested FROM launches ORDER BY ts DESC LIMIT 1"
        ).fetchone()[0]
    series = Series(limit, mode=mode, level=level)
    owned = set()
    for index, frame, raw, action, screen, phase in rows:
        if action == "join":
            series.apply(action)
            continue
        image = (folder / frame).resolve()
        if image.parent != folder or image.suffix != ".png":
            raise ValueError("Invalid journal frame path")
        if screen and (not selected or index in selected):
            yield (
                index,
                image,
                screen,
                action,
                owned.copy(),
                replace(series, phase=phase),
            )
        if action:
            if action == "home":
                owned.clear()
            view = json.loads(raw)
            series.apply(action, restore_map_name(view, action, image))
            update_skills(owned, view, action)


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
            replace(Settings.load(), model="" if name == "auto" else name)
            if models
            else None
        )
        durations = []
        matched = failures = 0
        for _ in range(repeat):
            for index, image, screen, action, owned, series in cases:
                stats = {}
                frame = cv2.resize(cv2.imread(str(image)), (1272, 2772))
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
            round(statistics.median(durations), 2),
            "matched",
            matched,
            "/",
            len(durations),
            "errors",
            failures,
            flush=True,
        )


if __name__ == "__main__":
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
    folder = args.folder.resolve()
    from launcher import configure_windows

    configure_windows()
    benchmark(folder, set(args.rows), args.model, args.repeat)
