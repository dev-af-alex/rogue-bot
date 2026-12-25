"""Latest confirmed readings by local alias. Independent of series journals."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from rogue_bot.domain.account import AccountContext, ObservedValue


@dataclass(frozen=True)
class AccountStore:
    path: Path

    def load(self, alias):
        account = AccountContext(alias)
        if not alias or not self.path.exists():
            return account
        with closing(sqlite3.connect(self.path)) as db:
            for kind, world, value, stamp, source in db.execute(
                "SELECT kind, world, value, observed_at, source FROM observations WHERE account=?",
                (alias,),
            ):
                if kind == "energy":
                    account.last_energy = ObservedValue(value, stamp, source)
                elif kind == "chapter":
                    account.chapters[world] = value
        return account

    def save(self, alias, readings):
        if not alias or not readings:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS observations (
                    account TEXT NOT NULL, kind TEXT NOT NULL, world TEXT NOT NULL,
                    value INTEGER NOT NULL, observed_at REAL NOT NULL, source TEXT NOT NULL,
                    PRIMARY KEY (account,kind,world)
                )
            """)
            db.executemany(
                """
                INSERT INTO observations VALUES (?,?,?,?,?,?)
                ON CONFLICT(account,kind,world) DO UPDATE SET
                    value=excluded.value, observed_at=excluded.observed_at, source=excluded.source
                WHERE excluded.observed_at >= observations.observed_at
            """,
                [
                    (alias, key, world, item.value, item.observed_at, item.source)
                    for key, world, item in readings
                ],
            )
