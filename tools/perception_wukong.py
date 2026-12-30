"""Audit development labels, recorded tracks and paired offline sensor modes."""

import argparse
import hashlib
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import pairwise
from math import ceil, dist
from pathlib import Path

import cv2

from rogue_bot.adapters.vision import time_attack as vision
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.time_attack import HERO_RADIUS, Motion
from rogue_bot.domain.time_attack_sim import FRAME_AGE, SEND_TIME, TICK
from rogue_bot.domain.time_attack_survival import Survival
from tools.boss_wukong import DAMAGE
from tools.damage_wukong import flight_rows
from tools.split_wukong import scenario
from tools.train_wukong import Sensors


def summary(values):
    data = sorted(values)
    result = {"n": len(data)}
    if data:
        result.update(
            {f"p{p}": round(data[ceil(len(data) * p / 100) - 1], 3) for p in (50, 95, 99)}
        )
        result["min"] = round(data[0], 3)
        result["max"] = round(data[-1], 3)
    return result


def match(labels, points):
    """Maximum one-to-one matches inside the annotation tolerance."""
    edges = [
        sorted((dist(a, b), j) for j, b in enumerate(points) if dist(a, b) <= 5) for a in labels
    ]
    owner = {}

    def assign(i, seen):
        for _, j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or assign(owner[j], seen):
                owner[j] = i
                return True
        return False

    for i in range(len(edges)):
        assign(i, set())
    return {i: j for j, i in owner.items()}


def fresh(row):
    return [s for s in row["shots"] if s[5] == 0]


def interpolate(points, seconds):
    for (a, p), (b, q) in pairwise(points):
        if a <= seconds <= b + 1e-8:
            return tuple(x + (y - x) * ((seconds - a) / (b - a)) for x, y in zip(p, q))
    return None


def forecast(rows, cuts, groups):
    horizons = (100, 250, 500)
    errors = {ms: [] for ms in horizons}
    available = Counter()
    danger = Counter()
    for group in groups:
        frames = group["frames"]
        for i, frame in enumerate(frames):
            row = rows[frame - 1]
            tracks = fresh(row)
            active = [t for t in group["points"] if i < len(t)]
            hits = match([t[i] for t in active], [s[1:3] for s in tracks])
            end = (
                cuts[bisect_right(cuts, frame - 1)] if cuts and cuts[-1] >= frame else len(rows)
            )
            for k, t in enumerate(active):
                points = [
                    (rows[f - 1]["capture"] - row["capture"], p)
                    for f, p in zip(frames[i:], t[i:])
                    if f <= end
                ]
                if len(points) < 2:
                    continue
                # A conservative reachable disk intersected with the movement bounds.
                for step in range(11):
                    p = interpolate(points, step * TICK)
                    if (
                        p
                        and 39 <= p[0] <= 281
                        and 403 <= p[1] <= 619
                        and dist(row["hero"], p) <= 36 * step + HERO_RADIUS + 5
                    ):
                        danger["visible"] += 1
                        danger["matched"] += k in hits
                        break
                for ms in horizons:
                    dt = ms / 1000
                    target = interpolate(points, dt)
                    if not target:
                        continue
                    available[ms] += 1
                    if k in hits:
                        _, x, y, vx, vy, _ = tracks[hits[k]]
                        errors[ms].append(dist((x + dt * vx, y + dt * vy), target))
    return dict(
        danger=danger,
        errors_px={ms: dict(available=available[ms], **summary(errors[ms])) for ms in horizons},
    )


