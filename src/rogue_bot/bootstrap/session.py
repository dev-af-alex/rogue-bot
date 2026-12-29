"""Assemble the live adapters that do not participate in offline decision replay."""

import time

from rogue_bot.adapters.codex import Settings
from rogue_bot.adapters.storage.daily import PatrolClock
from rogue_bot.application.daily import DailyRoutine
from rogue_bot.application.recognition import RecognitionService
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.series import CampaignActivity


def create_recognition(game, recorder, db, *, allow_codex):
    routine = None
    if isinstance(game.activity, DailyActivity):
        patrol = PatrolClock(data_dir() / "daily.db", game.device.serial)
        routine = DailyRoutine(game, patrol, time.time)
    settings = (
        Settings.load() if allow_codex and isinstance(game.activity, CampaignActivity) else None
    )
    return RecognitionService(game, recorder, db, daily=routine, codex_settings=settings)
