"""Read-only Shuriken inventory visit, separate from battle automation."""

from dataclasses import replace

from rogue_bot.adapters.vision import inventory as vision
from rogue_bot.application.build import ScanCancelled, Visit, home
from rogue_bot.bootstrap.messages import Message
from rogue_bot.domain.inventory import POSITIONS, Inventory, Item, validate


class Reader(Visit):
    def __init__(self, phone, cancel, progress=lambda: None):
        self.progress = progress
        super().__init__(phone, cancel)

    def expect(self, detector):
        for _ in range(5):
            image = self.frame()
            if detector(image):
                return image
        raise RuntimeError(Message("inventory_scan"))

    def verify(self, detector):
        image = self.frame()
        if not detector(image):
            raise RuntimeError(Message("inventory_scan"))
        return image

    def read_item(self, point, position=None):
        self.tap(point)
        frame = self.expect(vision.card)
        view = vision.card(frame)
        if view.tab != "item":
            raise ValueError("Unexpected card")
        gear = vision.item(frame, view, position)
        fresh = self.verify(lambda a: vision.card(a) == view)
        if any(s not in ("locked", "empty") for s in gear.sockets):
            if not vision.runes_tab(fresh, view):
                raise ValueError("Missing Runes tab")
            self.tap((159, 644 - view.title))
            frame = self.expect(lambda a: (c := vision.card(a)) and c.tab == "runes")
            view = vision.card(frame)
            gear = replace(gear, sockets=vision.installed(frame, view, gear))
            self.verify(lambda a: vision.card(a) == view)
        self.tap(view.close)
        self.progress()
        return gear

    def read_rune(self, point):
        self.tap(point)
        frame = self.expect(vision.rune_card)
        stack = vision.spare_rune(frame, point)
        self.verify(lambda a: vision.rune_card(a) and vision.spare_rune(a, point) == stack)
        self.tap((289, 136))
        self.progress()
        return stack

    def scroll(self, before, detector, reset=False):
        self.verify(lambda a: detector(a) and vision.same_grid(before, a))
        start, end, duration = (447, 615, 170) if reset else (576, 501, 1000)
        if not self.phone.send_input(
            "swipe",
            "576",
            str(4 * start),
            "576",
            str(4 * end),
            str(duration),
            cancelled=self.cancel.is_set,
        ) or self.cancel.wait(1.7):
            raise ScanCancelled
        current = self.expect(detector)
        for _ in range(12):
            fresh = self.verify(detector)
            if vision.same_grid(current, fresh):
                return fresh
            current = fresh
        raise ValueError("Moving grid")

    def inventory(self, detector, read_cell):
        page = self.expect(detector)
        for _ in range(32):
            top = self.scroll(page, detector, True)
            if vision.same_grid(page, top):
                break
            page = top
        else:
            raise ValueError("Top not found")
        reference = None
        result = []
        # Rows are 73.65 game units apart. Keep fractional native pixels
        # and follow the actual displacement, including shortened last swipes.
        bottom = 2416 if detector is vision.rune_grid else 2460
        next_y = 1824.0
        for _ in range(100):
            if next_y < 1712:
                raise ValueError("Skipped row")
            while next_y <= bottom:
                for x in (38, 98, 159, 220, 280):
                    point = x, round(next_y / 4)
                    if not vision.occupied(page, *point):
                        return result
                    fresh = self.verify(lambda a: detector(a) and vision.same_grid(page, a))
                    icon = (
                        vision.thumbnail(fresh, point) if detector is vision.gear_grid else None
                    )
                    if vision.same_thumbnail(reference, icon):
                        result.append(result[-1])
                        self.progress()
                        continue
                    entry = read_cell(point)
                    result.append(entry)
                    reference = (
                        icon
                        if isinstance(entry, Item)
                        and entry.level == 1
                        and not (entry.sockets or entry.rank or entry.infusion)
                        else None
                    )
                    current = self.expect(detector)
                    if not vision.same_grid(page, current):
                        raise ValueError("List moved under dialog")
                    page = current
                next_y += 294.6
            after = self.scroll(page, detector)
            if vision.same_grid(page, after):
                # Confirm the limit in case Android ignored the first gesture.
                after = self.scroll(after, detector)
                if vision.same_grid(page, after):
                    return result
            next_y -= vision.displacement(page, after)
            page = after
        raise ValueError("End not found")

    def equipped(self):
        self.expect(home)
        self.verify(home)
        self.tap((85, 650))
        start = self.expect(lambda a: vision.rune_grid(a) or vision.gear_grid(a))
        if vision.rune_grid(start):
            self.verify(vision.rune_grid)
            self.tap((48, 365))
        items = []
        for i, position in enumerate(POSITIONS):
            self.expect(vision.gear_grid)
            self.verify(vision.gear_grid)
            items.append(self.read_item(((42, 272)[i % 2], 106 + 74 * (i // 2)), position))
        return items

    def collect(self):
        items = self.equipped()
        items.extend(self.inventory(vision.gear_grid, self.read_item))
        self.verify(vision.gear_grid)
        self.tap((265, 365))
        runes = self.inventory(vision.rune_grid, self.read_rune)
        self.verify(vision.rune_grid)
        self.tap((48, 365))
        self.expect(vision.gear_grid)
        self.verify(vision.gear_grid)
        self.tap((159, 650))
        self.expect(home)
        result = Inventory(items, runes)
        validate(result)
        return result


def scan_inventory(phone, cancel, progress):
    try:
        return Reader(phone, cancel, progress).collect()
    except ValueError as exc:
        raise RuntimeError(Message("inventory_scan")) from exc
