"""Freeze development folds and reserve new Wukong attempts for confirmation."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from rogue_bot.bootstrap.config import data_dir
from tools.profile_wukong import profile

VERSION = 1
PARTS = ("train", "validation", "final")
FAMILIES = {
    "train": ("aimed_fan", "parallel_rows"),
    "validation": ("crossfire", "staggered_rows"),
    "final": ("rotating_ring", "pincer"),
}
DENSITIES = (0.8, 1.0, 1.2)
COMPOSITIONS = (("bat", "owl"), ("wisp", "golem"), ("ice", "elite"))


@dataclass(frozen=True)
class Scenario:
    world: int
    perception: int
    upgrades: int
    actions: int
    delay: int
    density: float
    composition: tuple[str, str]
    family: str


def scenario(part: str, index: int) -> Scenario:
    """Reuse the same index for paired pilots. Each stream has its own residue mod 12."""
    if index < 0:
        raise ValueError("Negative scenario index")
    offset = PARTS.index(part)
    seed = VERSION * 10_000_000 + 12 * index + 4 * offset
    # A Latin square holds out triples while covering every pair in each partition.
    delay, density = index % 3, index // 3 % 3
    composition = (delay + density + offset) % 3
    return Scenario(
        seed,
        seed + 1,
        seed + 2,
        seed + 3,
        delay + 1,
        DENSITIES[density],
        COMPOSITIONS[composition],
        FAMILIES[part][index % 2],
    )


def check_sources(fold, *, train=(), validation=(), final=()):
    """Check original recording IDs for windows, noisy copies and delayed replays."""
    assigned = set()
    for part, ids in zip(PARTS, (train, validation, final), strict=True):
        if not assigned.isdisjoint(fold[part]):
            raise ValueError(f"Overlapping source in {part}")
        assigned.update(fold[part])
        if not set(ids).issubset(fold[part]):
            raise ValueError(f"Unknown or misplaced source in {part}")


def _groups(rows):
    parents = {row["id"]: row["previous"] for row in rows}
    if len(parents) != len(rows):
        raise ValueError("Duplicate recording ID")
    groups = {}
    for name in parents:
        if not name.startswith("attempt-") or Path(name).name != name:
            raise ValueError("Invalid recording ID")
        current = name
        seen = set()
        while current is not None:
            if current in seen or current not in parents:
                raise ValueError(f"Cyclic or missing previous for {name}")
            seen.add(current)
            groups[name] = current
            current = parents[current]
    return groups


def _verify(root, rows):
    logs = set()
    frames = {}
    for row in rows:
        name = row["id"]
        digest = hashlib.sha256()
        previous = None
        bosses = Counter()
        labelled = 0
        with (root / name / "samples.jsonl").open("rb") as file:
            for line in file:
                digest.update(line)
                event = json.loads(line)
                if event["event"] == "continued":
                    if previous is not None or not event["previous"]:
                        raise ValueError(f"Ambiguous parent in {name}")
                    previous = event["previous"]
                if event["event"] == "flight":
                    labelled += int("boss" in event)
                    if boss := event.get("boss"):
                        bosses[boss] += 1
                    key = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).digest()
                    if frames.setdefault(key, name) != name:
                        raise ValueError(f"Copied flight in {name}")
        sha = digest.hexdigest()
        if sha in logs:
            raise ValueError(f"Duplicate log {name}")
        logs.add(sha)
        if (
            row["issues"]
            or sha != row["samples_sha256"]
            or previous != row["previous"]
            or labelled != row["boss_frames"]
            or bosses != row["bosses"]
        ):
            raise ValueError(f"Stale or invalid catalog entry for {name}")


def split(root: Path, development: list[dict], final: list[dict]):
    rows = development + final
    groups = _groups(rows)
    _verify(root, rows)
    reserved = sorted(r["id"] for r in final)
    known = {groups[r["id"]] for r in development}
    if known.intersection(groups[name] for name in reserved):
        raise ValueError("Final recordings overlap development")
    usable = sorted(r["id"] for r in development if r["boss_frames"])
    runs = sorted({groups[name] for name in usable})
    if len(runs) < 2:
        raise ValueError("Need at least two independent runs")
    boss_runs = Counter()
    folds = []
    for run in runs:
        validation = [name for name in usable if groups[name] == run]
        train = [name for name in usable if groups[name] != run]
        boss_runs.update({b for r in development if r["id"] in validation for b in r["bosses"]})
        folds.append(
            dict(
                held_out=run,
                train=train,
                validation=validation,
                final=reserved,
                profile=profile(root / name for name in train),
            )
        )
    manifest = dict(
        version=VERSION,
        groups=groups,
        development=sorted(r["id"] for r in development),
        final=reserved,
        boss_runs=boss_runs,
        folds=folds,
        samples_sha256={r["id"]: r["samples_sha256"] for r in rows},
        synthetic={part: [asdict(scenario(part, i)) for i in range(18)] for part in PARTS},
    )
    content = json.dumps(manifest, sort_keys=True, allow_nan=False).encode()
    return dict(split_id=hashlib.sha256(content).hexdigest(), **manifest)


def read_catalog(path: Path):
    with path.open(encoding="utf-8") as file:
        return list(map(json.loads, file))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("development", type=Path, help="Frozen development catalog")
    parser.add_argument(
        "--final", type=Path, help="Separate catalog of consecutive new attempts"
    )
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    args = parser.parse_args()
    report = split(
        args.root,
        read_catalog(args.development),
        read_catalog(args.final) if args.final else [],
    )
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
