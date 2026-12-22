from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rogue_bot.application.session import Run


def make_session(case):
    folder = Path(case.enterContext(TemporaryDirectory()))
    with patch("rogue_bot.application.session.lock_phone"):
        run = Run(folder, False, phone=Mock())
    case.addCleanup(run.close)
    return run
