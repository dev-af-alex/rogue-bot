"""Plan and audit the limited Wukong game trial. Never connect to a device."""

import argparse
import hashlib
import json
from io import BytesIO
from pathlib import Path
from random import Random

from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.bootstrap.config import data_dir
from tools.audit_wukong import dry_run, replay
from tools.catalog_wukong import attempt
from tools.compare_wukong import interval
from tools.score_wukong import TARGET, Outcome, summarize


def sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protocol(confirmation: Path, seed: int):
    settings = json.loads(confirmation.read_bytes())
    rng = Random(seed)
    return dict(
        confirmation_sha256=sha(confirmation),
        actor_sha256=settings["actor_sha256"],
        split_sha256=settings["split_sha256"],
        pilots=settings["pilots"],
        neural_boss=settings["neural_boss"],
        seed=seed,
        check="current",
        blocks=[rng.sample(["current", "waves"], 2) for _ in range(5)],
        budget="One independent control check outside scoring, then up to five free pairs. No retries. Inspect safety after each attempt and discrepancies after each block. Analyze efficacy after five pairs only.",
        conditions="Match event, version, talents, profile, skills and policy. Preserve all offers and outcomes. Report unknowns.",
        primary=settings["primary"],
        fallback=settings["fallback"],
        ci=settings["ci"],
        promotion=settings["promotion"],
        latency=settings["latency"],
        safety="Stop to investigate loss of contact or focus, stale presses (>140 ms), failed cancellation, excessive latency, invalid logs or non-reproducible decisions.",
        risk="On every independent check decision, compare both pilots given the recorded past commands and the same visible tracks. Count scenarios with any swept intersection from projected origin over 135 ms of motion plus 150 ms stationary, after 50/100/150 ms queues from planning. Bodies always count. Ignore projectile intersections only during common confirmed 700 ms blink. Report by scene, guard and delay. Stress at 450 ms and without protection. No increase in total primary count.",
    )


def check_metadata(metadata, plan, name):
    weights = {"default": {"sha256": plan["actor_sha256"], "version": 5}}
    if metadata["weights"] != weights or metadata["controller"] != "neural_boss":
        raise ValueError("Unexpected policy")
    expected = dict(
        capture="grpc", deadline_seconds=900, compensate=True, **plan["pilots"][name]
    )
    if metadata["config"] != expected:
        raise ValueError("Unexpected controls")


def audit(plan, split, weights, directory, name=None, *, continuation=None):
    manifest = json.loads(split.read_bytes())
    canonical = json.dumps(manifest, sort_keys=True).encode()
    if hashlib.sha256(canonical).hexdigest() != plan["split_sha256"]:
        raise ValueError("Changed development split")
    data = weights.read_bytes()
    if hashlib.sha256(data).hexdigest() != plan["actor_sha256"]:
        raise ValueError("Changed weights")
    row = attempt(directory)
    development = manifest["samples_sha256"]
    if name is None:
        if row["issues"] or development.get(row["id"]) != row["samples_sha256"]:
            raise ValueError("Need a verified development recording")
        return dry_run(directory, DodgePolicy.load(BytesIO(data)), plan["pilots"])
    if (
        row["previous"]
        or row["id"] in development
        or row["samples_sha256"] in development.values()
    ):
        raise ValueError("Need a new independent recording")
    report = dict(pilot=name, catalog=row)
    if row["issues"] or not row["has_metadata"]:
        return report
    check_metadata(row["metadata"], plan, name)
    policy = DodgePolicy.load(BytesIO(data))
    try:
        report.update(replay(directory, policy, plan["pilots"], name))
    except (KeyError, TypeError, ValueError, IndexError) as error:
        report["issues"] = {"unreadable": str(error)}
        return report
    if row["stop_reason"] != "result" or not row["has_summary"] or not row["result"]:
        report["issues"]["incomplete"] += 1
    if not report["started"]:
        report["issues"]["no_start"] += 1
    if continuation:
        tail = attempt(continuation)
        if (
            tail["previous"] != row["id"]
            or tail["id"] in development
            or tail["samples_sha256"] in development.values()
            or row["result"] is not None
            or not report["started"]
        ):
            raise ValueError("Invalid continuation")
        check_metadata(tail["metadata"], plan, name)
        if tail["issues"] or not tail["has_summary"]:
            raise ValueError(f"Invalid continuation log: {tail['issues']}")
        report["continuation"] = dict(
            catalog=tail, **replay(continuation, policy, plan["pilots"], name)
        )
    return report


