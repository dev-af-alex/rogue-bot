"""Synthetic public planner formats. No account data or credentials in fixtures."""

import unittest
from copy import deepcopy

from rogue_bot.adapters.catalog import build_catalog
from rogue_bot.domain.planner import EQUIPMENT, HQ, PLANNER, SLOTS, import_build

IDS = (
    "weapon.katana",
    "armor.gladiator_armor",
    "ring.valor",
    "ring.ninja",
    "accessory.serpent_eye",
    "accessory.voodoo_doll",
)
RUNE = "runes.weapon.final_dmg_boost"


def hq_export():
    pieces: list[list[str | int | None]] = [
        ["equipment." + key, "LegendaryPlusTwo", 68, 70, 2, int(i == 0), slot, 1]
        for i, (key, slot) in enumerate(zip(IDS, SLOTS))
    ]
    pieces.append(["equipment.ring.valor", "Common", 1, 10, 0, 0, None, 0])
    slots = [
        dict(slot=p[6], id=p[0], level=p[2], rarity=p[1], runeSlots=p[4]) for p in pieces[:6]
    ]
    return dict(
        format=HQ,
        version=1,
        sections=dict(
            equipmentRunes=dict(
                uid="sim",
                pieces=pieces,
                runes=[[RUNE, "Epic", "Weapon", 1], [RUNE, "Epic", "Weapon", 1]],
            ),
            equippedBuild=dict(
                uid="sim",
                build=dict(
                    slots=slots,
                    runes=[
                        dict(onSlot="Weapon", runeId=RUNE, rarity="Epic"),
                        dict(onSlot=None, runeId=RUNE, rarity="Epic"),
                    ],
                ),
            ),
            loadouts=dict(
                loadouts=[
                    dict(
                        name="Example",
                        hero="hero.default",
                        gear={"Weapon": 0},
                        runes=[[0, 0, 0]],
                        missing=2,
                    )
                ]
            ),
        ),
    )


def planner_export():
    pieces = hq_export()["sections"]["equipmentRunes"]["pieces"]
    items = [
        dict(
            id=p[0],
            rank="Legendary +2" if p[6] else "Common",
            level=p[2],
            levelCap=p[3],
            sockets=p[4],
            infusion=p[7],
            copy=i,
        )
        for i, p in enumerate(pieces)
    ]
    rune = dict(id=RUNE, rank="Epic")
    loadout = {"owned": dict(items=items, runes=[rune, rune])}
    for i, p in enumerate(items[:6]):
        item = {k: p[k] for k in ("rank", "level", "levelCap", "infusion")}
        item["runes"] = [None, rune if i == 0 else None]
        loadout[str(i)] = dict(id=p["id"], copy=i, pieces={p["id"]: item})
    return dict(
        format=PLANNER,
        version=1,
        gameBuild="0.671",
        inputs={EQUIPMENT: loadout},
        calculated=dict(
            current=dict(final=[1200, 240, 40], stats={"ComboChance": 0.2}, power=50)
        ),
    )


class PlannerTest(unittest.TestCase):
    def test_inventory_flag_also_counts_saved_loadouts(self):
        data = import_build(hq_export(), build_catalog())
        self.assertEqual(len(data["items"]), 7)
        self.assertEqual(data["items"][0]["rank"], 2)
        self.assertEqual(data["items"][0]["sockets"][0]["key"], RUNE)
        self.assertEqual(data["runes"][0]["quantity"], 1)
        self.assertEqual(data["unplaced"], [])
        self.assertEqual(data["loadouts"][0]["missing"], 2)
        self.assertEqual(data["loadouts"][0]["gear"], {"weapon": 0})

    def test_calculated_triplets_and_exact_selected_socket(self):
        data = import_build(planner_export(), build_catalog())
        self.assertEqual(
            data["calculated"]["current"]["final"], {"HP": 1200, "ATK": 240, "DEF": 40}
        )
        self.assertEqual(data["items"][0]["sockets"][1]["key"], RUNE)
        self.assertEqual(data["runes"][0]["quantity"], 1)

    def test_spare_rune_on_bag_gear_is_not_free(self):
        data = hq_export()
        stock = data["sections"]["equipmentRunes"]
        stock["pieces"][-1] = ["equipment.weapon.katana", "Legendary", 1, 10, 2, 1, None, 0]
        data["sections"]["equippedBuild"]["build"]["runes"][1]["onSlot"] = "gear"
        result = import_build(data, build_catalog())
        self.assertEqual(result["runes"], [])
        self.assertEqual(result["unplaced"][0]["quantity"], 1)
        self.assertEqual(result["items"][-1]["sockets"][:2], ["unknown", "unknown"])
        self.assertEqual(result["items"][-1]["filled"], 1)

    def test_old_presets_cannot_replace_the_active_set(self):
        data = hq_export()
        sections = data["sections"]
        gear = sections["equipmentRunes"]["pieces"]
        gear[0], gear[6] = gear[6], gear[0]
        preset = sections["loadouts"]["loadouts"][0]
        preset.update(gear={"Weapon": 6, "LeftRing": 0}, runes=[[0, 0, 0], [6, 1, 1]])
        sections["equippedBuild"]["build"]["heroes"] = [
            dict(id="hero.default", name="Rogue", level=15, unused="ignore")
        ]
        result = import_build(data, build_catalog())
        self.assertEqual(result["loadouts"][0]["gear"], {"weapon": 0, "ring_left": 6})
        self.assertEqual(result["loadouts"][0]["ignored"], 1)
        self.assertEqual(result["items"][2]["level"], 68)
        self.assertEqual(
            result["team"]["heroes"], [dict(id="hero.default", name="Rogue", level=15)]
        )

    def test_bad_inventory_never_guesses_equipment(self):
        for mutation in (
            lambda sections: sections["equipmentRunes"].update(uid="other"),
            lambda sections: sections["equipmentRunes"]["pieces"][0].pop(),
            lambda sections: sections["equipmentRunes"]["pieces"][0].__setitem__(7, 21),
            lambda sections: sections["equipmentRunes"]["runes"].clear(),
            lambda sections: sections["equippedBuild"]["build"]["slots"][0].update(
                id="unknown"
            ),
            lambda sections: sections["equippedBuild"]["build"]["runes"][0].update(
                onSlot="LeftRing"
            ),
        ):
            data = hq_export()
            mutation(data["sections"])
            with self.assertRaises((ValueError, KeyError)):
                import_build(data, build_catalog())

    def test_copy_and_unique_constraints(self):
        simulation = planner_export()
        loadout = simulation["inputs"][EQUIPMENT]
        original = deepcopy(loadout["0"])
        loadout["0"]["copy"] = 1
        with self.assertRaises(ValueError):
            import_build(simulation, build_catalog())
        loadout["0"] = original
        unique = dict(id="runes.weapon.extra_shuriken", rank="Mythic")
        loadout["owned"]["runes"] = [unique, unique]
        original["pieces"][original["id"]]["runes"] = [unique, unique]
        with self.assertRaises(ValueError):
            import_build(simulation, build_catalog())
