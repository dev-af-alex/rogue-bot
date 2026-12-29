"""Summarize Rogue Legend's own Unity URL diagnostics. No packets or game input."""

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime

PACKAGE = "com.pockethaven.roguelegend"
HOST = "us-central1-pocketroll.cloudfunctions.net"
# Only versioned, two-part game operations, never arbitrary log text, query strings,
# request parameters or response bodies. Run this projection on Android before ADB.
ROUTE = r"v[0-9]{4}_[a-z_]{1,36}/[a-zA-Z]{2,48}"
LINE = re.compile(rf"([0-9]+[.][0-9]+) ({ROUTE}) ([1-5][0-9]{{2}})?")
PRIVATE = re.compile(
    "auth|login|account|credential|token|payment|receipt|purchase|session|secret|password", re.I
)


def remote_command(uid, pid, since=None):
    if not all(re.fullmatch("[0-9]+", v) for v in (uid, pid)):
        raise ValueError("Invalid process identity")
    if since is not None and not re.fullmatch(r"[0-9]+[.][0-9]{3}", since):
        raise ValueError("Invalid device timestamp")
    start = f" -t {since}" if since else ""
    target = HOST.replace(".", "[.]")
    pattern = (
        rf"^ *([0-9]+[.][0-9]+) +{pid} +[0-9]+ +[VDIWEF] +Unity *: *"
        rf"[a-zA-Z ]{{1,80}}[:(] *https://{target}/({ROUTE})"
        r"([)] response [(]code ([1-5][0-9]{2})[)]:.*)?$"
    )
    projection = shlex.quote(rf"s#{pattern}#\1 \2 \4#p")
    return (
        f"set -o pipefail; logcat --uid={uid} --pid={pid} -b main -d{start} "
        f"-v epoch -e '{target}/' -s Unity:I | cut -b 1-384 | sed -nE {projection}"
    )


def summarize(lines):
    counts = {}
    first = last = None
    for line in lines:
        match = LINE.fullmatch(line)
        if not match:
            raise ValueError("Unexpected diagnostic format")
        timestamp, path, status = match.groups()
        if PRIVATE.search(path) and not re.fullmatch("v[0-9]{4}_login/getServerTime", path):
            continue
        stamp = datetime.fromtimestamp(float(timestamp), UTC).isoformat(timespec="milliseconds")
        first = min(first or stamp, stamp)
        last = max(last or stamp, stamp)
        group = counts.setdefault(path, dict(requests=0, responses=Counter()))
        if status:
            group["responses"][status] += 1
        else:
            group["requests"] += 1
    return dict(first_utc=first, last_utc=last, origin="https://" + HOST, paths=counts)


def observe(read, seconds=0):
    def identity():
        uid = read(f"pm list packages -U {PACKAGE}").strip()
        match = re.fullmatch(rf"package:{re.escape(PACKAGE)} uid:([0-9]+)", uid)
        pid = read(f"pidof {PACKAGE}").strip()
        if not match or not re.fullmatch("[0-9]+", pid):
            raise ValueError("Expected one running Rogue Legend process")
        return match[1], pid

    uid, pid = identity()
    since = None
    if seconds:
        since = read("date +%s.%3N").strip()
        print(f"Observing the current game process for {seconds} s…", file=sys.stderr)
        time.sleep(seconds)
    lines = read(remote_command(uid, pid, since)).splitlines()
    if identity() != (uid, pid):
        raise ValueError("Game process changed during observation")
    return summarize(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True)
    parser.add_argument(
        "--watch",
        type=int,
        default=0,
        metavar="SECONDS",
        help="Only report a new interval. By default read retained entries.",
    )
    args = parser.parse_args()
    if not 0 <= args.watch <= 3600:
        parser.error("--watch must be between 0 and 3600 seconds")

    def read(command):
        return subprocess.check_output(
            ["adb", "-s", args.serial, "shell", command],
            timeout=45,
            text=True,
            stderr=subprocess.DEVNULL,
        )

    try:
        report = observe(read, args.watch)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    except subprocess.SubprocessError:
        parser.error("Unable to read game diagnostics. Check ADB and the running game.")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
