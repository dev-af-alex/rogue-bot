"""Translate a verified gesture to the appropriate device operation."""

from collections.abc import Callable
from typing import assert_never

from rogue_bot.adapters.vision.fishing import (
    CAST_STRIP,
    REEL_LABEL,
    aim_started,
    cast_marker,
    casting_scale,
    line_sample,
)
from rogue_bot.application.commands import (
    Cast,
    Gesture,
    Hold,
    NotSent,
    Reel,
    ScrollChapters,
    ScrollDaily,
    Sent,
    Tap,
)


def send_gesture(phone, command: Gesture, cancelled: Callable[[], bool]) -> Sent | NotSent:
    match command:
        case Reel(point, rates):
            samples = phone.reel(point, rates, line_sample, cancelled)
            # Even zero samples can mean the touch started and was released.
            return NotSent.CANCELLED if samples is None else Sent(tuple(samples))
        case Cast(point, at):
            sent = phone.cast(point, at, cancelled, casting_scale, CAST_STRIP, cast_marker)
            if sent is False and not cancelled():
                return NotSent.MISSED_CAST
        case ScrollDaily("scroll_modes"):
            sent = phone.send_input(
                "swipe", "916", "2180", "916", "650", "495", cancelled=cancelled
            )
        case ScrollDaily():
            sent = phone.send_input(
                "swipe", "452", "1980", "452", "750", "460", cancelled=cancelled
            )
        case ScrollChapters(direction):
            sent = phone.scroll_chapters(direction, cancelled=cancelled)
        case Hold(point, duration_ms):
            sent = phone.hold(point, duration_ms, cancelled=cancelled)
        case Tap("aim", point):
            sent = phone.aim(point, REEL_LABEL, aim_started, cancelled)
        case Tap(_, point):
            sent = phone.tap(point, False, cancelled=cancelled)
        case _:
            assert_never(command)
    if sent is False:
        return NotSent.CANCELLED
    if sent is not True:
        raise RuntimeError("Invalid gesture receipt")
    return Sent()
