"""World identifiers are distinct from map names and local chapter numbers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CampaignTarget:
    world_id: str | None
    mode: str
    chapter: int | None

    def matches(self, observed):
        return (
            (self.world_id is None or observed.world_id == self.world_id)
            and (self.chapter is None or observed.chapter == self.chapter)
            and observed.mode == self.mode
        )


@dataclass(frozen=True)
class WorldDefinition:
    world_id: str
    chapters: int | None = None
    modes: tuple[str, ...] = ("adventure", "elite")


@dataclass(frozen=True)
class WorldCatalog:
    worlds: tuple[WorldDefinition, ...]

    def supports(self, target):
        if target.world_id is None:
            return target.mode in ("adventure", "elite")
        for world in self.worlds:
            if world.world_id == target.world_id:
                return target.mode in world.modes and (
                    target.chapter is None
                    or (
                        target.chapter > 0
                        and (world.chapters is None or target.chapter <= world.chapters)
                    )
                )
        return False


# Only the first two worlds have confirmed standard routes.
WORLDS = WorldCatalog(
    (WorldDefinition("1"), WorldDefinition("2"), WorldDefinition("3", modes=()))
)
