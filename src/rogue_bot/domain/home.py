"""Home components and bounded traversal of one independently scrolling panel."""

from dataclasses import dataclass, field
from typing import Literal

Panel = Literal["offers", "events"]


@dataclass(frozen=True)
class Card:
    label: str
    y: int


@dataclass(frozen=True)
class PanelPage:
    panel: Panel
    cards: tuple[Card, ...]
    top: bool = False
    bottom: bool = False

    def find(self, label):
        matches = [card for card in self.cards if card.label and card.label == label]
        return matches[0] if len(matches) == 1 else None


@dataclass
class ScrollableList:
    """Search one target. Only a confirmed, continuous traversal proves absence."""

    panel: Panel
    target: str
    remaining: int = 20
    _seen: set = field(default_factory=set, init=False)
    _last: tuple = field(default=(), init=False)
    _from_top: bool = field(default=False, init=False)

    def advance(self, page: PanelPage, *, cancelled=False):
        if cancelled or page.panel != self.panel or not page.cards:
            return "stop", None
        card = page.find(self.target)
        if card:
            return "found", card
        labels = tuple(c.label for c in page.cards)
        if not all(labels) or self.target in labels:
            return "unknown", None
        if page.top and not self._from_top:
            self._from_top = True
            self._seen.clear()
        elif self._from_top and not any(
            self._last[-n:] == labels[:n]
            for n in range(1, min(len(labels), len(self._last)) + 1)
        ):
            return "unknown", None
        if labels in self._seen:
            return "unknown", None
        if self._from_top and page.bottom:
            return "absent", None
        if self.remaining <= 0:
            return "unknown", None
        self._seen.add(labels)
        self._last = labels
        self.remaining -= 1
        return ("later" if self._from_top else "earlier"), None


@dataclass(frozen=True)
class NavigationBar:
    patrol: tuple[int, int] = (186, 502)
    challenge: tuple[int, int] = (237, 505)


@dataclass(frozen=True)
class CampaignPanel:
    mode: str
    chapter: str | None = None
    map_name: str | None = None
    shifted: bool = False

    START = (141, 573)
    TOGGLE = (217, 581)


@dataclass(frozen=True)
class ResourceBar:
    energy: int | None


@dataclass(frozen=True)
class HomeScreen:
    campaign: CampaignPanel
    resources: ResourceBar | None = None
    navigation: NavigationBar = NavigationBar()
    offers: PanelPage | None = None
    events: PanelPage | None = None

    def view(self):
        """Keep the original journal and replay format."""
        panel = self.campaign
        result: dict[str, str | int | None] = dict(screen="home", mode=panel.mode)
        if panel.chapter:
            result.update(chapter=panel.chapter, map_name=panel.map_name)
        if panel.shifted:
            result["shifted"] = True
        if self.resources:
            result["energy"] = self.resources.energy
        return result
