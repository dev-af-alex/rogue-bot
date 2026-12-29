"""State shared across observations and transitions in one game session."""

import time
from dataclasses import dataclass, field, replace

from rogue_bot.application.skills import update_skills
from rogue_bot.domain.daily import DailyActivity
from rogue_bot.domain.fishing import FishingActivity
from rogue_bot.domain.layout import RecognitionProfile, layout_of
from rogue_bot.domain.observations import CampaignObservation
from rogue_bot.domain.player import PlayerContext
from rogue_bot.domain.series import CampaignActivity


def apply_action(series, view, action):
    """Apply the same confirmed transition in live play, restore and offline tools."""
    if isinstance(series, DailyActivity):
        series.apply(action, view)
        return
    if isinstance(series, FishingActivity):
        series.apply(action, view.get("map_name"), view=view)
        return
    series.apply(action, view.get("map_name"))
    if action in {"ready", "home"}:
        entry = CampaignObservation.from_view(view)
        if entry and entry.chapter is not None:
            series.attempt.chapter = entry.chapter
            series.attempt.world_id = entry.world_id
    if view.get("screen") == "speed":
        series.attempt.speed = view.get("multiplier")
    if view.get("screen") == "path" or "tokens" in view:
        series.attempt.tokens = view.get("tokens")
    elif view.get("screen") == "shop":
        balance = view.get("balance_label", "")
        series.attempt.tokens = (
            int(balance) if isinstance(balance, str) and balance.isdecimal() else None
        )
    update_skills(series.attempt.skills, view, action)
    series.attempt.encounter.confirmed(view, action)


@dataclass
class DeviceContext:
    serial: str = ""
    capture: str = ""
    size: tuple[int, int] = (1272, 2772)
    profile: RecognitionProfile = RecognitionProfile()

    @property
    def identity(self):
        return self.serial, self.capture, self.size


@dataclass
class NavigationContext:
    screen: str | None = None
    dialog: str | None = None
    uncertain_since: float | None = None
    home_seen: float | None = None
    challenge_seen: tuple[dict, float] | None = None

    def observe(self, screen):
        if screen != "home":
            self.home_seen = None
        if screen in {"notice", "popup", "elite", "challenge"}:
            self.dialog = screen
        else:
            self.screen = screen
            self.dialog = None


@dataclass
class GameContext:
    """Hints from observations, never authorization for the next input."""

    activity: CampaignActivity | FishingActivity | DailyActivity | None = None
    device: DeviceContext = field(default_factory=DeviceContext)
    player: PlayerContext = field(default_factory=PlayerContext)
    navigation: NavigationContext = field(default_factory=NavigationContext)

    def connect(self, device):
        if self.device.identity != device.identity:
            self.device = device
        self.reset_observation()

    def confirm(self, view, action):
        apply_action(self.activity, view, action)
        if action == "home":
            self.player.energy = None

    def reset_observation(self):
        self.player.invalidate()
        self.navigation = NavigationContext()
        if self.activity:
            self.activity.reset_observation()

    def observe(self, view, *, observed_at=None):
        screen = view.get("screen")
        self.navigation.observe(screen)
        if self.navigation.challenge_seen and self.navigation.challenge_seen[0] != view:
            self.navigation.challenge_seen = None
        if screen in {"home", "challenge"}:
            stamp = time.time() if observed_at is None else observed_at
            self.player.observe(CampaignObservation.from_view(view), stamp)
        if (screen == "home" and view.get("mode") == "adventure") or view.get("shifted"):
            self.device.profile = replace(self.device.profile, layout=layout_of(view))
