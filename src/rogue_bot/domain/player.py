"""Informational readings for the single player."""

from dataclasses import dataclass, field

from rogue_bot.domain.observations import CampaignObservation


@dataclass(frozen=True)
class ObservedValue[T]:
    value: T
    observed_at: float
    source: str


@dataclass
class PlayerContext:
    last_energy: ObservedValue[int] | None = None
    energy: int | None = None
    active_world: str | None = None
    chapters: dict[str, int] = field(default_factory=dict)

    def invalidate(self):
        self.energy = None
        self.active_world = None

    def observe(self, entry: CampaignObservation | None, observed_at: float):
        if entry is None:
            self.invalidate()
            return
        if entry.screen == "home" and entry.mode == "adventure":
            self.active_world = entry.world_id
            if entry.world_id and entry.chapter:
                self.chapters[entry.world_id] = entry.chapter
        self.energy = entry.energy
        if self.energy is not None:
            self.last_energy = ObservedValue(self.energy, observed_at, entry.screen)
