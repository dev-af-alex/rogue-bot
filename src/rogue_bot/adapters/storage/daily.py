"""Small cross-series cache. A timer reading is not a claim receipt."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class PatrolClock:
    path: Path
    serial: str

    def start_time(self, now):
        if not self.path.exists():
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT last_claim, observed_at, seconds FROM patrol WHERE serial=?",
                (self.serial,),
            ).fetchone()
        if not row:
            return None
        last_claim, observed_at, seconds = row
        # Recheck Quick Patrol on a new local day, or after a clock rollback.
        if observed_at > now or date.fromtimestamp(observed_at) != date.fromtimestamp(now):
            return None
        estimate = observed_at - seconds
        return estimate if last_claim is None else max(last_claim, estimate)

    def record_claim(self, now, seconds):
        self._record(now, seconds, now - seconds)

    def record_timer(self, now, seconds):
        self._record(now, seconds, None)

    def _record(self, now, seconds, last_claim):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS patrol(
                    serial TEXT PRIMARY KEY, last_claim REAL, observed_at REAL, seconds INTEGER
                )
            """)
            db.execute(
                """
                INSERT INTO patrol VALUES (?,?,?,?)
                ON CONFLICT(serial) DO UPDATE SET
                    last_claim=CASE WHEN excluded.observed_at < patrol.observed_at
                        THEN excluded.last_claim
                        ELSE coalesce(excluded.last_claim, patrol.last_claim) END,
                    observed_at=excluded.observed_at, seconds=excluded.seconds
            """,
                (self.serial, last_claim, now, seconds),
            )
