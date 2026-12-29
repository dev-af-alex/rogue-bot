"""Normalize account exports and saved simulations without mixing them with game OCR."""

import math
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime

from rogue_bot.domain.inventory import POSITIONS, Item, Rune

HQ = "rogue-planner-rogue-hq-export"
PLANNER = "rogue-legend-planner-build"
EQUIPMENT = "rogue-legend-equipment-loadout-v1"
SLOTS = ("Weapon", "Armor", "LeftRing", "RightRing", "LeftAccessory", "RightAccessory")
RARITIES = ("Common", "Great", "Rare", "Epic", "Legendary", "Mythic")
PLUS = ("One", "Two", "Three", "Four")


def require(ok):
    if not ok:
        raise ValueError("Invalid or inconsistent build")


def number(value, lower=0, upper=1000):
    require(type(value) is int and lower <= value <= upper)
    return value


def rows(value, maximum=10000):
    require(isinstance(value, list) and len(value) <= maximum)
    return value


def grade(value):
    match = re.fullmatch(r"(\w+?)(?:Plus(One|Two|Three|Four)| \+([1-4]))?", value)
    if not match or match[1] not in RARITIES:
        raise ValueError("Unknown rarity")
    rank = PLUS.index(match[2]) + 1 if match[2] else int(match[3] or 0)
    require(rank <= {"Epic": 2, "Legendary": 3, "Mythic": 4}.get(match[1], 0))
    return match[1], rank


@dataclass(frozen=True)
class Piece:
    key: str
    rarity: str
    level: int
    cap: int
    sockets: int
    infusion: int
    position: int
    runes: list
    filled: int = 0


def account(data):
    sections = data["sections"]
    status = data.get("sectionStatus", {})
    ids = set()
    for name in ("equipmentRunes", "infusion", "equippedBuild", "account"):
        section = sections.get(name) or {}
        require(status.get(name, {}).get("ok", True) and section.get("ok", True))
        for uid in (section.get("uid"), (section.get("user") or {}).get("uid")):
            if uid is not None and uid != "":
                require(
                    type(uid) in (str, int) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", str(uid))
                )
                ids.add(str(uid))
    require(len(ids) <= 1)
    stock = sections["equipmentRunes"]
    equipped = sections["equippedBuild"]["build"]
    worn = {}
    for entry in rows(equipped["slots"], 6):
        if entry and entry.get("id"):
            slot = entry["slot"]
            require(slot in SLOTS and slot not in worn)
            worn[slot] = entry
    placements = {slot: [] for slot in worn}
    unplaced = Counter()
    for r in rows(equipped["runes"]):
        slot = r.get("onSlot")
        if slot == "gear":
            unplaced[r["runeId"], r["rarity"]] += 1
        elif slot:
            placements[slot].append((r["runeId"], r["rarity"]))
    pieces = []
    for row in rows(stock["pieces"]):
        # The eighth field binds infusion to this exact copy. Older exports
        # can be ambiguous for duplicate items, so require a fresh export.
        require(len(rows(row, 16)) >= 8)
        key, rank, level, cap, sockets, filled, slot, infusion = row[:8]
        number(filled, 0, number(sockets, 0, 5))
        position = -1
        if slot:
            position = SLOTS.index(slot)
            entry = worn.pop(slot)
            require(
                entry["id"] == key
                and grade(entry["rarity"]) == grade(rank)
                and entry["level"] == level
                and entry["runeSlots"] == sockets
                and len(placements[slot]) == filled
            )
        pieces.append(
            Piece(
                key,
                rank,
                level,
                cap,
                sockets,
                infusion,
                position,
                placements.get(slot, []),
                filled,
            )
        )
    require(not worn)
    # The flag on the stock row is not a reliable placement. Only onSlot
    # identifies a rune on the active set.
    pool = Counter()
    for row in rows(stock["runes"]):
        require(len(rows(row, 12)) >= 4)
        key, rank, slot = row[:3]
        require(key.split(".")[1] == slot.lower() and row[-1] in (0, 1))
        pool[key, rank] += 1
    require(unplaced.total() == sum(p.filled for p in pieces if p.position < 0))
    return next(iter(ids), None), pieces, pool, unplaced


