"""Typed gestures for the automatic input boundary, independent of ADB and SQLite."""

from dataclasses import dataclass
from enum import Enum, auto
from typing import Literal

from rogue_bot.domain.decisions import Decision
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.modes import SCROLL
from rogue_bot.domain.policies import Activity

type Point = tuple[int, int]
type LineSample = tuple[float, str | None, int | None]


@dataclass(frozen=True)
class Wait:
    reason: str | None = None


@dataclass(frozen=True)
class Uncertain:
    reason: str


@dataclass(frozen=True)
class RecordOnly:
    action: Literal["done", "patrol_reset"]


@dataclass(frozen=True)
class Tap:
    action: str
    point: Point


@dataclass(frozen=True)
class Hold:
    point: Point
    duration_ms: int
    action = "roll"


@dataclass(frozen=True)
class ScrollChapters:
    action: Literal["earlier", "later"]
    point = None


@dataclass(frozen=True)
class ScrollDaily:
    action: Literal["scroll_coins", "scroll_modes"]
    point = None


@dataclass(frozen=True)
class Cast:
    point: Point
    at: float
    action = "cast"


@dataclass(frozen=True)
class Reel:
    point: Point
    rates: dict[str, float]
    action = "reel"


type Gesture = Tap | Hold | ScrollChapters | ScrollDaily | Cast | Reel


def command_for(
    decision: Decision, activity: Activity, cast_at: float | None = None
) -> RecordOnly | Gesture:
    action, point = decision
    if action in ("done", "patrol_reset"):
        return RecordOnly(action)
    if action in ("scroll_coins", "scroll_modes"):
        return ScrollDaily(action)
    if action in SCROLL:
        return ScrollChapters(action)
    if not action or point is None:
        raise ValueError("A gesture requires a decision and a target")
    if action == "roll":
        return Hold(point, 1250)
    if action == "cast":
        if not isinstance(activity, FishingActivity) or cast_at is None:
            raise ValueError("A cast requires a verified deadline")
        return Cast(point, cast_at)
    if action == "reel":
        if not isinstance(activity, FishingActivity):
            raise ValueError("A reel requires an active fishing line")
        return Reel(point, activity.context.line.rates)
    return Tap(action, point)


class NotSent(Enum):
    CANCELLED = auto()
    MISSED_CAST = auto()


@dataclass(frozen=True)
class Sent:
    samples: tuple[LineSample, ...] = ()

    def observation(self, view: dict) -> dict:
        if not self.samples:
            return view
        origin = self.samples[0][0]
        return {
            **view,
            "hold_ms": round((self.samples[-1][0] - origin) * 1000),
            "samples": [
                (round(ts - origin, 3), color, level) for ts, color, level in self.samples
            ],
        }
