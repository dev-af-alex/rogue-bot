"""Audit saved numeric HP readings and compare damage windows to local controls."""

import argparse
import hashlib
import json
import random
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

from rogue_bot.bootstrap.config import data_dir

WAVES = {
    "Bat Queen": "7–11",
    "Thunder Owl King": "13–17",
    "Lantern Demon": "19–23",
    "Frost Dragon": "25+",
}


def scenes(rows):
    # A resumed recording can start in the middle of any block.
    wave = "unknown"
    for row in rows:
        boss = row["boss"]
        if boss:
            wave = WAVES.get(boss, "unknown")
        yield boss or wave


def flight_rows(records):
    """Return original flight numbering and all input resets between observations."""
    rows = []
    resets = set()
    for record in records:
        if record["event"] == "flight":
            rows.append(record)
        elif record["event"] == "buffered_image":
            continue
        elif record["event"] != "contact" or not record.get("pressure") or record.get("error"):
            resets.add(len(rows))
    return rows, sorted(resets)


def attempt(rows, labels, seed=4800, *, resets=()):
    times = [r["capture"] for r in rows]
    if any(b <= a for a, b in pairwise(times)):
        raise ValueError("Non-monotone frame times")
    groups = list(scenes(rows))
    boundaries: set[int] = set(resets)
    for position, (left, right) in enumerate(pairwise(rows), 1):
        if times[position] - times[position - 1] > 0.24 or any(
            left.get(key) != right.get(key) for key in ("episode", "generation", "boss")
        ):
            boundaries.add(position)
    cuts = sorted(boundaries)
    images = {r["image"]: i for i, r in enumerate(rows) if r.get("image")}
    events = {images[label["image"]]: label for label in labels}
    if not events or list(events) != sorted(events) or len(events) != len(labels):
        raise ValueError("Need unique, ordered HP labels")
    if any(
        not (0 <= label["hp"] and (label["maximum"] is None or label["hp"] <= label["maximum"]))
        for label in labels
    ):
        raise ValueError("Invalid HP reading")
    seconds = Counter()
    measured = Counter()
    maximum = None
    for i, (a, b) in enumerate(pairwise(times)):
        if i in events:
            maximum = events[i]["maximum"]
        if b - a <= 0.24:
            seconds[groups[i]] += b - a
            if maximum:
                measured[groups[i]] += b - a
    signals = [i for i, r in enumerate(rows) if r.get("damage")]
    changes = []
    impacts = {}
    for before, after in pairwise(events):
        previous, current = events[before], events[after]
        unreliable = previous.get("uncertain", False) or current.get("uncertain", False)
        hp = previous["hp"] - current["hp"]
        if hp <= 0:
            changes.append(
                dict(
                    frame=after + 1,
                    gain=-hp,
                    uncertain=unreliable,
                    maximum_before=previous["maximum"],
                    maximum_after=current["maximum"],
                )
            )
            continue
        maximum = previous["maximum"]
        uncertain = unreliable or maximum != current["maximum"]
        impacts[after] = dict(
            label="uncertain" if uncertain else "loss",
            before=previous["hp"],
            after=current["hp"],
            maximum=maximum,
            fraction=hp / maximum if maximum and not uncertain else None,
            rechecked=current.get("rechecked", False),
            visible=current.get("visible", "unknown"),
            manual_hero=current.get("hero"),
            observation="hero_mismatch" if current.get("hero") else "unknown",
            first_failure=None,
            last_escape=None,
        )
    # A 20-frame maximum can fire late. Match each signal to at most one loss.
    unmatched = set(signals)
    for i, event in impacts.items():
        matches = [s for s in signals if s in unmatched and 10 <= s - i <= 25]
        if matches:
            s = min(matches, key=lambda s: abs(s - i - 19))
            event["signal"] = s + 1
            unmatched.remove(s)

    def bounds(i):
        return bisect_left(times, times[i] - 2), bisect_right(times, times[i] + 1)

    def window(i, **fields):
        a, b = bounds(i)
        r = rows[i]
        points = [a, *cuts[bisect_right(cuts, a) : bisect_left(cuts, b)], b]
        full = complete(a, b, i)
        return dict(
            frame=i + 1,
            capture=times[i],
            image=r.get("image"),
            start=a + 1,
            end=b,
            incomplete=not full,
            reset_after=[j for j in resets if a < j < b],
            continuous=full and len(points) == 2,
            segments=[[start + 1, end] for start, end in pairwise(points)],
            scene=groups[i],
            controller=r.get("source"),
            hero=r["hero"],
            density=len(r["shots"]),
            warnings=r.get("warnings"),
            images=[row["image"] for row in rows[a:b] if row.get("image")],
            **fields,
        )

    def complete(a, b, i):
        return (
            times[b - 1] - times[i] >= 0.76
            and times[i] - times[a] >= 1.76
            and all(t - s <= 0.24 for s, t in pairwise(times[a:b]))
        )

    windows = [window(i, **event) for i, event in impacts.items()]
    for i in sorted(unmatched):
        # Unchanged numeric readings bracketing the signal are required for a false alarm.
        before = [j for j in images.values() if j <= i - 19]
        after = [j for j in images.values() if j >= i]
        stable = (
            before
            and after
            and before[-1] >= min(events)
            and all(b - a <= 0.24 for a, b in pairwise(times[before[-1] : after[0] + 1]))
            and not any(before[-1] < j <= after[0] for j in events)
        )
        windows.append(window(i, label="false_signal" if stable else "unresolved_signal"))

    pool = []
    for i in images.values():
        a, b = bounds(i)
        if (
            a < min(events)
            or bisect_right(cuts, a) != bisect_left(cuts, b)
            or not complete(a, b, i)
        ):
            continue
        if not any(a <= j < b for j in [*events, *signals]):
            pool.append(i)
    rng = random.Random(seed)
    rng.shuffle(pool)
    for i, hit in impacts.items():
        if hit["label"] != "loss":
            continue
        n = len(rows[i]["shots"])
        candidates = [
            k
            for k in pool
            if groups[k] == groups[i]
            and rows[k].get("source") == rows[i].get("source")
            and abs(len(rows[k]["shots"]) - n) <= max(2, n * 0.2)
        ]
        if candidates:
            k = min(candidates, key=lambda k: abs(len(rows[k]["shots"]) - n))
            windows.append(window(k, label="matched", paired_with=i + 1))
            pool.remove(k)
    windows.extend(window(k, label="random") for k in pool[: len(impacts)])
    return dict(
        seconds=dict(seconds),
        measured=dict(measured),
        changes=changes,
        windows=windows,
        signals=len(signals),
    )


