"""Play one Wukong Time Attack from the English 'Hold and drag below Wukong' screen."""

import argparse
import hashlib
import os
import re
import signal
import subprocess
from contextlib import closing, nullcontext
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from time import monotonic

from rogue_bot.adapters.device.drag import drag_session
from rogue_bot.adapters.device.lock import lock_phone
from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.dodge import DodgePolicy
from rogue_bot.adapters.storage.time_attack import TrainingLog
from rogue_bot.application.time_attack import play
from rogue_bot.bootstrap.config import data_dir
from rogue_bot.domain.time_attack import Controls, Preference
from rogue_bot.domain.time_attack_sim import BOSSES


def _metadata(args, weights, controls):
    root = Path(__file__).resolve().parents[1]
    config = dict(capture="grpc", deadline_seconds=900, compensate=True, **asdict(controls))
    if args.frost_filter:
        config["frost_filter"] = True
    digest = hashlib.sha256()
    for path in [Path(__file__).resolve(), *sorted((root / "src/rogue_bot").rglob("*.py"))]:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
    except OSError, subprocess.SubprocessError:
        revision = None
    return dict(
        game_version=args.game_version,
        event_version=args.event_version,
        talents=args.talent,
        emulator_profile=args.avd_profile,
        revision=revision,
        source_sha256=digest.hexdigest(),
        weights=weights,
        controller="neural_boss"
        if args.neural_boss
        else ("tie_break" if weights else "planner"),
        config=config,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=os.environ.get("ANDROID_SERIAL", "emulator-5554"))
    for option in ("game-version", "event-version", "avd-profile"):
        parser.add_argument("--" + option, help="Optional label for local recording metadata")
    parser.add_argument("--talent", action="append", help="Known talent, repeat for each")
    exits = parser.add_mutually_exclusive_group()
    exits.add_argument("--exits", action="store_true", help="Check routes out of a trap")
    exits.add_argument(
        "--wave-exits", action="store_true", help="Check exits only on ordinary waves"
    )
    parser.add_argument(
        "--blink", action="store_true", help="Allow a protected move after a confirmed hit"
    )
    parser.add_argument(
        "--swipe-guard",
        action="store_true",
        help="Check network dodges and exits across delays",
    )
    parser.add_argument(
        "--frost-filter", action="store_true", help="Exclude Frost Crescent arcs from enemies"
    )
    parser.add_argument(
        "--tempo", choices=("current", "fast", "adaptive", "first-two"), default="current"
    )
    parser.add_argument(
        "--skills", choices=("current", "attack", "survival"), default="current"
    )
    parser.add_argument(
        "--dodge-model", type=Path, help="Local PPO weights to rank equally safe dodges"
    )
    parser.add_argument(
        "--neural-boss",
        action="store_true",
        help="Use the local policy for boss dodges with collision, pacing and shelter rules",
    )
    parser.add_argument(
        "--no-record", action="store_true", help="Disable local training samples"
    )
    parser.add_argument(
        "--boss-model",
        nargs=2,
        action="append",
        default=[],
        metavar=("NAME", "PATH"),
        help="Override the default weights for one named boss. Repeat for more bosses.",
    )
    args = parser.parse_args()
    controls = Controls(
        exits=args.exits,
        blink=args.blink,
        tempo=args.tempo,
        skills=args.skills,
        wave_exits=args.wave_exits,
        swipe_guard=args.swipe_guard,
    )
    if not re.fullmatch(r"emulator-\d+", args.serial):
        parser.error("Choose an Android emulator with gRPC capture.")
    if args.neural_boss and not args.dodge_model:
        parser.error("--neural-boss requires --dodge-model")
    weights = {}

    def load(name, path):
        data = Path(path).read_bytes()
        model = DodgePolicy.load(BytesIO(data))
        weights[name] = dict(sha256=hashlib.sha256(data).hexdigest(), version=model.version)
        return model

    policy = load("default", args.dodge_model) if args.dodge_model else None
    boss_policies: dict[str, Preference] = {}
    for name, path in args.boss_model:
        if not policy or name not in BOSSES or name in boss_policies:
            parser.error("--boss-model requires --dodge-model and a unique known boss name")
        boss_policies[name] = load(name, path)
    os.environ["ANDROID_SERIAL"] = args.serial
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    with closing(lock_phone(data_dir() / "phone.lock")), closing(Phone("grpc")) as phone:
        if phone.serial != args.serial:
            parser.error("Unexpected ADB device")
        deadline = monotonic() + 15 * 60
        logs = (
            nullcontext()
            if args.no_record
            else closing(
                TrainingLog(data_dir() / "time-attack", _metadata(args, weights, controls))
            )
        )
        with logs as training:
            if training:
                print(f"Training data: {training.directory}", flush=True)
            try:
                with drag_session(phone, training) as drag:
                    moves = play(
                        phone,
                        lambda: stopping or monotonic() >= deadline,
                        drag=drag,
                        training=training,
                        policy=policy,
                        neural_boss=args.neural_boss,
                        boss_policies=boss_policies,
                        controls=controls,
                        frost_filter=args.frost_filter,
                    )
            except (Exception, KeyboardInterrupt) as exc:
                if training:
                    training.event("stop", reason=type(exc).__name__)
                raise
            if training and training.stats["stop_reason"] is None:
                training.event("stop", reason="SIGTERM" if stopping else "deadline")
        if stopping:
            print("Received SIGTERM. Released the contact.")
        elif monotonic() >= deadline:
            print("Reached the 15 minute limit.")
        print(f"Stopped after {moves} moves. Check the game screen.")


if __name__ == "__main__":
    main()
