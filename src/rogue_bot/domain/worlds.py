"""World identifiers are distinct from map names and local chapter numbers."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CampaignTarget:
    world_id: str | None
    mode: str
    chapter: int | None

    def matches(self, view):
        # Elite lists omit world numbers. Explicit targets require positive evidence.
        world, chapter = chapter_key(view)
        return (
            (self.world_id is None or world == self.world_id)
            and (self.chapter is None or chapter == self.chapter)
            and view.get("mode", self.mode) == self.mode
        )


def chapter_key(view):
    label = re.match(r"^(?:(\d+)\s*-\s*)?(\d+)[.)]", view.get("chapter") or "")
    world = view.get("world_id")
    number = view.get("level")
    if label:
        prefix, raw = label.groups()
        if (world and prefix and world != prefix) or (number and number != int(raw)):
            return None, None
        return world or prefix, int(raw)
    return world, number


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
