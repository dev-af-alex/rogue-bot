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
        if title:
            # An unreadable world prefix must not become a chapter-only route.
            label = re.match(r"^\s*(?:(\d+)\s*-\s*)?(\d+)(?=[.):\s]|$)(?!\s*-)", title)
            if not label:
                return None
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


@dataclass(frozen=True)
class ShopObservation:
    skills: tuple[str, ...]
    stat: str
    refresh: bool
    layout: Layout
    balance_label: str | None

    @classmethod
    def from_view(cls, view):
        return cls(
            tuple(view["skills"]),
            view.get("stat") or "",
            view.get("refresh") is True,
            layout_of(view),
            view.get("balance_label"),
        )

    def confirmed_by(self, current):
        return self.mismatch(current) is None

    def mismatch(self, current):
        if not current or current.get("screen") != "shop":
            return "screen"
        other = ShopObservation.from_view(current)
        if reason := self.offer_mismatch(other):
            return reason
        # Model responses omit the silver counter. Preserve a local counter guard.
        if self.balance_label is not None and self.balance_label != other.balance_label:
            return "balance"
        return None

    def offer_mismatch(self, other):
        if self.layout != other.layout:
            return "layout"
        if self.skills != other.skills or self.stat != other.stat:
            return "stock"
        if self.refresh != other.refresh:
            return "refresh_available"
        return None

    def same_offer(self, other):
        return self.offer_mismatch(other) is None


@dataclass(frozen=True)
class SkillObservation:
    skills: tuple[str, ...]
    layout: Layout
    settled: bool
    reroll: bool
    power_step: int | None
    centered_cards: bool

    @classmethod
    def from_view(cls, view):
        partial = view.get("screen") == "settling"
        return cls(
            tuple(view.get("cards" if partial else "skills", ())),
            layout_of(view),
            partial or view.get("settled") is True,
            view.get("reroll") is True,
            view.get("power_step"),
            view.get("centered_cards") is True or view.get("centered_pair") is True,
        )

    def confirmed_by(self, current):
        expected = "settling" if self.settled else "skills"
        return bool(
            current
            and current.get("screen") == expected
            and self == SkillObservation.from_view(current)
        )


@dataclass(frozen=True)
class MinerObservation:
    picks: int | None
    cell: tuple[int, int] | None
    leave: bool
    layout: Layout

    @classmethod
    def from_view(cls, view):
        return cls(
            view.get("picks"),
            tuple(view["cell"]) if view.get("cell") else None,
            view.get("leave") is True,
            layout_of(view),
        )
