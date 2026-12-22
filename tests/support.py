from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rogue_bot.application.session import Run
from rogue_bot.application.skills import policy
from rogue_bot.domain import decisions

decide = partial(decisions.decide, skills=policy())
target = partial(decisions.target, skills=policy())


def make_session(case):
    folder = Path(case.enterContext(TemporaryDirectory()))
    with patch("rogue_bot.application.session.lock_phone"):
        run = Run(folder, False, phone=Mock())
    case.addCleanup(run.close)
    return run
