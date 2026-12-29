"""Read-only comparison of Rogue Legend's static Android tables with the HQ reference."""

import argparse
import json
import re
import subprocess
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "src/rogue_bot/domain/build.json"
DIRECTORY = "/sdcard/Android/data/com.pockethaven.roguelegend/files/external_configs"
FILENAME = re.compile(r"[a-f0-9]{64}\.json")
RUNE = r"runes[.](weapon|armor|ring|accessory)[.][a-z0-9_]+"
TABLES = "equipmentDataById|skillTreesById|materialFamilies|" + RUNE


def device_tables(serial):
    def read(*args):
        return subprocess.check_output(["adb", "-s", serial, "exec-out", *args], timeout=30)

    # Select tables on-device. Never interpolate unchecked filenames in shell commands.
    files = read(f"cd {DIRECTORY} && grep -lE '{TABLES}' *.json").decode().splitlines()
    for name in sorted(files):
        if FILENAME.fullmatch(name):
            yield name, read("cat", f"{DIRECTORY}/{name}")


def local_tables(directory):
    for path in sorted(directory.glob("*.json")):
        if FILENAME.fullmatch(path.name) and not path.is_symlink():
            yield path.name, path.read_bytes()


def costs(entries):
    return [[v["currencyId"], v["amount"]] for v in entries if v["type"] == "Currency"]


def equipment(data, reference, details):
    pieces = data["equipmentDataById"]
    summary: dict[str, object] = dict(
        count=len(pieces),
        missing=sorted(reference.keys() - pieces.keys()),
        extra=sorted(pieces.keys() - reference.keys()),
        ss=sorted(key for key, piece in pieces.items() if piece.get("isSSTier")),
    )
    if details:
        levels = data["equipmentLevelUpCosts"]
        awake = data["equipmentAwakening"]
        summary.update(
            level_costs=[costs(row) for row in levels["levelUpCostsByLevel"]],
            cap_costs={
                level: costs([entry])
                for level, entry in levels["maxLevelUpCostsByLevel"].items()
            },
            scaling=data["equipmentBaseStatsScalingByLevelUpRange"]["scalingByStatName"],
            power_weights=data["equipmentStatsToPowerScoreWeights"],
            merges=data["equipmentMergeRules"],
            awakening=dict(
                minimum=awake["minRarity"],
                main=costs(awake["awakeningMainCosts"]),
                secondary=costs(awake["awakeningSecondaryCosts"]),
            ),
        )
    return summary


def skill_nodes(trees, details):
    result = []
    for tree, definition in trees.items():
        for position, node in definition["nodesById"].items():
            skill = node.get("localDataId", "")
            if "shuriken" in skill.lower():
                info = dict(tree=tree, position=position, skill=skill, levels=node["maxLevel"])
                if details:
                    info["prices"] = [costs(price) for price in node["priceDatasByLevel"]]
                    info["minutes"] = node.get("unlockDurationMinutesByLevel", [])
                result.append(info)
    return dict(trees=len(trees), shuriken=result)


def inspect_tables(tables, reference, details=False):
    """Report each cached variant separately. Presence does not mean a table is active."""
    variants = []
    mentioned = set()
    for name, raw in tables:
        text = raw.decode("utf-8-sig")
        if not re.search(TABLES, text):
            continue
        data = json.loads(text)
        if not isinstance(data, dict):
            continue
        if "equipmentDataById" in data:
            variants.append(
                dict(file=name, equipment=equipment(data, reference["gear"], details))
            )
        if "skillTreesById" in data:
            variants.append(
                dict(file=name, skills=skill_nodes(data["skillTreesById"], details))
            )
        if "materialFamilies" in data and "levels" in data:
            info = dict(
                minimum=data["minRarity"],
                after_chapter=data["unlockAfterCompletingChapter"],
                levels=len(data["levels"]),
            )
            if details:
                info["costs"] = [
                    dict(materials=costs(row["materials"]), price=costs(row["price"]))
                    for row in data["levels"]
                ]
            variants.append(dict(file=name, infusion=info))
        mentioned.update(match[0] for match in re.finditer(RUNE, text))
    if not variants and not mentioned:
        raise ValueError("No matching external_configs tables")
    return dict(
        reference_version=reference["version"],
        variants=variants,
        rune_references=sorted(mentioned),
        unreferenced_runes=sorted(reference["runes"].keys() - mentioned),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--serial", help="ADB serial of the running game device")
    source.add_argument("--directory", type=Path, help="Local copy of external_configs")
    parser.add_argument(
        "--details", action="store_true", help="Include upgrade costs, scaling, and merge rules"
    )
    args = parser.parse_args()
    tables = device_tables(args.serial) if args.serial else local_tables(args.directory)
    reference = json.loads(CATALOG.read_text(encoding="utf-8"))
    try:
        report = inspect_tables(tables, reference, args.details)
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
