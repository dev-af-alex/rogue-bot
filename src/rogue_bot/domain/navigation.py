"""One verified navigation step at a time, shared by live play and replay."""

from dataclasses import dataclass

from rogue_bot.domain.home import CampaignPanel, NavigationBar
from rogue_bot.domain.modes import MODES, SCROLL
from rogue_bot.domain.observations import CampaignObservation
from rogue_bot.domain.series import CampaignActivity
from rogue_bot.domain.worlds import WORLDS, CampaignTarget


class OverlayHandler:
    @staticmethod
    def close_notice(view):
        y = view.get("footer_y", 665)
        if (
            view.get("screen") != "notice"
            or type(y) is not int
            or not (440 <= y <= 449 or 558 <= y <= 562 or 600 <= y <= 670)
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
        observed = CampaignObservation.from_view(view)
        if observed is None or not WORLDS.supports(target):
            return None, None
        if screen == "home" and finished:
            return "done", None
        actual = CampaignTarget(observed.world_id, target.mode, observed.chapter)
        if not WORLDS.supports(actual):
            return None, None
        if screen == "home":
            return self.home(observed)
        if screen == "challenge":
            return self.challenge(observed, finished)
        if screen == "elite":
            return self.elite_price(observed, finished)
        return None, None

    def home(self, observed):
        if observed.mode not in ("adventure", "elite"):
            return None, None
        if observed.mode != self.series.mode:
            return "toggle", CampaignPanel.TOGGLE
        if observed.mode == "elite":
            return "challenge", NavigationBar().challenge
        # The live detector requires X5. Legacy journal views omit the price.
        if not self.series.target.matches(observed) or observed.cost not in (
            None,
            MODES["adventure"].energy,
        ):
            return None, None
        return "home", CampaignPanel.START

    def challenge(self, observed, finished):
        if finished or self.series.mode != "elite":
            return "back", (32, 662)
        if observed.move in SCROLL:
            return observed.move, None
        if self.series.target.matches(observed) and observed.ready_y:
            return "ready", (159, observed.ready_y)
        return None, None

    def elite_price(self, observed, finished):
        series = self.series
        if (
            not series.selected
            or finished
            or series.mode != "elite"
            or observed.mode != series.mode
            or (series.world_id and observed.world_id and observed.world_id != series.world_id)
        ):
            return "cancel", (159, 549)
        if observed.cost in (5, 10):
            return "increase", (224, 474)
        if observed.cost == MODES["elite"].energy:
            return "home", (159, 424)
        return None, None
