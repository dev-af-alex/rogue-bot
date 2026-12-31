"""Read-only projections of an append-only series journal."""

import json
from typing import NamedTuple

from rogue_bot.adapters.storage.journal import journal_key, reader


class ModelCall(NamedTuple):
    started: float
    duration: float | None
    screen: str | None
    attempt: int | None
    phase: str | None


def settings(db):
    row = db.execute("SELECT mode,level FROM settings WHERE id=1").fetchone()
    if not row:
        raise ValueError("Missing journal settings")
    return row


def series_parameters(db):
    mode, level = settings(db)
    launch = db.execute("SELECT requested FROM launches ORDER BY rowid LIMIT 1").fetchone()
    if not launch:
        raise ValueError("Missing journal launch")
    return mode, level, launch[0]


def latest_row(db):
    return db.execute("SELECT rowid,ts FROM log ORDER BY rowid DESC LIMIT 1").fetchone()


def replay_snapshot(folder):
    with reader(folder) as db:
        latest = latest_row(db)
        return series_parameters(db), latest[0] if latest else 0, journal_key(folder, db)


def read_recorded_frame(path):
    """Decode a stored preview at recognition size, skipping unreadable PNGs."""
    import cv2

    try:
        image = cv2.imread(str(path))
        return cv2.resize(image, (1272, 2772)) if image is not None else None
    except cv2.error:
        return None


def journal_rows(folder, upper, *, identity=None):
    # Finish each transaction before decoding any PNGs. Rowids can have gaps.
    last = 0
    while last < upper:
        with reader(folder) as db:
            if identity is not None and journal_key(folder, db) != identity:
                raise ValueError("Journal replaced during replay")
            rows = db.execute(
                """SELECT rowid,frame,view,action,image_required FROM log
                WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT 512""",
                (last, upper),
            ).fetchall()
        if not rows:
            raise ValueError("Journal changed during replay")
        for last, frame, raw, action, required in rows:
            yield frame, json.loads(raw), action, required


def benchmark_snapshot(folder):
    # Capture actions and mutable call metadata in one consistent snapshot.
    with reader(folder) as db:
        rows = db.execute("""
            SELECT log.rowid, frame, view, action, screen, phase
            FROM log LEFT JOIN calls USING(frame) LEFT JOIN timing USING(frame)
            WHERE action IS NOT NULL OR calls.screen IS NOT NULL
            ORDER BY log.rowid
        """).fetchall()
        return series_parameters(db), rows


def starting_views(db):
    for (raw,) in db.execute("SELECT view FROM log WHERE action IN ('home','join','cast')"):
        yield json.loads(raw)


def attempt_rows(db, after, *, fishing=False):
    for stamp, raw, action, number, *times in db.execute(
        """
        SELECT ts,view,action,attempt,capture,local,codex,verify,total
        FROM log LEFT JOIN timing USING(frame)
        WHERE log.rowid>? AND (action IN ('home','join','cast') OR phase='playing'
                               OR (? AND action IS NOT NULL))
        ORDER BY log.rowid
        """,
        (after, fishing),
    ):
        yield stamp, json.loads(raw), action, number, times


def model_calls(db):
    return [
        ModelCall(*row)
        for row in db.execute("""
            SELECT started,duration,screen,attempt,phase
            FROM calls LEFT JOIN timing USING(frame)
            ORDER BY started,calls.rowid
        """)
    ]


def launches(db):
    return db.execute("SELECT ts,pid,requested FROM launches ORDER BY rowid").fetchall()


def step_metrics(db, selected):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='step_details'"
    ).fetchone():
        return
    for (raw,) in db.execute(
        """
        SELECT metrics FROM step_details JOIN timing USING(frame)
        WHERE ? IS NULL OR attempt=?
        """,
        (selected, selected),
    ):
        yield json.loads(raw)


def call_metrics(db, selected):
    for frame, raw in db.execute(
        """
        SELECT frame,metrics FROM call_details LEFT JOIN timing USING(frame)
        WHERE ? IS NULL OR attempt=? ORDER BY frame
        """,
        (selected, selected),
    ):
        yield frame, json.loads(raw)


def stage_totals(db, selected):
    return db.execute(
        """
        SELECT attempt, CASE WHEN action IN ('home','cast') THEN 'start' ELSE phase END AS stage,
            count(*), sum(capture), sum(local), coalesce(sum(ocr_timing.seconds),0),
            sum(codex), sum(verify), sum(total)
        FROM timing JOIN log USING(frame) LEFT JOIN ocr_timing USING(frame)
        WHERE ? IS NULL OR attempt=?
        GROUP BY attempt, stage ORDER BY min(log.rowid)
        """,
        (selected, selected),
    )
