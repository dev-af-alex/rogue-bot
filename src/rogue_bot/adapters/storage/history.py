import json
import sqlite3
import time
from dataclasses import dataclass
from enum import StrEnum, auto
from pathlib import Path
from tempfile import NamedTemporaryFile

from rogue_bot.adapters.storage.journal import can_extend, input_pending, journal_key, reader
from rogue_bot.bootstrap.config import Options


def latest_folder(root):
    latest = max(root.glob("*/run.db"), key=lambda p: p.stat().st_mtime_ns, default=None)
    return latest.parent if latest else None


def analytics_revision(folder, status):
    if not folder or not (folder / "run.db").is_file():
        return None
    with reader(folder) as db:
        result = db.execute("""
            SELECT rowid,frame FROM log
            WHERE action IN ('victory','defeat','caught','escaped','done')
            ORDER BY rowid DESC LIMIT 1
        """).fetchone()
    return folder, result, status in {"error", "stopped"}


class ResumeIssue(StrEnum):
    NO_ACTIONS = auto()
    FINISHED = auto()
    INPUT_UNKNOWN = auto()
    JOURNAL_ERROR = auto()
    MISSING_RECORDING = auto()
    INVALID_RECORDING = auto()


@dataclass(frozen=True)
class ResumeCheck:
    options: Options | None
    issue: ResumeIssue | None = None


def save_recording(folder: Path, options: Options):
    """Replace only the recording settings. Codex and power permissions are per launch."""
    payload = options.model_dump_json(include={"frames", "context_seconds", "release_rare"})
    replace_recording(folder, payload.encode("utf-8"))


def replace_recording(folder: Path, payload: bytes):
    file = NamedTemporaryFile("wb", dir=folder, delete=False)
    pending = Path(file.name)
    try:
        with file:
            file.write(payload)
        pending.replace(folder / "recording.json")
    finally:
        pending.unlink(missing_ok=True)


def _with_recording(folder, options):
    try:
        settings = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
        return ResumeCheck(
            Options(
                **{
                    **options.model_dump(),
                    "frames": settings["frames"],
                    "release_rare": settings.get("release_rare", False),
                    "context_seconds": settings["context_seconds"],
                }
            )
        )
    except FileNotFoundError:
        return ResumeCheck(options, ResumeIssue.MISSING_RECORDING)
    except KeyError, TypeError, OSError, ValueError:
        return ResumeCheck(options, ResumeIssue.INVALID_RECORDING)


def check_resume(folder: Path) -> ResumeCheck:
    try:
        with reader(folder) as db:
            if input_pending(db):
                return ResumeCheck(None, ResumeIssue.INPUT_UNKNOWN)
            row = db.execute("""
                SELECT mode,level,requested,EXISTS(SELECT 1 FROM log WHERE action='join'),
                    (SELECT action FROM log WHERE action IS NOT NULL AND
                        (mode='daily' OR action IN
                        ('home','join','victory','defeat','interrupted','aim','cast','caught','escaped','done'))
                        ORDER BY rowid DESC LIMIT 1)
                FROM settings CROSS JOIN launches ORDER BY launches.rowid DESC LIMIT 1
            """).fetchone()
            if not row or row[4] is None:
                return ResumeCheck(None, ResumeIssue.NO_ACTIONS)
            if row[4] == "done":
                return ResumeCheck(None, ResumeIssue.FINISHED)
            options = Options(
                mode=row[0],
                level=row[1],
                runs=1 if row[0] == "fishing" else row[2],
                bait_limit=row[2] if row[0] == "fishing" else None,
                join=bool(row[3]),
            )
    except sqlite3.Error, OSError, ValueError:
        return ResumeCheck(None, ResumeIssue.JOURNAL_ERROR)
    return _with_recording(folder, options)


def saved_options(folder):
    return check_resume(folder).options


def recent(folder, *, cache=None):
    with reader(folder) as db:
        previous = None
        if cache is not None:
            identity = journal_key(folder, db)
            if identity == cache.identity and can_extend(db, cache):
                previous = cache.result
        offset = previous["cursor"] if previous else 0
        launch = db.execute(
            "SELECT requested,mode FROM launches CROSS JOIN settings ORDER BY launches.rowid DESC LIMIT 1"
        ).fetchone()
        starts, wins, finished = db.execute(
            """
            SELECT count(*) FILTER (WHERE action IN ('home','join','cast')),
                   count(*) FILTER (WHERE action='victory'),
                   count(*) FILTER (WHERE action IN ('victory','defeat','caught','escaped'))
            FROM log WHERE rowid > ?
        """,
            (offset,),
        ).fetchone()
        if previous:
            totals = previous["stats"]
            starts += totals["starts"]
            wins += totals["wins"]
            finished += totals["finished"]
        calls = db.execute("SELECT count(*) FROM calls").fetchone()[0]
        rows = db.execute(
            """
            SELECT time(ts,'unixepoch','localtime'),view,action,frame,rowid,ts
            FROM log WHERE rowid > ? ORDER BY rowid DESC LIMIT 200
        """,
            (offset,),
        ).fetchall()
        history = [(ts, json.loads(view), action) for ts, view, action, *_ in rows]
        if previous:
            history.extend(previous["history"][: 200 - len(history)])
        if cache is not None:
            cache.identity = identity if launch else None
            if rows:
                cache.last_row, cache.last_time = rows[0][4:]
            elif not previous:
                cache.last_row = cache.last_time = 0
        return dict(
            stats=dict(
                starts=starts,
                wins=wins,
                finished=finished,
                limit=launch[0],
                calls=calls,
                mode=launch[1],
            )
            if launch
            else None,
            history=history,
            frame=rows[0][3] if rows else previous["frame"] if previous else None,
            **({"cursor": cache.last_row} if cache is not None else {}),
        )


class HistoryCache:
    """Share one journal read between viewers without holding a SQLite transaction."""

    def __init__(self):
        self.key = self.result = self.identity = None
        self.last_row = self.last_time = 0
        self.expires = 0

    def read(self, folder, active, load):
        def stamp(name):
            try:
                info = (folder / name).stat()
            except FileNotFoundError:
                return None
            return info.st_mtime_ns, info.st_size

        key = folder, active, stamp("run.db"), stamp("run.db-wal"), stamp("recording.json")
        now = time.monotonic()
        # Periodically recheck external writes even on coarse file timestamps.
        if key != self.key or now >= self.expires:
            self.result = load()
            self.key = key
            self.expires = now + 2
        return self.result
