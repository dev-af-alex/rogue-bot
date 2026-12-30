"""Index local attempts without exporting frames or assuming a controller for legacy logs."""

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

from rogue_bot.adapters.dodge import WIDTHS
from rogue_bot.adapters.storage.time_attack import SCHEMA
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.time_attack import MOVES, Decision

FIELDS = (
    "game_version",
    "event_version",
    "talents",
    "emulator_profile",
    "revision",
    "source_sha256",
    "weights",
    "controller",
    "config",
    "schema",
)


def _read(path: Path, issues):
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_bytes())
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    issues["invalid_" + path.stem] += 1
    return {}


def _point(p):
    return len(p) == 2 and 0 <= p[0] < 318 and 0 <= p[1] < 693


def _check_action(row, contact, issues):
    if row["command_id"] is None:
        if row["sent"] or row["skip_reason"] != "warmup" or contact:
            issues["invalid_warmup"] += 1
        return
    if row["command_id"] != row["frame_id"]:
        issues["command_id"] += 1
    times = [row[k] for k in ("capture", "recognized", "planning", "decided")]
    # A DOWN may be followed by an aborted MOVE and UP, or a failed RPC.
    # Only the last confirmed press in this command can count as a sent move.
    pressed = contact and contact["pressure"] == 512 and not contact.get("error")
    if row["sent"]:
        times.append(row["sent_at"])
        if not pressed or (contact["command_id"], contact["point"], contact["sent_at"]) != (
            row["command_id"],
            row["contact"],
            row["sent_at"],
        ):
            issues["contact_mismatch"] += 1
        if row.get("motion_at") is not None:
            if pressed:
                times.append(contact["finished"])
            times.append(row["motion_at"])
    elif row["sent_at"] is not None or (
        pressed
        and not (
            # Focus or stream validation may fail before MOVE. The pilot
            # still owns DOWN here, with UP following in play's finally.
            row["skip_reason"]
            in ("InputNotStarted", "TransportInterrupted", "KeyboardInterrupt")
            and row["contact"] == contact["point"]
        )
    ):
        issues["contact_mismatch"] += 1
    times.append(row["elapsed"])
    if not all(math.isfinite(t) for t in times) or times != sorted(times):
        issues["command_timing"] += 1
    if row["sent"] == bool(row["skip_reason"]):
        issues["skip_reason"] += 1
    origin = row["plan_origin"]
    mask = Decision(tuple(origin), row["tactic"], (), source=row["source"]).mask
    if row["mask"] != list(mask) or not all(type(bit) is bool for bit in row["mask"]):
        issues["mask"] += 1
    chosen, proposed = row["chosen"], row["proposed"]
    nominal = row.get("nominal", chosen)
    for move in (chosen, proposed, nominal):
        if move is not None and (
            tuple(move) not in MOVES or not mask[MOVES.index(tuple(move))]
        ):
            issues["invalid_move"] += 1
    if chosen is None:
        if row["sent"] or row["path"] or row["delta"] is not None:
            issues["missing_action"] += 1
        return
    expected = [origin[i] + chosen[i] - row["hero"][i] for i in (0, 1)]
    if not row["path"] or row["path"][0] != expected or row["delta"] != expected:
        issues["delta"] += 1
    if row["guard"] == "swipe":
        if nominal is None or nominal == chosen or row["source"] != "network":
            issues["guard"] += 1
    elif row["guard"] == "exit_veto":
        if nominal != chosen or row["source"] == "shelter":
            issues["guard"] += 1
    elif row["guard"] in ("exits", "blink"):
        if nominal == chosen or row["source"] == "shelter":
            issues["guard"] += 1
    elif nominal != chosen or (
        row["source"] == "network" and (row["guard"] == "collision") != (proposed != chosen)
    ):
        issues["guard"] += 1


