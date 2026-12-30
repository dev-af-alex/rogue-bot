"""One visit to Modes. Reconcile ticket balances before spending another."""

from dataclasses import dataclass, field

from rogue_bot.domain.daily_rewards import COLLECT, NO_ACTION, Step
from rogue_bot.domain.strategy import SkillPolicy


@dataclass
class Sweeps:
    expected: int | None = None
    ads_left: int | None = None
    pending: bool = False

    def plan(self, view: dict, mode: str) -> Step:
        if self.pending:
            return COLLECT if view["screen"] == "daily_reward" else NO_ACTION
        tickets = view.get("tickets")
        if view.get("mode") != mode or type(tickets) is not int or tickets < 0:
            return NO_ACTION
        if self.expected is not None and tickets != self.expected:
            return NO_ACTION
        if view["screen"] == "sweep":
            return ("sweep", (98, 518)) if tickets else ("leave_sweep", (159, 584))
        if view["screen"] == "ticket_offer" and not tickets and view.get("video"):
            count = view.get("ads")
            if type(count) is int and count > 0 and self.ads_left in (None, count):
                return "ticket_ad", (159, 515)
        return NO_ACTION

    def apply(self, action: str, view: dict) -> None:
        if action == "ticket_ad":
            self.ads_left = view["ads"] - 1
            self.expected = 1
            self.pending = True
        elif action == "sweep":
            self.expected = view["tickets"] - 1
            self.pending = True
        elif action == "collect_daily":
            self.pending = False


@dataclass
class DungeonDive:
    playing: bool = False
    expected: int | None = None
    owned: set[str] = field(default_factory=set)
    last_offer: list[str] = field(default_factory=list)

    def plan(self, view: dict) -> Step:
        screen = view["screen"]
        if not self.playing:
            tickets = view.get("tickets")
            if screen != "dive" or type(tickets) is not int or tickets < 0:
                return NO_ACTION
            if self.expected is not None and tickets != self.expected:
                return NO_ACTION
            if tickets == 0:
                return "leave_dive", (32, 662)
            if type(view.get("cost")) is int and view["cost"] == 1:
                return "dive_start", (159, 660)
        elif screen == "dive_modifiers":
            return "dive_continue", (159, 542)
        elif screen == "dive_board" and view.get("depth") in (1, 2, 3):
            return "roll", (157, 589)
        elif screen == "dive_result":
            return "dive_finish", (159, 596)
        return NO_ACTION

    def choose(self, view: dict, policy: SkillPolicy) -> Step:
        cards = view.get("skills")
        if (
            not self.playing
            or not isinstance(cards, list)
            or len(cards) != 3
            or cards == self.last_offer
        ):
            return NO_ACTION
        if not all(name in policy.skills for name in cards):
            return NO_ACTION
        choice = policy.choose(cards, self.owned)
        return choice, (156, 316 + 83 * cards.index(choice))

    def apply(self, action: str, view: dict) -> None:
        if action == "dive_start":
            self.playing = True
            self.expected = view["tickets"] - 1
            self.owned.clear()
            self.last_offer.clear()
        elif action == "dive_finish":
            self.playing = False
        elif view["screen"] == "dive_skills":
            self.owned.add(action)
            self.last_offer = view["skills"]


@dataclass
class DailyModes:
    close_action = "close_modes"
    target: str = "mine"
    opened: bool = False
    scrolled: bool = False
    sweeps: Sweeps = field(default_factory=Sweeps)
    dive: DungeonDive = field(default_factory=DungeonDive)

    def start(self, home: dict) -> Step:
        return ("open_modes", (295, 568)) if home.get("modes") else NO_ACTION

    def plan(self, view: dict) -> Step:
        if self.opened:
            if self.target == "dive":
                return self.dive.plan(view)
            return self.sweeps.plan(view, self.target)
        if view["screen"] != "modes" or type(view.get("bottom")) is not bool:
            return NO_ACTION
        bottom = view["bottom"]
        if self.target == "mine":
            return "open_mine", (235, 353 if bottom else 553)
        if self.target == "pet":
            if bottom:
                return "open_pet", (244, 462)
            return NO_ACTION if self.scrolled else ("scroll_modes", None)
        if self.target == "dive":
            return "open_dive", (244, 247 if bottom else 447)
        return self.close_action, (32, 662)

    def apply(self, action: str, view: dict) -> None:
        if action == "scroll_modes":
            self.scrolled = True
        elif action in {"open_mine", "open_pet", "open_dive"}:
            self.opened = True
        elif action in {"leave_sweep", "leave_dive"}:
            self.opened = False
            self.target = {"mine": "pet", "pet": "dive", "dive": "done"}[self.target]
            self.sweeps = Sweeps()
        elif self.target == "dive":
            self.dive.apply(action, view)
        else:
            self.sweeps.apply(action, view)
