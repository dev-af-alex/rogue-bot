"""Observed account data never authorizes gameplay on its own."""

from dataclasses import dataclass, field

from rogue_bot.domain.worlds import chapter_key


@dataclass(frozen=True)
class ObservedValue[T]:
    value: T
    observed_at: float
    source: str


@dataclass
class AccountContext:
    account_id: str | None = None
    last_energy: ObservedValue[int] | None = None
    energy: int | None = None
    active_world: str | None = None
    chapters: dict[str, int] = field(default_factory=dict)

    def invalidate(self):
        self.energy = None
        self.active_world = None

    def observe(self, view, observed_at):
        readings = []
        screen = view.get("screen")
        if screen == "home" and view.get("mode") == "adventure":
            world, number = chapter_key(view)
            self.active_world = world
            if world and number:
                self.chapters[world] = number
                readings.append(("chapter", world, ObservedValue(number, observed_at, screen)))
        elif screen != "challenge":
            return readings
        energy = view.get("energy")
        self.energy = energy if type(energy) is int and energy >= 0 else None
        if self.energy is not None:
            self.last_energy = ObservedValue(self.energy, observed_at, screen)
            readings.append(("energy", "", self.last_energy))
        return readings
