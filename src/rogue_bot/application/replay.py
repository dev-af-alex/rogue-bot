"""Audit recorded decisions without connecting to a phone or a model."""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2

from rogue_bot.adapters.storage.journal import reader
from rogue_bot.adapters.vision import fishing
from rogue_bot.adapters.vision.entry import entry_screen
from rogue_bot.adapters.vision.screens import local
from rogue_bot.application.session import plan
from rogue_bot.application.skills import update_skills
from rogue_bot.domain.series import Series


def frame_path(folder, name):
    path = (folder / name).resolve()
    if path.parent != folder.resolve() or path.suffix != ".png":
        raise ValueError("Invalid journal frame path")
    return path


def replay(folder, *, check_ocr=False):
    counts = Counter()
    owned = set()
    with reader(folder) as db:
        mode, level = db.execute("SELECT mode,level FROM settings").fetchone()
        limit = db.execute("SELECT requested FROM launches LIMIT 1").fetchone()[0]
        rows = db.execute(
            "SELECT frame,view,action,image_required FROM log ORDER BY rowid"
        ).fetchall()
    series = Series(limit, mode=mode, level=level)
    for name, raw, action, required in rows:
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
                    if mode == "fishing":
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
                predicted = plan(view, series, owned, None)[0]
                counts["matched" if predicted == action else "review"] += 1
                if predicted != action:
                    print(name, action, "=>", predicted)
        if action:
            series.apply(action, view.get("map_name"))
            if action == "home":
                owned.clear()
            update_skills(owned, view, action)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ocr", action="store_true", help="Also rerun OCR on retained images")
    args = parser.parse_args()
    print(dict(replay(args.folder, check_ocr=args.ocr)))
