"""Append-only snapshots, independent of series log retention."""

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from rogue_bot.domain.build import Stat, complete


@dataclass(frozen=True)
class BuildHistory:
    path: Path

    def save(self, serial: str, build: str, rows: list[Stat]):
        if not complete(rows):
            raise ValueError("Incomplete snapshot")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots(
                    id INTEGER PRIMARY KEY, serial TEXT NOT NULL, build TEXT NOT NULL,
                    observed_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS profile ON snapshots(serial,build,id);
                CREATE TABLE IF NOT EXISTS stats(
                    snapshot INTEGER REFERENCES snapshots(id), position INTEGER NOT NULL,
                    name TEXT NOT NULL, display TEXT NOT NULL, value REAL NOT NULL,
                    unit TEXT NOT NULL, PRIMARY KEY(snapshot,name)
                );
            """)
            key = db.execute(
                "INSERT INTO snapshots(serial,build,observed_at) VALUES (?,?,?)",
                (serial, build, time.time()),
            ).lastrowid
            db.executemany(
                "INSERT INTO stats VALUES (?,?,?,?,?,?)",
                [
                    (key, n, row.name, row.display, row.value, row.unit)
                    for n, row in enumerate(rows)
                ],
            )

    def latest(self, serial=None, build=None):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            snapshot = db.execute(
                """
                SELECT * FROM snapshots WHERE (? IS NULL OR serial=?) AND (? IS NULL OR build=?)
                ORDER BY id DESC LIMIT 1
            """,
                (serial, serial, build, build),
            ).fetchone()
            if snapshot is None:
                return None
            rows = db.execute(
                """
                SELECT name,display,value,unit FROM stats WHERE snapshot=? ORDER BY position
            """,
                (snapshot["id"],),
            )
            return {**snapshot, "stats": [dict(r) for r in rows]}
