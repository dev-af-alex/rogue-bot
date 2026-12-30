"""Read only local track metadata. Do not mix runs or bridge missing frames."""

import json
from pathlib import Path

from rogue_bot.domain.time_attack import Arena, Track
from rogue_bot.domain.time_attack_sim import BOSSES, VolleyFrame


def frame_from_sample(row: dict) -> VolleyFrame:
    at = row["capture"]

    def tracks(key, hits_key):
        hits = row.get(hits_key)
        return tuple(
            Track(
                ident,
                (x, y),
                vx,
                vy,
                at - age,
                hits[i] if hits is not None else (1 if vx == 0 and vy in (175, 90) else 2),
            )
            for i, (ident, x, y, vx, vy, age) in enumerate(row.get(key, ()))
        )

    def detections(key, group):
        if "detections" in row:
            return tuple((x, y) for x, y in row["detections"][key])
        return tuple(t.position for t in group if t.seen == at)

    shots = tracks("shots", "shot_hits")
    enemies = tracks("enemies", "enemy_hits")
    arena = Arena(
        tuple(row["hero"]),
        boss=row["boss"],
        boss_center=tuple(row["boss_center"]) if row.get("boss_center") else None,
        shelter=tuple(row["shelter"]) if row.get("shelter") else None,
        shots=detections("shots", shots),
        enemies=detections("enemies", enemies),
        hp_width=row.get("hp_width", 0),
        damage_flash=row.get("damage_flash", False),
        gems=tuple((x, y) for x, y in row.get("gems", ())),
        warnings=tuple((x, y) for x, y in row.get("warnings", ())),
        large_shots=tuple((x, y) for x, y in row.get("large_shots", ())),
    )
    return VolleyFrame(at, arena, shots, enemies)


def segments(directory: Path):
    """Keep only uninterrupted observations, including legacy logs without episode IDs."""
    current = []
    with (directory / "samples.jsonl").open(encoding="utf-8") as file:
        for line in file:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                if line.endswith("\n"):
                    raise
                break
            if row["event"] == "buffered_image" or (
                row["event"] == "contact" and row.get("pressure") and not row.get("error")
            ):
                continue
            flight = row["event"] == "flight" and "boss" in row
            if current and (
                not flight
                or any(
                    current[-1].get(k) != row.get(k) for k in ("boss", "episode", "generation")
                )
                or not 0 < row["capture"] - current[-1]["capture"] <= 0.24
            ):
                yield current
                current = []
            if flight:
                current.append(row)
    if current:
        yield current


def volleys(directory: Path) -> list[tuple[VolleyFrame, ...]]:
    return [
        tuple(map(frame_from_sample, group))
        for group in segments(directory)
        if len(group) > 1 and group[0]["boss"] in BOSSES
    ]
