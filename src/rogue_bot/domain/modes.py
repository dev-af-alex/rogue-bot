from dataclasses import dataclass

from rogue_bot.domain.home import CampaignPanel, NavigationBar


@dataclass(frozen=True)
class Mode:
    title: str
    energy: int
    default_level: int | None = None


MODES = {
    "adventure": Mode("Adventure", 5),
    "elite": Mode("Elite", 15, 82),
    "fishing": Mode("Fishing Journey", 0),
}
ENTRY_SCREENS = {"home", "challenge", "elite", "notice"}
SCROLL = {"earlier", "later"}


def close_notice(view):
    return "close_notice", (159, view.get("footer_y", 665))


def entry_action(view, series):
    screen = view["screen"]
    next_home = series.next_home()
    if next_home is None:
        return None, None
    if screen == "notice":
        return close_notice(view)
    finished = next_home == "done"
    if screen == "home":
        if finished:
            return "done", None
        current = view.get("mode")
        if current not in MODES:
            return None, None
        if current != series.mode:
            return "toggle", CampaignPanel.TOGGLE
        if current == "elite":
            return "challenge", NavigationBar().challenge
        return "home", CampaignPanel.START
    if screen == "challenge":
        if finished or series.mode != "elite":
            return "back", (32, 662)
        if view.get("move") in SCROLL:
            return view["move"], None
        if (
            view.get("level") == series.level
            and view.get("ready_y")
            and (view.get("energy") or 0) >= MODES["elite"].energy
        ):
            return "ready", (159, view["ready_y"])
        return None, None
    if screen == "elite":
        if not series.selected or finished or series.mode != "elite":
            return "cancel", (159, 549)
        if view.get("cost") in (5, 10):
            return "increase", (224, 474)
        if view.get("cost") == MODES["elite"].energy:
            return "home", (159, 424)
    return None, None
