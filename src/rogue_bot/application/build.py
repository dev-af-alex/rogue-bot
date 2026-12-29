"""Read-only equipment visit. No series, purchases, inventory taps or model calls."""

from rogue_bot.adapters.vision.entry import home_screen
from rogue_bot.adapters.vision.stats import details, equipment, parse_page, same_table
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.build import complete, merge_page


class ScanCancelled(Exception):
    pass


def scan(phone, cancel):
    def frame():
        if cancel.is_set():
            raise ScanCancelled
        return phone.frame()

    def verify(detector, expected, error):
        fresh = frame()
        if detector(fresh) != expected:
            raise RuntimeError(Message(error))
        return fresh

    def wait_for(detector, error):
        for _ in range(5):
            if found := detector(frame()):
                return found
        raise RuntimeError(Message(error))

    def tap(point):
        if not phone.tap(point, False, cancelled=cancel.is_set) or cancel.wait(0.45):
            raise ScanCancelled

    def home(image):
        return home_screen(image, include_energy=False)

    start = wait_for(home, "build_home")
    verify(home, start, "build_home")
    tap((85, 650))
    gear = wait_for(equipment, "build_gear")
    verify(equipment, gear, "build_gear")
    tap((209, 278 - gear.center))
    layout = wait_for(details, "build_stats")
    rows = []
    for _ in range(16):
        before = verify(details, layout, "build_stats")
        # Android inertia can outlast the swipe by several frames.
        for _ in range(12):
            current = verify(details, layout, "build_stats")
            if same_table(before, current, layout):
                break
            before = current
        else:
            raise RuntimeError(Message("build_stats"))
        try:
            rows = merge_page(rows, parse_page(before, layout))
        except ValueError as exc:
            raise RuntimeError(Message("build_stats")) from exc
        fresh = verify(details, layout, "build_stats")
        if not same_table(before, fresh, layout):
            raise RuntimeError(Message("build_stats"))
        if complete(rows):
            tap((159, 578 - layout.center))
            wait_for(equipment, "build_gear")
            verify(equipment, gear, "build_gear")
            tap((159, 650))
            wait_for(home, "build_home")
            return rows
        if not phone.scroll_stats(cancelled=cancel.is_set) or cancel.wait(2.8):
            raise ScanCancelled
    raise RuntimeError(Message("build_stats"))
