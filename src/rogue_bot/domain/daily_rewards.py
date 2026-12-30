"""Free offers, ad rewards and daily quests."""

from dataclasses import dataclass, field

type Step = tuple[str | None, tuple[int, int] | None]
NO_ACTION = (None, None)
COLLECT = ("collect_daily", (159, 540))


@dataclass
class Energy:
    close_action = "close_energy"
    pack_pressed: bool = False
    expected_ads: int | None = None

    def start(self, home: dict) -> Step:
        return ("open_energy", (155, 58)) if home.get("energy_icon") else NO_ACTION

    def plan(self, view: dict) -> Step:
        if view["screen"] == "daily_reward" and (
            self.pack_pressed or self.expected_ads is not None
        ):
            return COLLECT
        if view["screen"] != "energy":
            return NO_ACTION
        if view.get("pack"):
            return NO_ACTION if self.pack_pressed else ("daily_pack", (241, 455))
        count = view.get("ads")
        if type(count) is not int or count < 0:
            return NO_ACTION
        if self.expected_ads is not None and count != self.expected_ads:
            return NO_ACTION
        if not count:
            return self.close_action, (159, 526)
        return ("energy_ad", (97, 377)) if view.get("video") else NO_ACTION

    def apply(self, action: str, view: dict) -> None:
        if action == "daily_pack":
            self.pack_pressed = True
        elif action == "energy_ad":
            self.expected_ads = view["ads"] - 1


@dataclass
class VipCards:
    close_action = "close_vip"
    pressed: bool = False

    def start(self, home: dict) -> Step:
        y = home.get("vip_y")
        if type(y) is int and 120 <= y <= 470:
            return "open_vip", (25, y)
        return NO_ACTION

    def plan(self, view: dict) -> Step:
        if view["screen"] == "daily_reward" and self.pressed:
            return COLLECT
        if view["screen"] != "vip":
            return NO_ACTION
        if view.get("available") is False:
            return self.close_action, (32, 662)
        if view.get("available") and not self.pressed:
            return "vip_all", (159, 662)
        return NO_ACTION

    def apply(self, action: str, view: dict) -> None:
        if action == "vip_all":
            self.pressed = True


CHESTS = {
    "silver_free": (92, 495),
    "silver_ad": (52, 495),
    "obsidian_free": (228, 495),
    "obsidian_ad": (188, 495),
}
CURRENCY = {
    "gems_free": (66, 245),
    "gems_ad": (66, 245),
    "coins_free": (66, 523),
    "coins_ad": (66, 523),
}


@dataclass
class Store:
    close_action = "close_store"
    pending: str | None = None
    claimed: set[str] = field(default_factory=set)
    tab_selected: bool = False
    scrolled: bool = False

    def start(self, home: dict) -> Step:
        return ("open_store", (31, 648)) if home.get("store_icon") else NO_ACTION

    def plan(self, view: dict) -> Step:
        screen = view["screen"]
        if self.pending:
            if screen == "chest_reward" and self.pending in CHESTS:
                return "collect_chest", (159, 558)
            if screen == "daily_reward" and self.pending in CURRENCY:
                return COLLECT
            return NO_ACTION
        if screen == "chests" and not self.tab_selected:
            for name in ("silver", "obsidian"):
                if offer := view.get(name):
                    return self.offer(f"{name}_{offer}", CHESTS)
            return "top_up", (249, 599)
        if screen == "gems" and self.tab_selected and not self.scrolled:
            if offer := view.get("offer"):
                return self.offer(f"gems_{offer}", CURRENCY)
            return "scroll_coins", None
        if screen == "coins" and self.scrolled:
            if offer := view.get("offer"):
                return self.offer(f"coins_{offer}", CURRENCY)
            return self.close_action, (159, 652)
        return NO_ACTION

    def offer(self, action, points):
        if action not in points or action in self.claimed:
            return NO_ACTION
        return action, points[action]

    def apply(self, action: str, view: dict) -> None:
        if action in CHESTS or action in CURRENCY:
            self.pending = action
        elif action in {"collect_chest", "collect_daily"}:
            if self.pending in {
                "silver_free",
                "obsidian_free",
                "gems_free",
                "gems_ad",
                "coins_free",
            }:
                self.claimed.add(self.pending)
            self.pending = None
        elif action == "top_up":
            self.tab_selected = True
        elif action == "scroll_coins":
            self.scrolled = True


@dataclass
class Quests:
    close_action = "close_quests"
    last_title: str | None = None
    chest: int | None = None

    def start(self, home: dict) -> Step:
        return ("open_quests", (295, 211)) if home.get("quests") else NO_ACTION

    def plan(self, view: dict) -> Step:
        screen = view["screen"]
        if self.chest is not None:
            if screen == "daily_reward":
                return COLLECT
            if screen == "quest_pack":
                return "quest_continue", (159, 638)
            if screen == "quest_cards":
                return "quest_cards", (159, 672)
        if screen != "quests":
            return NO_ACTION
        if title := view.get("title"):
            return ("claim_quest", (251, 269)) if title != self.last_title else NO_ACTION
        if "milestone" not in view:
            return NO_ACTION
        milestone = view["milestone"]
        if milestone is None:
            return self.close_action, (159, 560)
        if milestone in (20, 40, 60, 80, 100) and milestone != self.chest:
            return "quest_chest", (103 + 39 * (milestone // 20 - 1), 192)
        return NO_ACTION

    def apply(self, action: str, view: dict) -> None:
        if action == "claim_quest":
            self.last_title = view["title"]
        elif action == "quest_chest":
            self.chest = view["milestone"]
