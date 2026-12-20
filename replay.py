"""Re-run local recognition and the policy against an existing session without ADB."""

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

import cv2

from bot import FINISH, Series, decide, restore_map_name, update_skills
from vision import local


def replay(folder):
    counts = Counter()
    owned = set()
    series = Series(1)
    with sqlite3.connect(f"file:{folder}/run.db?mode=ro", uri=True) as db:
        rows = db.execute("SELECT frame,view,action FROM log ORDER BY ts").fetchall()
    for filename, raw, action in rows:
        if action == "join":
            series.apply(action)
            continue
        logged = json.loads(raw)
        if "stale" in logged:
            continue
        frame = cv2.imread(str(folder / filename))
        result = local(cv2.resize(frame, (1272, 2772)), prefer_shop=series.prefer_shop)
        if action == "home":
            owned.clear()
        if result and result["screen"] in FINISH:
            predicted = result["screen"]
        elif result and result["screen"] == "home" and action in (None, "done"):
            predicted = action
        else:
            predicted = (
                decide(result, owned, prefer_shop=series.prefer_shop)
                if result
                else None
            )
        if not result or result["screen"] == "settling":
            counts["requires vision"] += 1
        elif result["screen"] != logged["screen"] or predicted != action:
            counts["review"] += 1
            print(
                filename,
                logged,
                action,
                "=>",
                result,
                predicted,
                flush=True,
            )
        else:
            counts["matched"] += 1
        if action:
            series.apply(action, restore_map_name(logged, action, folder / filename))
            update_skills(owned, result or logged, action)
    print(dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    replay(parser.parse_args().folder)