def simulation(data):
    equipment = data["inputs"][EQUIPMENT]
    stock = equipment["owned"]
    items = rows(stock["items"])
    pool = Counter((r["id"], r["rank"]) for r in rows(stock["runes"]))
    worn = {}
    for index in range(6):
        entry = equipment[str(index)]
        copy = number(entry["copy"], 0, len(items) - 1)
        require(copy not in worn)
        original = items[copy]
        key = entry["id"]
        plan = entry["pieces"][key]
        require(
            original["id"] == key
            and all(original[k] == plan[k] for k in ("rank", "level", "levelCap", "infusion"))
        )
        sockets = rows(plan["runes"], 5)
        require(len(sockets) == original["sockets"])
        worn[copy] = (index, [(r["id"], r["rank"]) if r is not None else None for r in sockets])
    pieces = []
    for i, entry in enumerate(items):
        require(
            entry["copy"] == i
            and not entry.get("verifyInfusion")
            and not entry.get("plannerPreview")
        )
        position, runes = worn.get(i, (-1, []))
        pieces.append(
            Piece(
                entry["id"],
                entry["rank"],
                entry["level"],
                entry["levelCap"],
                entry["sockets"],
                entry["infusion"],
                position,
                runes,
            )
        )
    # The simulation makes every rune outside the selected loadout available.
    return None, pieces, pool, Counter()


def calculated(data):
    result = {}
    for mode in ("current", "targets"):
        values = data.get("calculated", {}).get(mode)
        if not values:
            continue
        selected = {}
        for field in ("base", "localBonus", "globalBonus", "final", "stats"):
            group = values.get(field)
            if isinstance(group, list) and len(group) == 3 and field != "stats":
                group = dict(zip(("HP", "ATK", "DEF"), group))
            if isinstance(group, dict):
                require(len(group) <= 1024)
                selected[field] = {
                    k: v
                    for k, v in group.items()
                    if len(k) <= 100 and type(v) in (int, float) and math.isfinite(v)
                }
        power = values.get("power")
        if type(power) in (int, float) and math.isfinite(power):
            selected["power"] = power
        result[mode] = selected
    return result


def team(sections):
    build = sections["equippedBuild"]["build"]
    result = {}
    for group in ("heroes", "pets", "mounts", "sentinels"):
        members = []
        for entry in rows(build.get(group) or [], 20):
            if not entry:
                continue
            member = {}
            for key in (
                "id",
                "name",
                "rarity",
                "level",
                "star",
                "awaken",
                "mastery",
                "evolved",
                "equipped",
            ):
                value = entry.get(key)
                if type(value) in (bool, int) or isinstance(value, str) and len(value) <= 100:
                    member[key] = value
            members.append(member)
        result[group] = members
    return result


def loadouts(sections, pieces):
    # Loadouts can reference items no longer owned. They do not determine the
    # active set. Translate stock indexes to indexes in our equipped-first list.
    bag_index = 6
    indexes = []
    for p in pieces:
        indexes.append(p.position if p.position >= 0 else bag_index)
        if p.position < 0:
            bag_index += 1
    pool = sections["equipmentRunes"]["runes"]
    result = []
    saved = sections.get("loadouts") or {}
    for preset in rows(saved.get("loadouts") or [], 10):
        gear = {}
        for slot, index in preset.get("gear", {}).items():
            if slot in SLOTS and type(index) is int and 0 <= index < len(pieces):
                position = POSITIONS[SLOTS.index(slot)]
                if pieces[index].key.split(".")[1] == position.split("_")[0]:
                    gear[position] = indexes[index]
        runes = []
        seen = set()
        taken = set()
        links = rows(preset.get("runes", []), 100)
        for link in links:
            if (
                not isinstance(link, list)
                or len(link) != 3
                or any(type(n) is not int for n in link)
            ):
                continue
            item, socket, r = link
            if (
                not 0 <= item < len(pieces)
                or not 0 <= r < len(pool)
                or indexes[item] not in gear.values()
                or not 0 <= socket < pieces[item].sockets
                or (item, socket) in seen
                or r in taken
            ):
                continue
            key, rank = pool[r][:2]
            if key.split(".")[1] != pieces[item].key.split(".")[1]:
                continue
            seen.add((item, socket))
            taken.add(r)
            runes.append(dict(item=indexes[item], socket=socket, key=key, rarity=rank))
        name = preset.get("name")
        hero = preset.get("hero")
        result.append(
            dict(
                name=name[:64] if isinstance(name, str) else "",
                hero=hero[:64] if isinstance(hero, str) else None,
                gear=gear,
                runes=runes,
                missing=number(preset.get("missing", 0)),
                ignored=len(links) - len(runes),
            )
        )
    return result


