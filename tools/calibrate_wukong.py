"""Cross-validate mixed Wukong scenes using development folds only."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import groupby, pairwise
from math import atan2, degrees, hypot
from pathlib import Path

import cv2

from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.time_attack import MOVES, Motion
from rogue_bot.domain.time_attack_sim import BOSSES, FRAME_AGE, SEND_TIME, TICK, crosses
from tools.boss_wukong import DAMAGE
from tools.crossfire_wukong import episode
from tools.damage_wukong import flight_rows, scenes
from tools.profile_wukong import distribution, intervals, motion
from tools.split_wukong import check_sources

WAVES = {**{boss: i * 6 for i, boss in enumerate(BOSSES, 1)}, "13–17": 13}


def phase(fraction):
    return "early" if fraction > 2 / 3 else "middle" if fraction > 1 / 3 else "late"


def synthetic(job):
    index, wave, profile, protection = job
    long = wave == 1
    trial = episode(
        "validation",
        index,
        wave=wave,
        ticks=12000 if long else 1200,
        profile=profile,
        protection_ms=protection,
    )
    sim = trial.sim
    pilot = Motion()
    rows = []
    resets = 0
    tactics = Counter()
    while not sim.done and (long or sim.wave == wave or wave == 13 and sim.wave <= 17):
        observation = trial.read()
        if not long:
            boss = sim.encounter
            rows.append(
                dict(
                    capture=sim.now,
                    epoch=resets,
                    phase=phase(boss.hp / boss.maximum) if boss else "wave",
                    exposure=TICK,
                )
            )
        command = None
        if observation is None:
            resets += 1
            pilot.reset()
        else:
            arena, shots, enemies = observation
            decision = pilot.plan(arena, shots, enemies, sim.now, sim.now + FRAME_AGE)
            tactics[decision.tactic] += 1
            command = decision.path[0]
            pilot.sent(arena.hero, command, sim.now + SEND_TIME)
            if not long:
                rows[-1].update(
                    hero=arena.hero,
                    shots=[(s.id, *s.position, s.vx, s.vy, sim.now - s.seen) for s in shots],
                    warnings=arena.warnings,
                    shelter=arena.shelter,
                )
        start = len(sim.events)
        trial.step(command)
        if not long:
            rows[-1]["loss"] = sum(e.value for e in sim.events[start:] if e.name in DAMAGE)
            if rows[-1]["loss"]:
                rows[-1]["loss_at"] = sim.now
    return dict(
        index=index,
        wave=wave,
        protection_ms=protection,
        seconds=sim.now,
        end_wave=sim.wave,
        died=sim.terminated,
        missed=resets,
        tactics=tactics,
        damage=sum(e.value for e in sim.events if e.name in DAMAGE),
        rows=rows,
    )


def boss_hp(image):
    # The upper stripe is above most of the white lettering. The icon hides x < 38.
    mask = cv2.inRange(image[77:81, 38:302], (0, 0, 158), (155, 140, 255))
    red = (mask > 0).sum(axis=0) >= 2
    return (int(red.nonzero()[0][-1]) + 1) / 264 if red.any() else 0.0


def recordings(root, split, damage, names):
    for name in names:
        if (
            name not in split["development"]
            or name in split["final"]
            or Path(name).name != name
        ):
            raise ValueError("Expected development recordings only")
        data = (root / name / "samples.jsonl").read_bytes()
        if hashlib.sha256(data).hexdigest() != split["samples_sha256"][name]:
            raise ValueError("Changed recording")
        rows, resets = flight_rows(map(json.loads, data.splitlines()))
        resets = set(resets)
        losses = {
            w["frame"]: w["before"] - w["after"]
            for w in damage["runs"][name]["windows"]
            if w["label"] == "loss"
        }
        epoch = 0
        for i, (r, scene) in enumerate(zip(rows, scenes(rows), strict=True)):
            if i in resets or (i and r["capture"] - rows[i - 1]["capture"] > 0.24):
                epoch += 1
            r.update(epoch=epoch, loss=losses.get(i + 1, 0), scene=scene)
        for scene, group in groupby(rows, lambda r: r["scene"]):
            if scene not in WAVES:
                continue
            batch = list(group)
            last = None
            for r in batch:
                if scene == "13–17":
                    r["phase"] = "wave"
                elif r.get("image"):
                    file = root / name / r["image"]
                    if file.parent != root / name:
                        raise ValueError("Invalid image reference")
                    image = cv2.imread(str(file))
                    if image is None or image.shape[:2] != (693, 318):
                        raise ValueError("Invalid recording dimensions")
                    last = (r["capture"], phase(boss_hp(image)))
                    r["phase"] = last[1]
                else:
                    r["phase"] = (
                        last[1] if last and r["capture"] - last[0] <= 0.35 else "unknown"
                    )
            yield scene, batch


def proximity(row):
    x, y = row["hero"]
    shots = []
    for _, a, b, vx, vy, age in row["shots"]:
        a += vx * age
        b += vy * age
        if hypot(a - x, b - y) <= 60:
            shots.append(((a, b), (a + vx * TICK, b + vy * TICK)))
    exits = [
        (x + dx, y + dy)
        for dx, dy in MOVES
        if (dx or dy) and 50 <= x + dx <= 270 and 414 <= y + dy <= 608
    ]
    blocked = sum(any(crosses(a, b, (x, y), dest, 11) for a, b in shots) for dest in exits)
    return len(shots), blocked / len(exits) if exits else None


def burst_gaps(clip):
    """Proxy for volley timing, using newly detected tracks in uninterrupted clips."""
    starts = []
    for left, right in pairwise(clip):
        previous = {s[0] for s in left["shots"]}
        new = sum(s[0] not in previous and s[2] <= 350 for s in right["shots"])
        if new >= 3 and (not starts or right["capture"] - starts[-1] > 0.25):
            starts.append(right["capture"])
    return [b - a for a, b in pairwise(starts)]


def collect(groups, scene, rows):
    for row in rows:
        if "shots" in row:
            row["near"], row["blocked"] = proximity(row)
    for label, batch in [
        ("all", rows),
        *((key, list(g)) for key, g in groupby(rows, lambda r: r["phase"])),
    ]:
        fields = groups[scene, label]
        visible = [r for r in batch if "shots" in r]
        fields["loss_hp"].extend(r["loss"] for r in batch if r["loss"])
        for r in visible:
            fields["density"].append(len(r["shots"]))
            fields["near"].append(r["near"])
            if r["blocked"] is not None:
                fields["blocked"].append(r["blocked"])
        for _, group in groupby(visible, lambda r: r["epoch"]):
            clip = list(group)
            fields["burst_gap_s"].extend(burst_gaps(clip))
            for speed, lateral, error in motion(clip, "shots"):
                fields["speed"].append(speed)
                fields["absolute_angle_deg"].append(
                    degrees(atan2(lateral, (max(0, speed**2 - lateral**2)) ** 0.5))
                )
                fields["line_error"].append(error)
            _, warnings = intervals(clip)
            fields["warning_s"].extend(b - a for a, b in warnings)
            fields["warning_gap_s"].extend(b[0] - a[0] for a, b in pairwise(warnings))
        if "exposure" in batch[0]:
            # Simulation continues through blink gaps, including the terminal step.
            fields["exposure_s"].extend(r["exposure"] for r in batch)
        else:
            fields["exposure_s"].extend(
                b["capture"] - a["capture"]
                for a, b in pairwise(batch)
                if b["capture"] - a["capture"] <= 0.24
            )
        hits = [r.get("loss_at", r["capture"]) for r in batch if r["loss"]]
        fields["next_hit_s"].extend(b - a for a, b in pairwise(hits))


def summary(groups):
    output = {}
    for (scene, label), fields in sorted(groups.items()):
        seconds = sum(fields["exposure_s"])
        stats = {k: distribution(v) for k, v in fields.items() if k != "exposure_s"}
        stats.update(
            seconds=round(seconds, 3),
            damage=sum(fields["loss_hp"]),
            hp_per_min=round(60 * sum(fields["loss_hp"]) / seconds, 3) if seconds else None,
        )
        output.setdefault(scene, {})[label] = stats
    return output


def audit(base, root, workers):
    split = json.loads((base / "03/split.json").read_text())
    damage = json.loads((base / "04/report.json").read_text())
    if split["split_id"] != damage["split_id"]:
        raise ValueError("Mismatched data splits")
    real = defaultdict(lambda: defaultdict(list))
    simulated = defaultdict(lambda: defaultdict(list))
    jobs = []
    scenes_used = []
    for i, fold in enumerate(split["folds"]):
        check_sources(fold, train=fold["train"], validation=fold["validation"])
        if set(split["final"]) & set(fold["train"]):
            raise ValueError("Unexpected final source")
        observed = set()
        for scene, rows in recordings(root, split, damage, fold["validation"]):
            collect(real, scene, rows)
            observed.add(scene)
        for scene, wave in WAVES.items():
            if scene in observed:
                scenes_used.append(scene)
                jobs.append((i, wave, fold["profile"], 1000))
    jobs.extend(
        (i, 1, fold["profile"], ms)
        for i, fold in enumerate(split["folds"][:3])
        for ms in (450, 1000)
    )
    trials = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, run in enumerate(pool.map(synthetic, jobs)):
            rows = run.pop("rows")
            if rows:
                if sum(r["loss"] for r in rows) != run["damage"]:
                    raise ValueError("Inconsistent damage in simulated scene")
                collect(simulated, scenes_used[i], rows)
            trials.append(run)
    report = dict(
        split_id=split["split_id"],
        held_out=summary(real),
        simulation=summary(simulated),
        trials=trials,
    )
    for part in ("held_out", "simulation"):
        report[part + "_difficulty"] = sorted(
            report[part], key=lambda s: report[part][s]["all"]["hp_per_min"] or 0, reverse=True
        )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    print(json.dumps(audit(args.base, args.root, args.workers), indent=2, allow_nan=False))
