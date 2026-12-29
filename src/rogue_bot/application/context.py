"""State shared across observations and transitions in one game session."""

import time
from dataclasses import dataclass, field, replace

from rogue_bot.application.planning import observed_view, policy_for
from rogue_bot.domain.layout import RecognitionProfile, layout_of
from rogue_bot.domain.observations import CampaignObservation
from rogue_bot.domain.player import PlayerContext
from rogue_bot.domain.policies import Activity, ActivityPolicy


def apply_action(series, view, action):
    """Apply the same confirmed transition in live play, restore and offline tools."""
    policy_for(series).confirm(view, action)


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

    activity: Activity | None = None
    device: DeviceContext = field(default_factory=DeviceContext)
    player: PlayerContext = field(default_factory=PlayerContext)
    navigation: NavigationContext = field(default_factory=NavigationContext)

    _policy: ActivityPolicy | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def policy(self) -> ActivityPolicy:
        if self.activity is None:
            raise ValueError("An activity is required for planning")
        if self._policy is None or self._policy.activity is not self.activity:
            self._policy = policy_for(self.activity)
        return self._policy

    def connect(self, device):
        if self.device.identity != device.identity:
            self.device = device
        self.reset_observation()

    def plan(self, view, frame):
        return self.policy.plan(observed_view(view, frame))

    def confirm(self, view, action):
        self.policy.confirm(view, action)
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
