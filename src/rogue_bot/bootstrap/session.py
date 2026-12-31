"""Assemble the live adapters that do not participate in offline decision replay."""

import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path

from rogue_bot.adapters.codex import Settings
from rogue_bot.adapters.storage import journal
from rogue_bot.adapters.storage.daily import PatrolClock
from rogue_bot.application.daily import DailyRoutine
from rogue_bot.application.recognition import RecognitionService
from rogue_bot.application.session_journal import SessionJournal
from rogue_bot.bootstrap.config import Options, data_dir
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.series import CampaignActivity


def series_limit(options: Options) -> int | None:
    return options.bait_limit if options.mode == "fishing" else options.runs


@contextmanager
def open_history(folder: Path, options: Options) -> Generator[SessionJournal]:
    with closing(journal.open_journal(folder / "run.db")) as db:
        journal.bind_series(db, options.mode, options.level, series_limit(options))
        yield SessionJournal(db)


def create_recognition(game, recorder, history, *, allow_codex):
    routine = None
    if isinstance(game.activity, DailyActivity):
        patrol = PatrolClock(data_dir() / "daily.db", game.device.serial)
        routine = DailyRoutine(game, patrol, time.time)
    settings = (
        Settings.load() if allow_codex and isinstance(game.activity, CampaignActivity) else None
    )
    return RecognitionService(game, recorder, history, daily=routine, codex_settings=settings)