def series(plan, rows):
    order = [plan["check"], *(pilot for block in plan["blocks"] for pilot in block)]
    if not rows or len(rows) > len(order):
        raise ValueError("Invalid trial length")
    attempted = set()
    hashes = set()
    issues = {}
    conditions = (
        "game_version",
        "event_version",
        "emulator_profile",
        "talents",
        "source_sha256",
    )
    scores = {"current": [], "waves": []}
    pairs = []
    check = None
    for i, row in enumerate(rows):
        catalog = row["catalog"]
        identity, digest = catalog["id"], catalog["samples_sha256"]
        if identity in attempted or digest in hashes:
            raise ValueError("Duplicate attempt")
        attempted.add(identity)
        hashes.add(digest)
        if row["pilot"] != order[i]:
            raise ValueError("Unexpected pilot order")
        metadata = catalog["metadata"]
        check_metadata(metadata, plan, order[i])
        if any(metadata[key] != rows[0]["catalog"]["metadata"][key] for key in conditions):
            raise ValueError("Changed trial conditions")
        if catalog["issues"] or "started" not in row:
            raise ValueError(f"Unverified log {identity}")
        if row["issues"]:
            issues[identity] = dict(row["issues"])
        result = catalog["result"]
        if tail := row.get("continuation"):
            extra = tail["catalog"]
            if (
                extra["previous"] != identity
                or result is not None
                or not row["started"]
                or extra["id"] in attempted
                or extra["samples_sha256"] in hashes
                or extra["issues"]
            ):
                raise ValueError("Invalid continuation")
            check_metadata(extra["metadata"], plan, order[i])
            attempted.add(extra["id"])
            hashes.add(extra["samples_sha256"])
            result = extra["result"]
            if tail["issues"]:
                issues[extra["id"]] = tail["issues"]
            if any(extra["metadata"][key] != metadata[key] for key in conditions):
                issues.setdefault(identity, {})["changed_continuation"] = True
        outcome = Outcome.game(result, started=row["started"])
        if not i:
            check = summarize([outcome])
            risk = row["risk"].get("protection_ms/700")
            if not risk or risk["waves"] > risk["current"]:
                issues.setdefault(identity, {})["independent_risk"] = True
            continue
        scores[order[i]].append(outcome)
        if i % 2 == 0:
            pairs.append({name: group[-1].seconds for name, group in scores.items()})
    complete = len(order) == len(rows)
    report = dict(
        check=check,
        issues=issues,
        blocks=pairs,
        complete=complete,
        scores={name: summarize(group) for name, group in scores.items()},
    )
    if complete and all(o.started for outcomes in scores.values() for o in outcomes):
        report["paired_success"] = interval(
            [
                int((p["waves"] or 0) >= TARGET) - int((p["current"] or 0) >= TARGET)
                for p in pairs
            ]
        )
        if all((t or 0) < TARGET for p in pairs for t in p.values()):
            paired = [p["waves"] - p["current"] for p in pairs if None not in p.values()]
            if paired:
                report["paired_capped_seconds"] = interval(paired)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("confirmation", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("plan")
    freeze.add_argument("--seed", type=int, default=104800)
    for command in ("dry-run", "audit"):
        analyze = commands.add_parser(command)
        analyze.add_argument("plan", type=Path)
        analyze.add_argument("split", type=Path)
        analyze.add_argument("weights", type=Path)
        if command == "audit":
            analyze.add_argument("pilot", choices=["current", "waves"])
            analyze.add_argument("--continuation")
        analyze.add_argument("attempt")
        analyze.add_argument("--root", type=Path, default=data_dir() / "time-attack")
    summary = commands.add_parser("report")
    summary.add_argument("plan", type=Path)
    summary.add_argument("audits", type=Path, nargs="+")
    args = parser.parse_args()
    if args.command == "plan":
        result = protocol(args.confirmation, args.seed)
    else:
        plan = json.loads(args.plan.read_bytes())
        if plan != protocol(args.confirmation, plan["seed"]):
            raise ValueError("Changed protocol")
        if args.command in ("dry-run", "audit"):
            result = audit(
                plan,
                args.split,
                args.weights,
                args.root / args.attempt,
                getattr(args, "pilot", None),
                continuation=args.root / args.continuation
                if getattr(args, "continuation", None)
                else None,
            )
            result["protocol_sha256"] = sha(args.plan)
        else:
            rows = [json.loads(p.read_bytes()) for p in args.audits]
            if any(row["protocol_sha256"] != sha(args.plan) for row in rows):
                raise ValueError("Mismatched protocol")
            result = series(plan, rows)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