def import_build(data, catalog):
    require(data["version"] == 1 and type(data["version"]) is int)
    from_hq = data["format"] == HQ
    require(from_hq or data["format"] == PLANNER)
    uid, pieces, pool, unplaced = account(data) if from_hq else simulation(data)
    version = data.get("gameBuild")
    require(version is None or version == catalog["version"])
    date = data.get("exportedAt")
    if date is not None:
        date = datetime.fromisoformat(date).isoformat()

    def rune(pair, quantity=1):
        key, rarity = pair
        entry = catalog["runes"][key]
        require(
            RARITIES.index(entry["minimum"])
            <= RARITIES.index(rarity)
            <= RARITIES.index(entry["maximum"])
        )
        return Rune(entry["slot"], rarity, entry["name"], quantity, key)

    equipped = {}
    bag = []
    for piece in pieces:
        entry = catalog["gear"][piece.key]
        rarity, rank = grade(piece.rarity)
        require(RARITIES.index(rarity) >= RARITIES.index(entry["minimum"]))
        level = number(piece.level, 1, 100)
        cap = number(piece.cap, level, 100)
        limit = catalog["sockets"]["limits"].get(rarity, 0)
        opened = number(piece.sockets, 0, limit)
        sockets = ["empty"] * opened + ["locked"] * (5 - opened) if limit else []
        position = None
        if piece.position >= 0:
            position = POSITIONS[piece.position]
            require(
                position not in equipped
                and position.split("_")[0] == entry["slot"]
                and len(piece.runes) <= opened
            )
            unique = set()
            for i, pair in enumerate(piece.runes):
                if pair is None:
                    continue
                effect = rune(pair)
                require(effect.slot == entry["slot"] and pool[pair] > 0)
                pool[pair] -= 1
                if catalog["runes"][pair[0]]["unique"]:
                    require(pair[0] not in unique)
                    unique.add(pair[0])
                sockets[i] = effect
        elif piece.filled:
            sockets[:opened] = ["unknown"] * opened
        item = Item(
            piece.key,
            entry["name"],
            entry["slot"],
            position,
            rarity,
            rank,
            level,
            cap,
            [],
            number(piece.infusion, 0, 20 if rarity in ("Legendary", "Mythic") else 0),
            [],
            sockets,
        )
        if position:
            equipped[position] = asdict(item)
        else:
            bag.append(dict(asdict(item), filled=piece.filled))
    require(len(equipped) == 6)
    require(unplaced <= pool)

    def stacks(counts):
        return [asdict(rune(pair, n)) for pair, n in sorted(counts.items()) if n]

    return dict(
        source="hq" if from_hq else "planner",
        uid=uid,
        version=version,
        exported_at=date,
        items=[equipped[p] for p in POSITIONS] + bag,
        runes=stacks(pool - unplaced),
        team=team(data["sections"]) if from_hq else {},
        loadouts=loadouts(data["sections"], pieces) if from_hq else [],
        unplaced=stacks(unplaced),
        calculated={} if from_hq else calculated(data),
    )
