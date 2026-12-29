"""Append-only snapshots, independent of series log retention."""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from rogue_bot.domain.build import Stat, complete
from rogue_bot.domain.inventory import Inventory, validate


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
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='snapshots'").fetchone():
                return None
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

    def save_inventory(self, serial: str, build: str, inventory: Inventory):
        validate(inventory)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS inventories(
                    id INTEGER PRIMARY KEY, serial TEXT NOT NULL, build TEXT NOT NULL,
                    observed_at REAL NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS inventory_profile ON inventories(serial,build,id);
            """)
            db.execute(
                "INSERT INTO inventories(serial,build,observed_at,payload) VALUES (?,?,?,?)",
                (serial, build, time.time(), json.dumps(asdict(inventory), ensure_ascii=False)),
            )

    def latest_inventory(self, serial=None, build=None):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='inventories'"
            ).fetchone():
                return None
            snapshot = db.execute(
                """
                SELECT * FROM inventories WHERE (? IS NULL OR serial=?) AND (? IS NULL OR build=?)
                ORDER BY id DESC LIMIT 1
            """,
                (serial, serial, build, build),
            ).fetchone()
            if snapshot is None:
                return None
            data = dict(snapshot)
            data.update(json.loads(data.pop("payload")))
            return data

    def save_planner(self, snapshot):
        """Keep simulated and online data separate from measured device history."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS planner_snapshots(
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL, uid TEXT,
                    observed_at REAL NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS planner_profile ON planner_snapshots(source,uid,id);
            """)
            recorded = dict(snapshot, observed_at=time.time())
            db.execute(
                "INSERT INTO planner_snapshots(source,uid,observed_at,payload) VALUES(?,?,?,?)",
                (
                    snapshot["source"],
                    snapshot["uid"],
                    recorded["observed_at"],
                    json.dumps(recorded, allow_nan=False),
                ),
            )
            return recorded

    def latest_planner(self, source=None, uid=None):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='planner_snapshots'"
            ).fetchone():
                return None
            row = db.execute(
                """
                SELECT payload FROM planner_snapshots
                WHERE (? IS NULL OR source=?) AND (? IS NULL OR uid=?)
                ORDER BY id DESC LIMIT 1
            """,
                (source, source, uid, uid),
            ).fetchone()
            return json.loads(row[0]) if row else None
