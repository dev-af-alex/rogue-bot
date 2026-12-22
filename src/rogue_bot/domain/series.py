from dataclasses import dataclass

from rogue_bot.domain.modes import SCROLL
from rogue_bot.domain.strategy import always_take_shop

FINISH = {"victory", "defeat"}


@dataclass
class Series:
    limit: int
    completed: int = 0
    phase: str = "initial"
    mode: str = "adventure"
    level: int = 82
    selected: bool = False
    scrolls: int = 0
    map_name: str | None = None

    @property
    def prefer_shop(self):
        return always_take_shop(self.map_name)

    def next_home(self):
        if self.phase == "playing":
            return None
        return "done" if self.completed >= self.limit else "home"

    def apply(self, action, map_name=None):
        if action == "ready" or (action == "home" and not self.selected):
            self.map_name = map_name
        # The confirmation dialog omits the chapter. Bind it to our last READY.
        if action != "increase":
            self.selected = action == "ready"
        self.scrolls = self.scrolls + 1 if action in SCROLL else 0
        if action in {"home", "join"}:
            self.phase = "playing"
        elif action in FINISH:
            if self.phase == "playing":
                self.completed += 1
            self.phase = "returning"
            self.map_name = None
        elif action == "done":
            self.phase = "done"