def summarize(runs):
    seconds = Counter()
    measured = Counter()
    windows = defaultdict(list)
    for run in runs.values():
        seconds.update(run["seconds"])
        measured.update(run["measured"])
        for w in run["windows"]:
            windows[w["scene"]].append(w)
    result = {}
    for scene in sorted(set(seconds) | set(windows)):
        elapsed = seconds[scene]
        covered = measured[scene]
        events = windows[scene]
        known = [w for w in events if w.get("fraction") is not None]
        total = sum(w["fraction"] for w in known)
        result[scene] = dict(
            seconds=round(elapsed, 3),
            counts=dict(Counter(w["label"] for w in events)),
            measured_seconds=round(covered, 3),
            normalized=len(known),
            fraction=round(total, 4),
            per_minute=round(total * 60 / covered, 4) if covered else None,
            per_loss=round(total / len(known), 4) if known else None,
            per_attack=None,
            visible=dict(Counter(w["visible"] for w in known)),
            contexts={
                context: dict(
                    per_minute=round(sum(values) * 60 / covered, 4) if covered else None,
                    per_loss=round(sum(values) / len(values), 4),
                )
                for context in sorted({w["visible"] for w in known})
                if (values := [w["fraction"] for w in known if w["visible"] == context])
            },
            missing_signal=sum("signal" not in w for w in events if w["label"] == "loss"),
            matched_edge_pairs=paired_edges(events),
        )
    return result


def paired_edges(events):
    sources = {(w["attempt"], w["frame"]): w for w in events if w["label"] == "loss"}
    counts = Counter()
    for w in events:
        if w["label"] == "matched" and (hit := sources.get((w["attempt"], w["paired_with"]))):
            counts["pairs"] += 1
            counts["continuous_pairs"] += int(hit["continuous"] and w["continuous"])
            counts["loss"] += int(hit["hero"][1] >= 575)
            counts["control"] += int(w["hero"][1] >= 575)
    return dict(counts)


def audit(root: Path, split, labels):
    names = sorted({name for fold in split["folds"] for name in fold["validation"]})
    if (
        set(names) != set(labels)
        or not set(names) <= set(split["development"])
        or set(names) & set(split["final"])
        or any(not name.startswith("attempt-") or Path(name).name != name for name in names)
    ):
        raise ValueError("Expected complete development folds only")
    runs = {}
    for name in names:
        data = (root / name / "samples.jsonl").read_bytes()
        if hashlib.sha256(data).hexdigest() != split["samples_sha256"][name]:
            raise ValueError(f"Changed recording {name}")
        rows, resets = flight_rows(map(json.loads, data.splitlines()))
        run = attempt(rows, labels[name], resets=resets)
        for w in run["windows"]:
            w["attempt"] = name
        runs[name] = run
    return dict(split_id=split["split_id"], summary=summarize(runs), runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    args = parser.parse_args()
    print(
        json.dumps(
            audit(
                args.root,
                json.loads(args.split.read_text()),
                json.loads(args.labels.read_text()),
            ),
            indent=2,
            allow_nan=False,
        )
    )
