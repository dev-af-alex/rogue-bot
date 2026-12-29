from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    title: str
    energy: int
    default_level: int | None = None


DEFAULT_LEVEL = 82
MODES = {
    "adventure": Mode("Adventure", 5),
    "elite": Mode("Elite", 15, DEFAULT_LEVEL),
    "fishing": Mode("Fishing Journey", 0),
    "daily": Mode("Daily Routine", 0),
}
ENTRY_SCREENS = {"home", "challenge", "elite", "notice"}
SCROLL = {"earlier", "later"}
