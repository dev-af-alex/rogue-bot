from dataclasses import dataclass, field

from rogue_bot.domain.fishing import RESULTS, FishingRewards
from rogue_bot.domain.modes import SCROLL
from rogue_bot.domain.strategy import always_take_shop
from rogue_bot.domain.worlds import CampaignTarget

FINISH = {"victory", "defeat"}


@dataclass
class AttemptContext:
    map_name: str | None = None
    skills: set[str] = field(default_factory=set)
    tokens: int | None = None


@dataclass
class Series:
    limit: int | None
    completed: int = 0
    phase: str = "initial"
    mode: str = "adventure"
    level: int = 82
    selected: bool = False
    scrolls: int = 0
    attempt: AttemptContext = field(default_factory=AttemptContext)
    rewards: FishingRewards = field(default_factory=FishingRewards)
    checked_lakes: set[str] = field(default_factory=set)
    interrupted: int = 0
    world_id: str | None = None

    @property
    def target(self):
        return CampaignTarget(
            self.world_id, self.mode, self.level if self.mode == "elite" else None
        )

    @property
    def attempts_used(self):
        return self.completed + self.interrupted

    @property
    def prefer_shop(self):
        return always_take_shop(self.attempt.map_name)

    def next_home(self):
        if self.phase == "playing" or self.limit is None:
            return None
        return "done" if self.attempts_used >= self.limit else "home"

    def apply(self, action, map_name=None):
        if action == "ready" or (action == "home" and not self.selected):
            self.attempt = AttemptContext(map_name)
        # The confirmation dialog omits the chapter. Bind it to our last READY.
        if action != "increase":
            self.selected = action == "ready"
        self.scrolls = self.scrolls + 1 if action in SCROLL else 0
        if action in {"open_lake", "claim_progress"}:
            self.checked_lakes.clear()
        elif action == "next_lake" and map_name:
            self.checked_lakes.add(map_name)
        if self.mode == "fishing":
            self.rewards.apply(action)
        if self.mode == "fishing" and action == "aim":
            self.phase = "aiming"
        elif action in {"home", "join", "cast"}:
            self.phase = "playing"
        elif action == "interrupted" and self.phase == "playing" and self.mode != "fishing":
            self.interrupted += 1
            self.phase = "returning"
            self.attempt = AttemptContext()
        elif action in FINISH or (self.mode == "fishing" and action in RESULTS):
            if self.phase == "playing":
                self.completed += 1
            self.phase = "returning"
            self.attempt = AttemptContext()
        elif action == "done":
            self.phase = "done"
