"""Score gameplay outcomes or the long simulations in a boss_wukong report."""

import argparse
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from statistics import mean, median, quantiles

TARGET = 480
MILESTONES = (180, 240, 300, 366.2, 420, TARGET)


@dataclass(frozen=True)
class Outcome:
    seconds: float | None
    started: bool = True
    truncated: bool = False

    def __post_init__(self):
        if self.seconds is None:
            if self.truncated:
                raise ValueError("A simulation cutoff needs its observed duration")
        elif not self.started or not isfinite(self.seconds) or self.seconds < 0:
            raise ValueError("Invalid elapsed game time")

    @classmethod
    def game(cls, result: str | None, *, started: bool):
        """Use only the result screen. A missing result does not imply a failed launch."""
        if result is None:
            return cls(None, started)
        match = re.fullmatch(r"(\d+):([0-5]\d)[.,](\d)", result)
        if not match:
            raise ValueError(f"Invalid result time: {result!r}")
        minutes, seconds, tenths = map(int, match.groups())
        return cls(((minutes * 60 + seconds) * 10 + tenths) / 10, started)


def summarize(outcomes: Iterable[Outcome]):
    rows = list(outcomes)
    started = [r for r in rows if r.started]
    observed = [r.seconds for r in started if r.seconds is not None]
    cutoffs = [r.seconds for r in started if r.truncated and r.seconds is not None]
    milestones = {}
    for threshold in MILESTONES:
        # A lost pilot fails. An early simulation cutoff leaves this endpoint unknown.
        eligible = len(started) - sum(t < threshold for t in cutoffs)
        reached = sum(t >= threshold for t in observed)
        milestones[str(threshold)] = dict(
            reached=reached, eligible=eligible, rate=reached / eligible if eligible else None
        )
    capped = [
        min(r.seconds, TARGET)
        for r in started
        if r.seconds is not None and (not r.truncated or r.seconds >= TARGET)
    ]
    return dict(
        starts=len(started),
        launch_errors=len(rows) - len(started),
        missing=len(started) - len(observed),
        cutoffs=len(cutoffs),
        early_cutoffs=sum(t < TARGET for t in cutoffs),
        milestones=milestones,
        observed_mean=mean(observed) if observed else None,
        observed_median=median(observed) if observed else None,
        observed_q1=quantiles(observed, n=4, method="inclusive")[0] if observed else None,
        observed_max=max(observed, default=None),
        capped_count=len(capped),
        capped_mean=mean(capped) if capped else None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    results = {}
    for label, group in report.items():
        scores = summarize(
            Outcome(run["seconds"], truncated=not run["died"]) for run in group["runs"]
        )
        results[label] = dict(actor=group["actor"], **scores)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