def attempt(directory: Path):
    issues = Counter()
    summary = _read(directory / "summary.json", issues)
    labels = _read(directory / "metadata.json", issues)
    metadata = {k: labels.get(k) for k in FIELDS}
    schema = metadata["schema"]
    if schema not in (None, SCHEMA) or (summary and summary.get("schema") != schema):
        issues["schema"] += 1
    controller = metadata["controller"]
    if controller is not None:
        weights = metadata["weights"]
        if (
            controller not in ("planner", "tie_break", "neural_boss")
            or not isinstance(weights, dict)
            or (controller == "planner" and weights)
            or (controller != "planner" and "default" not in weights)
            or any(
                not isinstance(model, dict)
                or model.get("version") not in WIDTHS
                or not re.fullmatch("[0-9a-f]{64}", str(model.get("sha256")))
                for model in weights.values()
            )
        ):
            issues["controller_weights"] += 1
    digest = hashlib.sha256()
    events = Counter()
    bosses = Counter()
    result = reason = previous = resolution = None
    last_frame = pending_contact = None
    elapsed = -math.inf
    boss_frames = moves = gaps = 0
    images = set()
    with (directory / "samples.jsonl").open("rb") as file:
        for line in file:
            digest.update(line)
            try:
                row = json.loads(line)
                event = row["event"]
                events[event] += 1
                if not math.isfinite(row["elapsed"]) or row["elapsed"] < elapsed:
                    issues["event_time"] += 1
                elapsed = row["elapsed"]
                if name := row.get("image"):
                    if name in images:
                        issues["duplicate_image"] += 1
                    images.add(name)
                    if Path(name).name != name or not (directory / name).is_file():
                        issues["missing_image"] += 1
                if event == "continued":
                    previous = row["previous"]
                elif event == "result":
                    result, reason = row["time"], "result"
                elif event == "stop":
                    reason = row["reason"]
                elif event == "contact":
                    if not _point(row["point"]) or row["pressure"] not in (0, 512):
                        issues["contact"] += 1
                    # The final release after a menu, cancellation or error
                    # can occur outside any command. It needs no flight row.
                    if schema and (row["pressure"] or row["command_id"] is not None):
                        if row["command_id"] != events["flight"] + 1:
                            issues["contact_id"] += 1
                        pending_contact = row
                    if schema and not row["sent_at"] <= row["finished"] <= elapsed:
                        issues["contact_timing"] += 1
                if event != "flight":
                    continue
                moves += int(row["sent"])
                boss_frames += int("boss" in row)
                if boss := row.get("boss"):
                    bosses[boss] += 1
                if not _point(row["hero"]) or any(
                    not _point(t[1:3]) for k in ("shots", "enemies") for t in row[k]
                ):
                    issues["coordinates"] += 1
                at = row["capture"]
                if not math.isfinite(at) or at > elapsed:
                    issues["capture_time"] += 1
                if last_frame and last_frame.get("generation") == row.get("generation"):
                    if at <= last_frame["capture"]:
                        issues["nonincreasing_capture"] += 1
                    if schema:
                        step = row["sequence"] - last_frame["sequence"]
                        if step <= 0:
                            issues["duplicate_or_reversed_sequence"] += 1
                        gaps += max(0, step - 1)
                if schema:
                    if (
                        controller is not None
                        and row["source"] in ("network", "tie_break")
                        and controller
                        != ("neural_boss" if row["source"] == "network" else "tie_break")
                    ):
                        issues["controller_source"] += 1
                    if row["frame_id"] != events["flight"]:
                        issues["frame_id"] += 1
                    if resolution and resolution != row["resolution"]:
                        issues["resolution"] += 1
                    resolution = row["resolution"]
                    if (
                        last_frame
                        and row["episode"] == last_frame["episode"]
                        and row["generation"] != last_frame["generation"]
                    ):
                        issues["episode"] += 1
                    _check_action(row, pending_contact, issues)
                elif row.get("path") and row["path"][0] != row["delta"]:
                    issues["delta"] += 1
                last_frame = row
                pending_contact = None
            except json.JSONDecodeError:
                issues["malformed" if line.endswith(b"\n") else "truncated"] += 1
            except TypeError, ValueError, IndexError, KeyError:
                issues["malformed"] += 1
    if pending_contact:
        issues["missing_flight"] += 1
    if summary:
        for key, actual in dict(
            frames=events["flight"],
            images=len(images),
            moves=moves,
            result=result,
            stop_reason=reason,
        ).items():
            if key in summary and summary[key] != actual:
                issues["summary_" + key] += 1
    return dict(
        id=directory.name,
        previous=previous,
        samples_sha256=digest.hexdigest(),
        metadata=metadata,
        resolution=resolution,
        frames=events["flight"],
        boss_frames=boss_frames,
        bosses=bosses,
        result=summary.get("result") or result,
        stop_reason=summary.get("stop_reason") or reason,
        has_summary=bool(summary),
        has_metadata=bool(labels),
        images=len(images),
        sequence_gaps=gaps if schema else None,
        issues=issues,
    )


def catalog(root: Path):
    rows = [attempt(p.parent) for p in sorted(root.glob("attempt-*/samples.jsonl"))]
    if not rows:
        raise ValueError("No attempt logs found")
    counts = Counter(r["samples_sha256"] for r in rows)
    for row in rows:
        if counts[row["samples_sha256"]] > 1:
            row["issues"]["duplicate_log"] += 1
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    for record in catalog(parser.parse_args().root):
        print(json.dumps(record, sort_keys=True, allow_nan=False))
