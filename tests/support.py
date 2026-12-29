from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from rogue_bot.application.session import Run
from rogue_bot.application.skills import policy
from rogue_bot.domain import decisions

decide = partial(decisions.decide, skills=policy())
target = partial(decisions.target, skills=policy())


class Clock:
    def __init__(self, now=0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_session(case, *, clock=None):
    folder = Path(case.enterContext(TemporaryDirectory()))
    with patch("rogue_bot.application.session.lock_phone"):
        run = Run(folder, False, phone=Mock(), clock=clock)
    case.addCleanup(run.close)
    return run


def fishing_scale(needle, *, bright=True):
    frame = np.zeros((2772, 1272, 3), np.uint8)
    frame[2250:2300, 540:580] = (23, 204, 254)
    strip = frame[1812:2028:2, 312:960:2]
    strip[10:90, 190:280] = (0, 198, 43)
    if bright:
        strip[10:90, 221:242] = (0, 243, 54)
    strip[10:90, needle - 2 : needle + 3] = (0, 198, 254)
    return frame