def paired(index, wave, ticks):
    spec = scenario("train", index)
    results = {}
    for mode, delay in (
        ("ideal", 0),
        ("tracked", 0),
        ("delayed", spec.delay),
        ("e0", spec.delay),
        ("e1", spec.delay),
    ):
        sim = Survival(spec.world, wave=wave, delay=delay, ticks=ticks, start_at_warning=True)
        sensors = Sensors("tracked" if mode == "delayed" else mode, spec.perception)
        pilot = Motion()
        if mode == "e0":
            shadow = Motion()
            alternate = Sensors("e1", spec.perception)
            disagreements = 0
        while not sim.done:
            now = sim.now
            arena, shots, enemies = sensors.read(sim)
            command = pilot.plan(arena, shots, enemies, now, now + FRAME_AGE).path[0]
            if mode == "e0":
                other = shadow.plan(*alternate.read(sim), now, now + FRAME_AGE)
                disagreements += command != other.path[0]
                shadow.sent(arena.hero, command, now + SEND_TIME)
            pilot.sent(arena.hero, command, now + SEND_TIME)
            sim.step(command)
        results[mode] = dict(
            ticks=sim.tick, damage=sum(e.value for e in sim.events if e.name in DAMAGE)
        )
        if mode == "e0":
            results[mode]["different_e1"] = disagreements
    return dict(index=index, wave=wave, delay=spec.delay, results=results)


def frame_metrics(labels, images, radius):
    counts = Counter()
    hero = []
    shelter = []
    for label in labels:
        row = images[label["image"]]
        center = label["hero"]
        hero.append(dist(center, row["hero"]))
        shots = [p for p in label["shots"] if dist(p, center) <= radius]
        seen = [s[1:3] for s in fresh(row) if dist(s[1:3], center) <= radius]
        counts["visible"] += len(shots)
        counts["detected"] += len(seen)
        counts["matched"] += len(match(shots, seen))
        counts["warnings"] += label["warning"]
        counts["missed_warning"] += label["warning"] and not row["warnings"]
        counts["extra_warning"] += not label["warning"] and bool(row["warnings"])
        if label["shelter"]:
            counts["shelters"] += 1
            if row.get("shelter"):
                shelter.append(dist(label["shelter"], row["shelter"]))
    return counts, hero, shelter


def timings(rows, cuts, stats):
    streak = 0
    previous = None
    for i, row in enumerate(rows):
        density = "dense" if len(row["shots"]) >= 20 else "quiet"
        group = stats[density]
        group["capture_to_log_ms"].append(1000 * (row["elapsed"] - row["capture"]))
        if i in cuts or density != previous:
            streak = 0
        if not row["sent"]:
            streak += 1
            if (
                i + 1 in cuts
                or i + 1 == len(rows)
                or rows[i + 1]["sent"]
                or (len(rows[i + 1]["shots"]) >= 20) != (density == "dense")
            ):
                group["unsent_streak"].append(streak)
        else:
            streak = 0
            if row.get("contact_end") is not None:
                group["capture_to_contact_log_ms"].append(
                    1000 * (row["contact_end"] - row["capture"])
                )
        if i and i not in cuts:
            group["interval_ms"].append(1000 * (row["capture"] - rows[i - 1]["capture"]))
        previous = density


def blink(folder, rows, run, intervals, signals, resets):
    events = sorted(
        (w["frame"], w["label"]) for w in run["windows"] if w["label"] in ("loss", "uncertain")
    )
    events.extend((c["frame"], "gain") for c in run["changes"])
    for (a, left), (b, right) in pairwise(sorted(events)):
        if left == right == "loss":
            intervals.append(rows[b - 1]["capture"] - rows[a - 1]["capture"])
    for frame, kind in events:
        if kind != "loss":
            continue
        t = rows[frame - 1]["capture"]
        for index in range(max(0, frame - 40), min(len(rows), frame + 40)):
            row = rows[index]
            delta = row["capture"] - t
            if not -1 <= delta < 1:
                continue
            group = "before" if delta < 0 else "hit" if delta == 0 else "after"
            counts = signals[group]
            counts["flights"] += 1
            counts["resets_after"] += index + 1 in resets
            counts["shots"] += len(row["shots"])
            counts["held_tracks"] += sum(s[5] > 0 for s in row["shots"])
            if row["image"]:
                image = cv2.imread(str(folder / row["image"]))
                counts["images"] += 1
                counts["shield"] += vision._shielded_hero(image) is not None


