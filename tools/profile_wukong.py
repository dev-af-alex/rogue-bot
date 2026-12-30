"""Measure visible movement and warning timing in private Time Attack logs."""

import argparse
import json
from collections import Counter, defaultdict
from itertools import groupby
from math import hypot, sin
from pathlib import Path
from statistics import median

from rogue_bot.domain.time_attack_survival import Survival


def simulated_density():
    """Fixed reference motion to compare approximate on-screen projectile counts."""
    counts = defaultdict(list)
    for wave in (1, 3, 6, 12, 18, 24):
        for i in range(10):
            sim = Survival(17 * i + 2, wave=wave, ticks=600, delay=1 + i % 3)
            while not sim.done:
                counts[sim.boss or "wave"].append(
                    sum(0 <= s.x < 318 and 72 <= s.y < 660 for s in sim.shots)
                )
                x, y = sim.hero
                sim.step(
                    (round(159 + 75 * sin(sim.now * 2) - x), round(525 + 30 * sin(sim.now) - y))
                )
    return {name: distribution(values) for name, values in counts.items()}


def distribution(values):
    data = sorted(values)
    if not data:
        return {"n": 0}
    return {
        "n": len(data),
        **{f"p{q}": round(data[round((len(data) - 1) * q / 100)], 3) for q in (10, 50, 90)},
    }


def motion(rows, key):
    # IDs restart across runs. Repeated predictions are not observations.
    tracks = defaultdict(list)
    epoch = 0
    prev = None
    for row in rows:
        at = row["capture"]
        if prev is not None and not 0 < at - prev <= 0.24:
            epoch += 1
        prev = at
        for ident, x, y, _, _, age in row.get(key, ()):
            if age == 0 and 80 < y < 550:
                tracks[epoch, ident].append((at, x, y))
    for track in tracks.values():
        t, x, y = track[0]
        dt = track[-1][0] - t
        if len(track) < 6 or dt < 0.3:
            continue
        vx, vy = (track[-1][1] - x) / dt, (track[-1][2] - y) / dt
        if vy < 10 or hypot(vx, vy) > 400:
            continue
        residual = median(
            hypot(a - x - vx * (s - t), b - y - vy * (s - t)) for s, a, b in track
        )
        yield hypot(vx, vy), abs(vx), residual


def intervals(rows):
    # Clip pauses to avoid counting the full time spent choosing a skill.
    at = rows[0]["capture"]
    elapsed = 0.0
    periods = []
    for row in rows:
        elapsed += max(0, min(0.12, row["capture"] - at))
        at = row["capture"]
        if row.get("shelter") or len(row.get("warnings", ())) > 10:
            if not periods or elapsed - periods[-1][1] > 0.28:
                periods.append([elapsed, elapsed])
            periods[-1][1] = elapsed
    return elapsed, [(a, b) for a, b in periods if b - a >= 0.4]


def profile(paths):
    groups = defaultdict(lambda: defaultdict(list))
    used = 0
    for path in sorted(set(p.resolve() for p in paths)):
        with (path / "samples.jsonl").open(encoding="utf-8") as file:
            rows = [
                r
                for line in file
                if line.endswith("\n")
                and (r := json.loads(line))["event"] == "flight"
                and "boss" in r
            ]
        if not rows:
            continue
        used += 1
        for boss, run in groupby(rows, lambda r: r["boss"]):
            frames = list(run)
            data = groups[boss or "wave"]
            duration, warnings = intervals(frames)
            data["segments_s"].append(duration)
            data["frames"].append(len(frames))
            data["warning_s"].extend(b - a for a, b in warnings)
            # Multiple lanes may flash within one sequence.
            starts = []
            for a, _ in warnings:
                if not starts or a - starts[-1] > 3:
                    starts.append(a)
            data["warning_period_s"].extend(b - a for a, b in zip(starts, starts[1:]))
            for key in ("shots", "enemies"):
                for speed, lateral, error in motion(frames, key):
                    data[key + "_speed"].append(speed)
                    data[key + "_abs_vx"].append(lateral)
                    data[key + "_line_error"].append(error)
            for row in frames:
                if point := row.get("boss_center"):
                    data["boss_x"].append(point[0])
                    data["boss_y"].append(point[1])
                data["shots_per_frame"].append(len(row["shots"]))
    if not used:
        raise ValueError("No boss-labelled flight schema found")
    result = {}
    for key, data in groups.items():
        fields = {k: distribution(v) for k, v in data.items() if k != "frames"}
        fields["frames"] = sum(data["frames"])
        for name in ("shots", "enemies"):
            fields[name + "_speed_modes"] = Counter(
                round(v / 10) * 10 for v in data[name + "_speed"]
            ).most_common(5)
        result[key] = fields
    return {"recordings": used, "groups": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", nargs="+", type=Path)
    parser.add_argument(
        "--compare-sim", action="store_true", help="Include 60 synthetic density checks"
    )
    args = parser.parse_args()
    report = profile(args.recordings)
    if args.compare_sim:
        report["simulated_shots_per_frame"] = simulated_density()
    print(json.dumps(report, indent=2))
