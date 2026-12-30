"""Read only local track metadata. Do not mix runs or bridge missing frames."""

import json
from pathlib import Path

from rogue_bot.domain.time_attack import Arena, Track
from rogue_bot.domain.time_attack_sim import BOSSES, VolleyFrame


def _frame(row: dict) -> VolleyFrame:
    at = row["capture"]

    def tracks(key):
        return tuple(
            Track(ident, (x, y), vx, vy, at - age, 1 if vx == 0 and vy in (175, 90) else 2)
            for ident, x, y, vx, vy, age in row.get(key, ())
        )

    shots = tracks("shots")
    enemies = tracks("enemies")
    arena = Arena(
        tuple(row["hero"]),
        boss=row["boss"],
        boss_center=tuple(row["boss_center"]) if row.get("boss_center") else None,
        shelter=tuple(row["shelter"]) if row.get("shelter") else None,
        shots=tuple(t.position for t in shots if t.seen == at),
        enemies=tuple(t.position for t in enemies if t.seen == at),
        warnings=tuple((x, y) for x, y in row.get("warnings", ())),
        large_shots=tuple((x, y) for x, y in row.get("large_shots", ())),
    )
    return VolleyFrame(at, arena, shots, enemies)


def volleys(directory: Path) -> list[tuple[VolleyFrame, ...]]:
    clips = []
    current = []

    def flush():
        if len(current) > 1:
            clips.append(tuple(current))
        current.clear()

    with (directory / "samples.jsonl").open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            if row["event"] == "contact":
                continue
            if row["event"] != "flight" or row.get("boss") not in BOSSES:
                flush()
                continue
            if current and (
                current[-1].arena.boss != row["boss"]
                or not 0 < row["capture"] - current[-1].capture <= 0.24
            ):
                flush()
            current.append(_frame(row))
    flush()
    return clips
