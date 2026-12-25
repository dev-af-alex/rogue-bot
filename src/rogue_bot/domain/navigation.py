"""One verified navigation step at a time, shared by live play and replay."""

from dataclasses import dataclass

from rogue_bot.domain.home import CampaignPanel, NavigationBar
from rogue_bot.domain.modes import MODES, SCROLL
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.domain.worlds import WORLDS


class OverlayHandler:
    @staticmethod
    def close_notice(view):
        y = view.get("footer_y", 665)
        if (
            view.get("screen") != "notice"
            or type(y) is not int
            or not (440 <= y <= 449 or 600 <= y <= 670)
        ):
            return None, None
        return "close_notice", (159, y)

    @staticmethod
    def popup_point(view):
        x, y = view.get("x"), view.get("y")
        if (
            not isinstance(x, int)
            or not isinstance(y, int)
            or not (8 < x < 310 and 40 < y < 677)
        ):
            return None
        button = view.get("button")
        if button == "X" and (x > 195 and y < 425):
            return x, y
        if button in ("Close", "No Thanks", "Later", "OK", "Continue", "Skip") and y > 260:
            return x, y
        return None


@dataclass(frozen=True)
class Navigator:
    series: CampaignActivity

    def next_step(self, view):
        series = self.series
        screen = view["screen"]
        next_home = series.next_home()
        if next_home is None:
            return None, None
        if screen == "notice":
            return OverlayHandler.close_notice(view)
        finished = next_home == "done"
        target = series.target
        if not WORLDS.supports(target):
            return None, None
        if screen == "home":
            if finished:
                return "done", None
            current = view.get("mode")
            if current not in ("adventure", "elite"):
                return None, None
            if current != series.mode:
                return "toggle", CampaignPanel.TOGGLE
            if current == "elite":
                return "challenge", NavigationBar().challenge
            cost = MODES["adventure"].energy
            balance = view.get("energy")
            if not target.matches(view) or view.get("cost", cost) != cost:
                return None, None
            if balance is not None and (type(balance) is not int or balance < cost):
                return None, None
            return "home", CampaignPanel.START
        if screen == "challenge":
            if finished or series.mode != "elite":
                return "back", (32, 662)
            if view.get("move") in SCROLL:
                return view["move"], None
            if (
                target.matches(view)
                and view.get("ready_y")
                and (view.get("energy") or 0) >= MODES["elite"].energy
            ):
                return "ready", (159, view["ready_y"])
            return None, None
        if screen == "elite":
            if (
                not series.selected
                or finished
                or series.mode != "elite"
                or view.get("mode", series.mode) != series.mode
                or (
                    series.world_id and view.get("world_id", series.world_id) != series.world_id
                )
            ):
                return "cancel", (159, 549)
            if view.get("cost") in (5, 10):
                return "increase", (224, 474)
            if view.get("cost") == MODES["elite"].energy:
                return "home", (159, 424)
        return None, None
