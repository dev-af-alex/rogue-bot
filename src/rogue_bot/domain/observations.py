"""Typed projections of recognized screens and legacy journal records."""

import re
from dataclasses import dataclass, field

from rogue_bot.domain.layout import Layout, layout_of


@dataclass(frozen=True, kw_only=True)
class CampaignObservation:
    screen: str
    mode: str | None
    world_id: str | None
    chapter: int | None
    title: str | None
    map_name: str | None
    layout: Layout
    cost: int | None
    ready_y: int | None
    move: str | None
    levels: tuple[int, ...]
    energy: int | None = field(compare=False)

    @classmethod
    def from_view(cls, view):
        screen = view.get("screen")
        if screen not in {"home", "challenge", "elite"}:
            return None
        title = view.get("chapter")
        world = view.get("world_id")
        number = view.get("level")
        label = re.match(r"^\s*(?:(\d+)\s*-\s*)?(\d+)(?=[.)\s]|$)", title or "")
        if label:
            prefix, raw = label.groups()
            if (world and prefix and world != prefix) or (
                number is not None and number != int(raw)
            ):
                return None
            world, number = world or prefix, int(raw)
        energy = view.get("energy")
        return cls(
            screen=screen,
            mode=view.get("mode", None if screen == "home" else "elite"),
            world_id=world,
            chapter=number,
            title=title,
            map_name=view.get("map_name"),
            layout=layout_of(view),
            cost=view.get("cost"),
            ready_y=view.get("ready_y"),
            move=view.get("move"),
            levels=tuple(view.get("levels", ())),
            energy=energy if type(energy) is int and energy >= 0 else None,
        )