def audit(root, split, damage, manual, trajectories):
    names = {name for fold in split["folds"] for name in fold["validation"]}
    if (
        names != set(damage["runs"])
        or damage["split_id"] != split["split_id"]
        or names.intersection(split["final"])
        or not names <= set(split["development"])
        or any(Path(n).name != n or not n.startswith("attempt-") for n in names)
        or trajectories["attempt"] not in names
        or any(label["attempt"] not in names for label in manual["labels"])
    ):
        raise ValueError("Expected development folds only")
    latency = defaultdict(lambda: defaultdict(list))
    counts = Counter()
    centers, shelters, comparisons, intervals = [], [], [], []
    signals = defaultdict(Counter)
    predictions = {}
    for name in sorted(names):
        folder = root / name
        data = (folder / "samples.jsonl").read_bytes()
        if hashlib.sha256(data).hexdigest() != split["samples_sha256"][name]:
            raise ValueError(f"Changed recording {name}")
        records = list(map(json.loads, data.splitlines()))
        contact = None
        for record in records:
            if record["event"] == "contact" and record["pressure"] and not record.get("error"):
                contact = record["elapsed"]
            elif record["event"] != "buffered_image":
                if record["event"] == "flight":
                    record["contact_end"] = contact
                contact = None
        rows, resets = flight_rows(records)
        cuts = set(resets)
        for i, (a, b) in enumerate(pairwise(rows), 1):
            if b["capture"] - a["capture"] > 0.24 or any(
                a.get(k) != b.get(k) for k in ("episode", "generation", "boss")
            ):
                cuts.add(i)
        timings(rows, cuts, latency)
        run = damage["runs"][name]
        blink(folder, rows, run, intervals, signals, set(resets))
        images = {r["image"]: r for r in rows if r["image"]}
        labels = [label for label in manual["labels"] if label["attempt"] == name]
        stats, hero, shelter = frame_metrics(labels, images, manual["radius"])
        counts.update(stats)
        centers.extend(hero)
        shelters.extend(shelter)
        if name == trajectories["attempt"]:
            predictions = forecast(rows, sorted(cuts), trajectories["trajectories"])
        extra = [
            dict(hero=w["manual_hero"], image=w["image"])
            for w in run["windows"]
            if w.get("manual_hero")
        ]
        for label in labels + extra:
            image = label["image"]
            row = images[image]
            jpeg = cv2.imread(str(folder / image))
            arena = vision.observe(jpeg)
            old = vision._cloud_hero(jpeg) if vision._hud(jpeg) else None
            comparisons.append(
                dict(
                    attempt=name,
                    image=image,
                    additional=label in extra,
                    recorded_px=dist(row["hero"], label["hero"]),
                    previous_jpeg_px=dist(old[0], label["hero"]) if old else None,
                    jpeg_px=dist(arena.hero, label["hero"]) if arena else None,
                    shield=vision._shielded_hero(jpeg) is not None,
                )
            )
    return dict(
        split_id=split["split_id"],
        counts=counts,
        hero_px=summary(centers),
        shelter_px=summary(shelters),
        jpeg=comparisons,
        forecasts=predictions,
        latency={d: {k: summary(v) for k, v in group.items()} for d, group in latency.items()},
        loss_intervals_s=summary(intervals),
        blink=signals,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    parser.add_argument("--pairs", type=int, default=3)
    args = parser.parse_args()
    result = audit(
        args.root,
        *(
            json.loads((args.work / path).read_text())
            for path in (
                "03/split.json",
                "04/report.json",
                "qa/manual.json",
                "qa/trajectories.json",
            )
        ),
    )
    result["paired"] = [
        paired(i, wave, 180) for i in range(args.pairs) for wave in (6, 12, 13, 15, 17, 18, 24)
    ]
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
