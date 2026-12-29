"""The only write path for series history. A command without a receipt blocks automatic retries."""

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from rogue_bot.bootstrap.messages import Message

SCHEMA = 1


@contextmanager
def reader(folder):
    uri = (folder / "run.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
            raise ValueError(Message("journal_read"))
        yield db


def open_journal(path):
    db = sqlite3.connect(path, timeout=30)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA and (
            version or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        ):
            raise ValueError(Message("journal_write"))
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError(Message("wal"))
        if not version:
            create_schema(db)
        # Optional data for new observations. Version-one readers ignore this table.
        db.execute(
            "CREATE TABLE IF NOT EXISTS step_details(frame TEXT PRIMARY KEY, metrics TEXT)"
        )
        return db
    except BaseException:
        db.close()
        raise


def create_schema(db):
    db.executescript(f"""
            BEGIN;
            CREATE TABLE log (ts REAL NOT NULL,frame TEXT UNIQUE,view TEXT NOT NULL,action TEXT, image_required INTEGER NOT NULL);
            CREATE TABLE inputs (frame TEXT PRIMARY KEY, action TEXT NOT NULL, issued REAL NOT NULL, completed REAL);
            CREATE TABLE timing (frame TEXT PRIMARY KEY, attempt, phase, capture, local, codex, verify, total);
            CREATE TABLE ocr_timing (frame TEXT PRIMARY KEY, calls, hits, seconds);
            CREATE TABLE calls (frame TEXT PRIMARY KEY, started, duration, screen);
            CREATE TABLE call_details (frame TEXT PRIMARY KEY, metrics TEXT);
            CREATE TABLE launches (ts,pid,requested);
            CREATE TABLE settings (id INTEGER PRIMARY KEY,mode TEXT,level INTEGER);
            PRAGMA user_version={SCHEMA};
            COMMIT;
        """)


@dataclass(frozen=True)
class Observation:
    image: Path
    view: dict
    action: str | None
    required: bool
    attempt: int
    phase: str
    durations: tuple[float, float, float, float, float]
    ocr: dict
    details: dict | None = None


def bind_series(db, mode, level, count):
    previous = db.execute("SELECT mode,level FROM settings WHERE id=1").fetchone()
    if previous and previous != (mode, level):
        raise ValueError(Message("mode"))
    limit = db.execute("SELECT requested FROM launches LIMIT 1").fetchone()
    if mode != "fishing" and limit and count != limit[0]:
        raise ValueError(Message("run_limit"))
    if input_pending(db):
        raise RuntimeError(Message("input_unknown"))
    db.execute("INSERT OR IGNORE INTO settings VALUES (1,?,?)", (mode, level))


def launch(db, count, joined):
    with db:
        if joined:
            db.execute(
                "INSERT INTO log VALUES (?,NULL,?,'join',0)",
                (time.time(), json.dumps({"screen": "join"})),
            )
        db.execute("INSERT INTO launches VALUES (?,?,?)", (time.time(), os.getpid(), count))


def confirm_interruption(db, *, attempt):
    """Record an operator-confirmed lost start while holding the device lock.

    Never called by automatic recovery. The attempt number guards against a
    stale confirmation after a different start or result has been recorded.
    """
    with db:
        db.execute("BEGIN IMMEDIATE")
        if input_pending(db):
            raise RuntimeError(Message("input_unknown"))
        row = db.execute("""
            SELECT mode, requested,
                   (SELECT count(*) FROM log WHERE action='home'),
                   (SELECT count(*) FROM log WHERE action IN ('victory','defeat','interrupted')),
                   (SELECT action FROM log WHERE action IN
                    ('home','join','victory','defeat','interrupted','done') ORDER BY rowid DESC LIMIT 1)
            FROM settings CROSS JOIN launches ORDER BY launches.rowid DESC LIMIT 1
        """).fetchone()
        if (
            not row
            or row[0] not in {"adventure", "elite"}
            or not 1 <= attempt <= row[1]
            or row[2:] != (attempt, attempt - 1, "home")
        ):
            raise ValueError(Message("resume_run"))
        db.execute(
            "INSERT INTO log VALUES (?,NULL,?,'interrupted',0)",
            (time.time(), json.dumps({"screen": "interrupted", "attempt": attempt})),
        )


def actions(db):
    for raw, action in db.execute(
        "SELECT view,action FROM log WHERE action IS NOT NULL ORDER BY rowid"
    ):
        yield json.loads(raw), action


def input_pending(db):
    return (
        db.execute("SELECT 1 FROM inputs WHERE completed IS NULL LIMIT 1").fetchone()
        is not None
    )


def begin_input(db, frame, action):
    with db:
        db.execute("INSERT INTO inputs VALUES (?,?,?,NULL)", (frame, action, time.time()))


def cancel_input(db, frame):
    with db:
        db.execute("DELETE FROM inputs WHERE frame=? AND completed IS NULL", (frame,))


def begin_call(db, frame):
    with db:
        db.execute("INSERT INTO calls VALUES (?,?,NULL,NULL)", (frame, time.time()))


def end_call(db, frame, stats, duration, screen):
    with db:
        db.execute("INSERT INTO call_details VALUES (?,?)", (frame, json.dumps(stats)))
        db.execute(
            "UPDATE calls SET duration=?,screen=? WHERE frame=?", (duration, screen, frame)
        )


def append(db, event):
    frame = event.image.name
    now = time.time()
    with db:
        db.execute(
            "INSERT INTO log VALUES (?,?,?,?,?)",
            (now, frame, json.dumps(event.view), event.action, event.required),
        )
        db.execute(
            "INSERT INTO timing VALUES (?,?,?,?,?,?,?,?)",
            (frame, event.attempt, event.phase, *event.durations),
        )
        db.execute(
            "INSERT INTO ocr_timing VALUES (?,?,?,?)",
            (frame, event.ocr["calls"], event.ocr["hits"], event.ocr["seconds"]),
        )
        if event.details:
            db.execute(
                "INSERT INTO step_details VALUES (?,?)",
                (frame, json.dumps(event.details, separators=(",", ":"))),
            )
        if event.action:
            db.execute("UPDATE inputs SET completed=? WHERE frame=?", (now, frame))


def has_history(db):
    return db.execute("SELECT 1 FROM log LIMIT 1").fetchone() is not None


def journal_key(folder, db):
    info = (folder / "run.db").stat()
    settings = db.execute("SELECT mode,level FROM settings").fetchone()
    return folder, info.st_dev, info.st_ino, settings


def can_extend(db, log):
    # A replaced/truncated journal or a backwards wall clock needs a full sort.
    if not log.last_row:
        return True
    return db.execute(
        """SELECT EXISTS(SELECT 1 FROM log WHERE rowid=? AND ts=?)
        AND NOT EXISTS(SELECT 1 FROM log WHERE rowid>? AND ts<?)""",
        (log.last_row, log.last_time, log.last_row, log.last_time),
    ).fetchone()[0]
