"""Start or resume a series from the command line."""

import argparse
import time
from contextlib import closing
from pathlib import Path
from typing import get_args

from rogue_bot.adapters.device.phone import Phone
from rogue_bot.adapters.storage.recording import Recorder
from rogue_bot.application.controller import check_components, create_run
from rogue_bot.application.session import log_failure
from rogue_bot.bootstrap.config import Capture, Options, defaults, series_root
from rogue_bot.domain.modes import MODES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--runs", type=int, help="Adventure and Elite only")
    parser.add_argument("--capture", choices=get_args(Capture))
    parser.add_argument("--codex", action="store_true")
    parser.add_argument(
        "--release-rare",
        action="store_true",
        help="Release Rare fish and trade broken tackle for bait",
    )
    parser.add_argument("--join", action="store_true")
    parser.add_argument("--mode", choices=MODES, default="adventure")
    parser.add_argument("--frames", choices=["all", "context", "decisions"])
    parser.add_argument("--context-seconds", type=int)
    parser.add_argument("--level", type=int)
    args = parser.parse_args()
    if args.mode == "daily" and args.runs is not None:
        parser.error("Daily Routine runs once. Omit --runs.")
    if args.mode == "fishing" and args.runs is not None:
        parser.error("Fishing Journey uses all available bait. Omit --runs.")
    config = defaults(
        **{
            k: getattr(args, k)
            for k in ("runs", "level", "capture", "frames", "context_seconds")
        }
    )
    if args.mode == "daily":
        config.runs = 1
    options = Options(
        mode=args.mode,
        join=args.join,
        release_rare=args.release_rare,
        local_only=not args.codex,
        **config.model_dump(include={"level", "runs", "frames", "context_seconds"}),
    )
    folder = (
        args.run
        or series_root() / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000000}"
    )
    stage = "startup"
    try:
        check_components(options)
        resume = (folder / "run.db").is_file() and not options.join
        with (
            closing(Phone(config.capture)) as phone,
            closing(
                create_run(
                    folder,
                    options,
                    phone,
                    Recorder(options.frames, options.context_seconds),
                    resume=resume,
                )
            ) as run,
        ):
            if resume:
                for flag in ("pause", "stop"):
                    (folder / flag).unlink(missing_ok=True)
            stage = "play"
            print("Series", folder)
            run.play()
    except Exception as exc:
        log_failure(folder, stage, exc)
        raise
