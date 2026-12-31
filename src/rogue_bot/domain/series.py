from dataclasses import dataclass, field

from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.encounters import EncounterContext
from rogue_bot.domain.fishing import Exchange, FishingActivity
from rogue_bot.domain.modes import DEFAULT_LEVEL, SCROLL
from rogue_bot.domain.strategy import always_take_shop
from rogue_bot.domain.worlds import CampaignTarget

FINISH = {"victory", "defeat"}


@dataclass
class RunContext:
    map_name: str | None = None
    skills: set[str] = field(default_factory=set)
    tokens: int | None = None
    chapter: int | None = None
    world_id: str | None = None
    speed: int | None = None
    encounter: EncounterContext = field(default_factory=EncounterContext)


AttemptContext = RunContext


@dataclass
class CampaignActivity:
    limit: int | None
    completed: int = 0
    phase: str = "initial"
    mode: str = "adventure"
    level: int = DEFAULT_LEVEL
    selected: bool = False
    scrolls: int = 0
    attempt: RunContext = field(default_factory=RunContext)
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
            self.attempt = RunContext(map_name)
        # The confirmation dialog omits the chapter. Bind it to our last READY.
        if action != "increase":
            self.selected = action == "ready"
        self.scrolls = self.scrolls + 1 if action in SCROLL else 0
        if action in {"home", "join"}:
            self.phase = "playing"
        elif action == "interrupted" and self.phase == "playing":
            self.interrupted += 1
            self.phase = "returning"
            self.attempt = RunContext()
        elif action in FINISH:
            if self.phase == "playing":
                self.completed += 1
            self.phase = "returning"
            self.attempt = RunContext()
        elif action == "done":
            self.phase = "done"

    @property
    def owned_skills(self):
        return self.attempt.skills

    def reset_observation(self):
        self.selected = False
        self.attempt.encounter = EncounterContext()


def create_activity(
    limit, *, mode="adventure", level=DEFAULT_LEVEL, release_rare=False, **state
):
    if mode == "daily":
        return DailyActivity(**state)
    if mode == "fishing":
        activity = FishingActivity(bait_limit=limit, **state)
        if release_rare:
            activity.context.exchange = Exchange()
        return activity
    if mode not in ("adventure", "elite"):
        raise ValueError(mode)
    return CampaignActivity(limit, mode=mode, level=level, **state)


# Preserve the existing constructor for journal clients and integrations.
Series = create_activity
