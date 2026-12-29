"""Stats Details readings. One percentage point is stored as 1, not 0.01."""

import re
from dataclasses import dataclass
from math import copysign, floor, prod


@dataclass(frozen=True)
class Stat:
    name: str
    display: str
    value: float
    unit: str


BASE = ("Base ATK", "Base HP", "Base DEF")
FINAL = ("Final ATK", "Final HP", "Final DEF")
SCALE = {"": 1, "k": 1000, "m": 10**6, "b": 10**9, "t": 10**12}


def stat_names(catalog):
    names = {"Lifesteal", "Restoration", "Bramblemaw Shield", "Crit Rate vs Enemies With Wound"}
    names.update(catalog["tag_stats"])
    replacements = {
        "rarity": "Common Great Rare Epic Legendary Mythic Primal".split(),
        **{key[:-1]: values for key, values in catalog["companions"].items()},
    }
    for group in catalog["stats"].values():
        for label in group:
            if match := re.search(r"<(\w+)>", label):
                names.update(
                    label.replace(match[0], name) for name in replacements.get(match[1], ())
                )
            else:
                names.add(label)
    return names


def reading(name, display):
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)([%kmbt]?)", display)
    if not match:
        raise ValueError(display)
    suffix = match[2]
    if name.endswith(" DMG Multiplier"):
        unit = "coefficient"
    elif name in BASE + FINAL or name in {"Speed", "Rage", "Max Rage"}:
        unit = "flat"
    else:
        unit = "percent"
    if (suffix == "%") != (unit == "percent") or (suffix and suffix != "%" and unit != "flat"):
        raise ValueError(display)
    return Stat(name, display, float(match[1]) * SCALE.get(suffix, 1), unit)


def merge_page(rows: list[Stat], page: list[Stat]):
    """Accept only a continuous traversal from the top, with identical overlap."""
    if not rows:
        if tuple(r.name for r in page[:3]) != BASE:
            raise ValueError("Missing basic stats")
        overlap = 0
    else:
        overlap = next(
            (n for n in range(min(len(rows), len(page)), 1, -1) if rows[-n:] == page[:n]), 0
        )
        if not overlap or overlap == len(page):
            raise ValueError("No progress or changed stats")
    combined = rows + page[overlap:]
    if len({s.name for s in combined}) != len(combined):
        raise ValueError("Duplicate stat")
    return combined


def complete(rows):
    return tuple(r.name for r in rows[:3]) == BASE and tuple(r.name for r in rows[-3:]) == FINAL


def curve(points, offset=10):
    magnitude = abs(points)
    return copysign(min(magnitude, 100 * magnitude / (100 + magnitude) + offset), points) / 100


def shuriken_hit(
    stats,
    catalog,
    *,
    critical=False,
    boss=False,
    defense=0,
    reduction=0,
    final_reduction=0,
    crit_resistance=0,
):
    """Ordinary 50% Shuriken, landed in PvE. No temporary buffs or other target effects."""
    move = catalog["attacks"][catalog["ordinary_shuriken"]]
    tags = [catalog["tags"][key] for key in move["tags"]]
    rules = catalog["damage"]
    damage = stats["Final ATK"] * (
        move["atk_coefficient"] + stats.get("Shuriken DMG Multiplier", 0)
    )
    damage *= prod(1 + stats.get(tag + " DMG", 0) / 100 for tag in tags)
    if critical:
        bonus = (
            stats["Crit Damage %"] - 100 + sum(stats.get(tag + " Crit DMG", 0) for tag in tags)
        )
        damage *= 1 + bonus / 100 * (1 - crit_resistance / 100)
    damage = max(damage - defense, damage * rules["defense_floor"]) * max(
        0, 1 - curve(reduction, rules["curve_offsets"]["reduction"])
    )
    damage *= stats.get("DMG Boost", 100) / 100
    if boss:
        damage *= 1 + stats.get("DMG vs Boss", 0) / 100
    damage *= stats.get("Final DMG Boost", 100) / 100
    return floor(
        damage * max(0, 1 - curve(final_reduction, rules["curve_offsets"]["final_reduction"]))
    )
