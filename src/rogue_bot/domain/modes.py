from dataclasses import KW_ONLY, dataclass
from typing import Final


@dataclass(frozen=True)
class Mode:
    title: str
    energy: int
    default_level: int | None = None
    _: KW_ONLY
    supports_runs: bool = False
    supports_join: bool = False
    supports_codex: bool = False

    @classmethod
    def campaign(cls, title, energy, default_level=None):
        return cls(
            title,
            energy,
            default_level,
            supports_runs=True,
            supports_join=True,
            supports_codex=True,
        )


DEFAULT_LEVEL = 82
MODES = {
    "adventure": Mode.campaign("Adventure", 5),
    "elite": Mode.campaign("Elite", 15, DEFAULT_LEVEL),
    "fishing": Mode("Fishing Journey", 0),
    "daily": Mode("Daily Routine", 0),
}
ENTRY_SCREENS = {"home", "challenge", "elite", "notice"}
SCROLL: Final = ("earlier", "later")
