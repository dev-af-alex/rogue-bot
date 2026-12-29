"""One ordered inventory observation. Positions identify copies only within this scan."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rune:
    slot: str
    rarity: str
    text: str
    quantity: int
    key: str | None


@dataclass(frozen=True)
class Item:
    key: str
    name: str
    slot: str
    position: str | None
    rarity: str
    rank: int
    level: int
    limit: int
    basic: list[str]
    infusion: int
    bonuses: list[str]
    sockets: list[Rune | str]


@dataclass(frozen=True)
class Inventory:
    items: list[Item]
    runes: list[Rune]


POSITIONS = ("weapon", "armor", "ring_left", "ring_right", "accessory_left", "accessory_right")


def letters(text):
    return re.sub("[^a-z]", "", text.lower())


def identify_item(title, position, catalog):
    matches = [
        (key, item)
        for key, item in catalog["gear"].items()
        if letters(title) == letters(item["name"])
    ]
    if len(matches) != 1:
        raise ValueError(title)
    key, item = matches[0]
    if position and position.split("_")[0] != item["slot"]:
        raise ValueError(position)
    return key, item


# Long trigger sentences use different wording from the short Rogue HQ titles.
TRIGGERS = {
    "hp_regen_per_turn": "of your max hp per turn",
    "low_hp_final_dr": "hp your final dmg reduction is increased",
    "burn_heal": "apply burn heal yourself",
    "first_turn_final_dr": "on the first turn your final dmg reduction",
    "combo_shield": "combo hits gain a shield",
    "crit_vs_wound": "crit rate vs enemies with wound",
    "skill_ignore_dr": "skill ignore dmg reduction",
    "shuriken_atk_stack": "when a shuriken hits",
    "cleave_crit_reduce_dr": "every time cleave critically strikes",
    "battle_start_shield": "at battle start",
    "basic_atk_reduce_enemy_atk": "every basic attack reduces the enemys atk",
    "rage_atk_reduce_hp": "every ultimate attack reduces the enemys max hp",
    "combo_def_buff": "after each combo attack increase your def",
    "resist_stun_freeze": "resist stun freeze",
}


def rune(slot, rarity, text, catalog, quantity=1):
    text = re.sub(r"°[%.]?", "%", " ".join(text.split())).lstrip("@®♦© ")
    text = text.replace(" us ", " vs ")
    if not letters(text) or quantity < 1:
        raise ValueError(text)
    label = (
        letters(text).removeprefix("unique").replace("attack", "atk").replace("dmgcrit", "crit")
    )
    stat = re.sub(r"\s*[+-]\d+(?:\.\d+)?%?$", "", text.removeprefix("[Unique] "))
    matches = []
    for key, entry in catalog["runes"].items():
        if entry["slot"] != slot:
            continue
        name = letters(entry["name"]).replace("attack", "atk").replace("dmgcrit", "crit")
        trigger = TRIGGERS.get(key.split(".")[-1])
        stat_labels = [row[1] for effect in entry["effects"] for row in effect.get("stats", [])]
        if (
            label == name
            or stat in stat_labels
            or (trigger and letters(trigger).replace("attack", "atk") in label)
        ):
            matches.append(key)
    return Rune(slot, rarity, text, quantity, matches[0] if len(matches) == 1 else None)


def validate(inventory):
    if tuple(item.position for item in inventory.items[:6]) != POSITIONS:
        raise ValueError("Missing or repeated equipped position")
    for index, item in enumerate(inventory.items):
        if index >= 6 and item.position is not None:
            raise ValueError("Unexpected equipped position")
        if item.position and item.slot != item.position.split("_")[0]:
            raise ValueError("Wrong slot")
        if not 0 < item.level <= item.limit or not item.basic:
            raise ValueError("Incomplete item")
        for socket in item.sockets:
            if isinstance(socket, Rune):
                if socket.slot != item.slot or socket.quantity != 1:
                    raise ValueError("Wrong rune")
            elif socket not in ("locked", "empty"):
                raise ValueError("Unread socket")
    if any(stack.quantity < 1 for stack in inventory.runes):
        raise ValueError("Empty stack")
