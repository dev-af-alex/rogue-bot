import json
import sqlite3

from rogue_bot.adapters.storage.journal import reader
from rogue_bot.bootstrap.config import Options


def latest_folder(root):
    latest = max(root.glob("*/run.db"), key=lambda p: p.stat().st_mtime_ns, default=None)
    return latest.parent if latest else None


def saved_options(folder):
    try:
        with reader(folder) as db:
            if db.execute("SELECT 1 FROM inputs WHERE completed IS NULL").fetchone():
                return None
            row = db.execute("""
                SELECT mode,level,requested,EXISTS(SELECT 1 FROM log WHERE action='join')
                FROM settings CROSS JOIN launches
                WHERE (SELECT action FROM log WHERE action IN
                    ('home','join','victory','defeat','interrupted','aim','cast','caught','escaped','done') ORDER BY rowid DESC LIMIT 1)
                    IN ('join','home','victory','defeat','interrupted','aim','cast','caught','escaped')
                ORDER BY launches.ts DESC LIMIT 1
            """).fetchone()
            if row:
                options = Options(
                    mode=row[0],
                    level=row[1],
                    runs=1 if row[0] == "fishing" else row[2],
                    join=bool(row[3]),
                )
                config = folder / "recording.json"
                try:
                    settings = json.loads(config.read_text(encoding="utf-8"))
                    options = Options(
                        **{
                            **options.model_dump(),
                            "frames": settings["frames"],
                            "release_rare": settings.get("release_rare", False),
                            "context_seconds": settings["context_seconds"],
                        }
                    )
                except KeyError, TypeError, OSError, ValueError:
                    pass
                return options
    except sqlite3.Error, ValueError:
        return None


def recent(folder):
    with reader(folder) as db:
        launch = db.execute(
            "SELECT requested,mode FROM launches CROSS JOIN settings ORDER BY launches.rowid DESC LIMIT 1"
        ).fetchone()
        starts, wins, finished = db.execute("""
            SELECT count(*) FILTER (WHERE action IN ('home','join','cast')),
                   count(*) FILTER (WHERE action='victory'),
                   count(*) FILTER (WHERE action IN ('victory','defeat'))
            FROM log
        """).fetchone()
        calls = db.execute("SELECT count(*) FROM calls").fetchone()[0]
        rows = db.execute(
            "SELECT time(ts,'unixepoch','localtime'),view,action,frame FROM log ORDER BY rowid DESC LIMIT 200"
        ).fetchall()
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
            history=[(ts, json.loads(view), action) for ts, view, action, _ in rows],
            frame=rows[0][3] if rows else None,
        )
