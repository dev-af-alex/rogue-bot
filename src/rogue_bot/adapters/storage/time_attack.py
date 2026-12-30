"""Private, per-attempt training samples. Never record menus or an unverified device."""

import json
from collections import deque
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic
from typing import TypedDict

import cv2

from rogue_bot.domain.time_attack import Arena, Tactic, Track


class Stats(TypedDict):
    frames: int
    images: int
    moves: int
    damage_events: int
    skills: list[str]
    result: str | None
    stop_reason: str | None


class TrainingLog:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.directory = Path(mkdtemp(dir=root, prefix="attempt-"))
        self.file = (self.directory / "samples.jsonl").open("w", encoding="utf-8")
        self.start = monotonic()
        self.last_image = 0.0
        self.hp_history: deque[int] = deque(maxlen=20)
        self.last_hp = 0
        self.latencies = []
        self.stats = Stats(
            frames=0,
            images=0,
            moves=0,
            damage_events=0,
            skills=[],
            result=None,
            stop_reason=None,
        )

    def event(self, kind, **fields):
        record = dict(event=kind, elapsed=round(monotonic() - self.start, 4), **fields)
        self.file.write(json.dumps(record, separators=(",", ":")) + "\n")
        if kind != "flight":
            self.file.flush()
        if kind == "skill":
            self.stats["skills"].append(fields["name"])
        elif kind == "result":
            self.stats["result"] = fields["time"]
            self.stats["stop_reason"] = "result"
        elif kind == "stop":
            self.stats["stop_reason"] = fields["reason"]

    def sample(
        self,
        frame,
        at: float,
        arena: Arena,
        shots,
        enemies,
        delta,
        sent,
        *,
        path=(),
        tactic: Tactic = "wave",
        plan_origin=None,
    ):
        def tracks(group: tuple[Track, ...]):
            return [[t.id, *t.position, t.vx, t.vy, round(at - t.seen, 4)] for t in group]

        self.latencies.append((monotonic() - at) * 1000)
        hp = arena.hp_width
        # Effects can cover part of the bar for a frame or two.
        self.hp_history.append(hp)
        stable_hp = max(self.hp_history)
        damage = 0 < stable_hp < self.last_hp - 1
        self.last_hp = stable_hp
        self.stats["frames"] += 1
        self.stats["moves"] += int(sent)
        self.stats["damage_events"] += int(damage)
        filename = None
        if at - self.last_image >= 0.2 or damage:
            filename = f"{self.stats['frames']:06d}.jpg"
            image = cv2.resize(frame, (318, 693), interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                raise OSError("Could not encode training frame")
            (self.directory / filename).write_bytes(data.tobytes())
            self.stats["images"] += 1
            self.last_image = at
        self.event(
            "flight",
            capture=round(at - self.start, 4),
            hero=arena.hero,
            plan_origin=plan_origin or arena.hero,
            boss=arena.boss,
            boss_center=arena.boss_center,
            shelter=arena.shelter,
            tactic=tactic,
            path=path,
            large_shots=arena.large_shots,
            hp_width=hp,
            shots=tracks(shots),
            enemies=tracks(enemies),
            gems=arena.gems,
            warnings=arena.warnings,
            delta=delta,
            sent=sent,
            image=filename,
            damage=damage,
        )

    def close(self):
        self.file.close()
        delays = sorted(self.latencies)
        timings = (
            {
                f"reaction_ms_p{p}": round(delays[int((len(delays) - 1) * p / 100)], 2)
                for p in (50, 95)
            }
            if delays
            else {}
        )
        (self.directory / "summary.json").write_text(
            json.dumps(
                dict(self.stats, **timings, duration=round(monotonic() - self.start, 2)),
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
