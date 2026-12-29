"""Audit recorded decisions without connecting to a phone or a model."""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2

from rogue_bot.adapters.storage.journal import reader
from rogue_bot.adapters.vision import daily, fishing
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import local
from rogue_bot.application.context import apply_action
from rogue_bot.application.planning import plan
from rogue_bot.domain.series import create_activity


def frame_path(folder, name):
    path = (folder / name).resolve()
    if path.parent != folder or path.suffix != ".png":
        raise ValueError("Invalid journal frame path")
    return path


def journal_rows(folder, upper):
    # The log is append-only. Close each read transaction before decoding frames.
    last = 0
    while last < upper:
        with reader(folder) as db:
            rows = db.execute(
                """SELECT rowid,frame,view,action,image_required FROM log
                WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT 512""",
                (last, upper),
            ).fetchall()
        if not rows:
            raise ValueError("Journal changed during replay")
        for last, frame, raw, action, required in rows:
            yield frame, raw, action, required


def replay(folder, *, check_ocr=False):
    folder = folder.resolve()
    counts = Counter()
    with reader(folder) as db:
        mode, level = db.execute("SELECT mode,level FROM settings").fetchone()
        limit = db.execute("SELECT requested FROM launches LIMIT 1").fetchone()[0]
        upper = db.execute("SELECT coalesce(max(rowid),0) FROM log").fetchone()[0]
    series = create_activity(limit, mode=mode, level=level)
    for name, raw, action, required in journal_rows(folder, upper):
        view = json.loads(raw)
        if name:
            counts["observations"] += 1
            path = frame_path(folder, name)
            frame = None
            if not path.is_file():
                counts["missing" if required else "omitted"] += 1
            elif check_ocr:
                image = cv2.imread(str(path))
                if image is None:
                    counts["damaged"] += 1
                else:
                    frame = cv2.resize(image, (1272, 2772))
                    if mode == "daily":
                        local_view = daily.detect(frame, series)
                    elif mode == "fishing":
                        local_view = fishing.detect(frame, series.phase)
                        if view.get("grade") and fishing.grade(frame) == view["grade"]:
                            local_view = {"screen": "wait"}
                    else:
                        local_view = (
                            entry_screen(frame, level) if series.phase != "playing" else None
                        )
                        local_view = local_view or local(frame, prefer_shop=series.prefer_shop)
                    match = local_view and local_view.get("screen") == view.get("screen")
                    counts["ocr_matched" if match else "ocr_review"] += 1
            if action:
                predicted = plan(view, series, series.owned_skills, None)[0]
                counts["matched" if predicted == action else "review"] += 1
                if predicted != action:
                    print(name, action, "=>", predicted)
        if action:
            apply_action(series, view, action)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ocr", action="store_true", help="Also rerun OCR on retained images")
    args = parser.parse_args()
    print(dict(replay(args.folder, check_ocr=args.ocr)))
