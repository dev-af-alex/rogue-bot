"""Re-run local recognition and the policy against an existing session without ADB."""

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

import cv2

from bot import FINISH, decide, update_skills
from strategy import always_take_shop
from vision import local


def replay(folder):
    counts = Counter()
    owned = set()
    with sqlite3.connect(f"file:{folder}/run.db?mode=ro", uri=True) as db:
        prefer_shop = False
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
        ).fetchone():
            settings = db.execute(
                "SELECT mode,level FROM settings WHERE id=1"
            ).fetchone()
            if settings:
                prefer_shop = always_take_shop(*settings)
        rows = db.execute("SELECT frame,view,action FROM log ORDER BY ts").fetchall()
    for filename, raw, action in rows:
        logged = json.loads(raw)
        if "stale" in logged:
            continue
        frame = cv2.imread(str(folder / filename))
        result = local(cv2.resize(frame, (1272, 2772)), prefer_shop=prefer_shop)
        if action == "home":
            owned.clear()
        if result and result["screen"] in FINISH:
            predicted = result["screen"]
        elif result and result["screen"] == "home" and action in (None, "done"):
            predicted = action
        else:
            predicted = (
                decide(result, owned, prefer_shop=prefer_shop) if result else None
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
            update_skills(owned, result or logged, action)
    print(dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    replay(parser.parse_args().folder)
