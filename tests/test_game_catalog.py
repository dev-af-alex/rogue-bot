"""Synthetic public config tables, without a running emulator."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.inspect_game_catalog import DIRECTORY, device_tables, inspect_tables, local_tables

REFERENCE = dict(
    version="test",
    gear={"one": {}, "two": {}},
    runes={"runes.weapon.test": {}, "runes.armor.test": {}},
)
PRICE = {"type": "Currency", "currencyId": "dust", "amount": 7}


class GameCatalogTest(unittest.TestCase):
    def test_team_references_exclude_unrelated_data(self):
        data = {
            "artifactDataById": {"artifact.one": {"rarity": "Epic", "unused": "ignore"}},
            "chapterToUnlock": 5,
            "artifactSetDataById": {"example": {"artifactIds": ["artifact.one"]}},
        }
        team = {
            "heroDataById": {"hero.test": {"rarity": "Rare"}},
            "heroSynergyChapterToCompleteToUnlock": 13,
            "heroSynergySlotUnlockStars": [0, 3, 6],
            "companionSkillSlotUnlockLevels": [0, 40, 70],
            "heroBaseStatsScalingByLevelUpRange": {"scalingByStatName": {}},
            "heroLevelUpCostsByRarity": {
                "Rare": {
                    "levelUpCostsByLevel": [{"priceDatas": [PRICE]}],
                    "starUpCostsByStar": [{"shardAmount": 12}],
                }
            },
        }
        report = inspect_tables(
            [("artifacts", json.dumps(data).encode()), ("team", json.dumps(team).encode())],
            REFERENCE,
            True,
        )
        artifacts, heroes = report["variants"]
        self.assertEqual(artifacts["artifacts"]["sets"], {"example": ["artifact.one"]})
        self.assertEqual(heroes["heroes"]["companion_levels"], [0, 40, 70])
        self.assertEqual(
            heroes["heroes"]["costs"]["Rare"], dict(levels=[[["dust", 7]]], shards=[12])
        )
        self.assertNotIn("ignore", json.dumps(report))

    def test_variants_are_not_combined(self):
        tables = [
            ("first", b'{"equipmentDataById":{"one":{"isSSTier":true}}}'),
            ("second", b'{"equipmentDataById":{"two":{}}}'),
            ("chest", b'{"reward":"runes.weapon.test","unrelated":"ignore_this"}'),
        ]
        report = inspect_tables(tables, REFERENCE)
        first, second = report["variants"]
        self.assertEqual(first["equipment"]["ss"], ["one"])
        self.assertEqual(first["equipment"]["missing"], ["two"])
        self.assertEqual(second["equipment"]["missing"], ["one"])
        self.assertEqual(report["unreferenced_runes"], ["runes.armor.test"])
        self.assertNotIn("ignore_this", json.dumps(report))

    def test_static_costs_and_shuriken_nodes(self):
        tree = {
            "nodesById": {
                "a": {
                    "localDataId": "shuriken_bonus",
                    "maxLevel": 1,
                    "priceDatasByLevel": [[PRICE]],
                },
                "b": {"localDataId": "unrelated"},
            }
        }
        data = dict(
            skillTreesById={"ninja": tree},
            materialFamilies={},
            minRarity="Legendary",
            unlockAfterCompletingChapter=30,
            levels=[{"materials": [PRICE], "price": []}],
        )
        with TemporaryDirectory() as directory:
            Path(directory, "a" * 64 + ".json").write_text(json.dumps(data), encoding="utf-8")
            Path(directory, "other.json").write_text("not JSON", encoding="utf-8")
            report = inspect_tables(local_tables(Path(directory)), REFERENCE, details=True)
        skills, infusion = report["variants"]
        nodes = skills["skills"]["shuriken"]
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["prices"], [[["dust", 7]]])
        self.assertEqual(infusion["infusion"]["costs"][0]["materials"], [["dust", 7]])

    def test_adb_reads_only_selected_json_filename(self):
        filename = "b" * 64 + ".json"
        names = (filename + "\r\n../other.json\n").encode()
        with patch(
            "tools.inspect_game_catalog.subprocess.check_output", side_effect=[names, b"{}"]
        ) as read:
            self.assertEqual(list(device_tables("fake")), [(filename, b"{}")])
        self.assertEqual(
            read.call_args.args[0],
            ["adb", "-s", "fake", "exec-out", "cat", f"{DIRECTORY}/{filename}"],
        )

    def test_missing_tables_fail_loudly(self):
        with self.assertRaises(ValueError):
            inspect_tables([], REFERENCE)
