"""Private, per-attempt training samples. Never record menus or an unverified device."""

import json
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic
from typing import TypedDict

import cv2

from rogue_bot.domain.time_attack import Arena, Decision, Point, Track

SCHEMA = 2


class Stats(TypedDict):
    frames: int
    images: int
    moves: int
    damage_events: int
    skills: list[str]
    result: str | None
    stop_reason: str | None


def _save(path, image):
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise OSError("Could not encode training frame")
    path.write_bytes(data.tobytes())


class TrainingLog:
    def __init__(self, root: Path, metadata=None):
        root.mkdir(parents=True, exist_ok=True)
        self.directory = Path(mkdtemp(dir=root, prefix="attempt-"))
        (self.directory / "metadata.json").write_text(
            json.dumps(dict(metadata or {}, schema=SCHEMA), indent=2) + "\n", encoding="utf-8"
        )
        self.file = (self.directory / "samples.jsonl").open("w", encoding="utf-8")
        self.start = monotonic()
        self.writer = ThreadPoolExecutor(max_workers=1)
        self.jobs: deque[Future] = deque()
        self.buffer = deque(maxlen=6)
        self.after = 0
        self.last_image = 0.0
        self.hp_history: deque[int] = deque(maxlen=20)
        self.last_hp = 0
        self.latencies = []
        self.costs = []
        self.contact_costs = []
        self.episode = 0
        self.command_id: int | None = None
        self.press_at: float | None = None
        self.pending: list[tuple[int, float, Point]] = []
        self.previous: float | None = None
        self.stats = Stats(
            frames=0,
            images=0,
            moves=0,
            damage_events=0,
            skills=[],
            result=None,
            stop_reason=None,
        )

    def boundary(self):
        self.episode += 1
        self.hp_history.clear()
        self.last_hp = 0
        self.previous = None
        self.pending.clear()
        self.buffer.clear()

    def begin_command(self):
        self.command_id = self.stats["frames"] + 1
        self.press_at = None

    def contact(self, point, pressure, started, error=None):
        finished = monotonic()
        if pressure and not error:
            self.press_at = started
        self.event(
            "contact",
            command_id=self.command_id,
            point=point,
            pressure=pressure,
            sent_at=started - self.start,
            finished=finished - self.start,
            error=error,
        )
        self.contact_costs.append((monotonic() - finished) * 1000)

    def event(self, kind, **fields):
        record = dict(event=kind, elapsed=monotonic() - self.start, **fields)
        self.file.write(json.dumps(record, separators=(",", ":")) + "\n")
        if kind != "flight":
            self.file.flush()
        if kind in ("skill", "supplies"):
            self._window()
        if kind == "skill":
            self.stats["skills"].append(fields["name"])
        elif kind == "result":
            self.stats["result"] = fields["time"]
            self.stats["stop_reason"] = "result"
        elif kind == "stop":
            self.stats["stop_reason"] = fields["reason"]

    def _image(self, index, image):
        # Bound memory even on a slow disk and propagate asynchronous write failures.
        while self.jobs and (self.jobs[0].done() or len(self.jobs) >= 12):
            self.jobs.popleft().result()
        filename = f"{index:06d}.jpg"
        self.jobs.append(self.writer.submit(_save, self.directory / filename, image))
        self.stats["images"] += 1
        return filename

    def _window(self):
        for index, image in self.buffer:
            self.event("buffered_image", frame_id=index, image=self._image(index, image))
        self.buffer.clear()
        self.after = 6

    def _responses(self, at, hero):
        # A visible change brackets onset. It cannot establish causality with
        # several inputs in flight, animation jitter or capture latency.
        responses = []
        waiting = []
        for command, sent, (x, y) in self.pending:
            if at - sent > 0.35:
                continue
            if at <= sent or hero == (x, y):
                waiting.append((command, sent, (x, y)))
                continue
            lower = max(sent, self.previous or sent)
            responses.append(
                dict(
                    command_id=command,
                    displacement=(hero[0] - x, hero[1] - y),
                    first_visible=at - self.start,
                    delay_ms=(at - sent) * 1000,
                    uncertainty_ms=(at - lower) * 1000,
                    overlapping=len(self.pending) > 1,
                )
            )
        self.pending = waiting
        self.previous = at
        return responses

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
        video=None,
        recognized=None,
        planning=None,
        decided=None,
        motion_at=None,
        decision: Decision | None = None,
        skip_reason=None,
        contact=None,
        levels=None,
    ):
        def tracks(group: tuple[Track, ...]):
            return [[t.id, *t.position, t.vx, t.vy, at - t.seen] for t in group]

        started = monotonic()
        self.latencies.append((started - at) * 1000)
        hp = arena.hp_width
        # Trigger the frame window at the first suspected drop. A stable
        # damage label takes another 20 observations to reject occlusions.
        drop = bool(self.hp_history) and 0 < hp < self.hp_history[-1] - 1
        self.hp_history.append(hp)
        stable_hp = max(self.hp_history)
        damage = 0 < stable_hp < self.last_hp - 1
        self.last_hp = stable_hp
        self.stats["frames"] += 1
        index = self.stats["frames"]
        self.stats["moves"] += int(sent)
        self.stats["damage_events"] += int(damage)
        filename = None
        image = cv2.resize(frame, (318, 693), interpolation=cv2.INTER_AREA)
        if drop or damage:
            self._window()
        if at - self.last_image >= 0.2 or self.after:
            filename = self._image(index, image)
            self.last_image = at
            self.after = max(0, self.after - 1)
        else:
            self.buffer.append((index, image))
        origin = decision.origin if decision else arena.hero
        chosen = (
            None
            if delta is None
            else (arena.hero[0] + delta[0] - origin[0], arena.hero[1] + delta[1] - origin[1])
        )
        until = decision.protected_until if decision else None
        responses = self._responses(at, arena.hero)
        if sent and self.press_at is not None and self.command_id is not None:
            self.pending.append((self.command_id, self.press_at, arena.hero))
        self.event(
            "flight",
            frame_id=index,
            command_id=self.command_id,
            episode=self.episode,
            generation=video.generation if video else None,
            sequence=video.sequence if video else None,
            resolution=frame.shape[1::-1],
            capture=at - self.start,
            recognized=recognized - self.start if recognized is not None else None,
            planning=planning - self.start if planning is not None else None,
            decided=decided - self.start if decided is not None else None,
            sent_at=self.press_at - self.start if sent and self.press_at is not None else None,
            motion_at=motion_at - self.start if motion_at is not None else None,
            responses=responses,
            contact=contact,
            skip_reason=skip_reason,
            source=decision.source if decision else None,
            mask=decision.mask if decision else None,
            proposed=decision.proposed if decision else None,
            nominal=decision.nominal if decision else None,
            chosen=chosen,
            guard=decision.guard if decision else None,
            damage_flash=arena.damage_flash,
            protected_until=until - self.start if until is not None else None,
            hero=arena.hero,
            plan_origin=origin,
            boss=arena.boss,
            boss_center=arena.boss_center,
            shelter=arena.shelter,
            effective_shelter=decision.effective_shelter if decision else arena.shelter,
            tactic=decision.tactic if decision else None,
            path=decision.path if decision else (),
            large_shots=arena.large_shots,
            hp_width=hp,
            stable_hp_width=stable_hp,
            hp=None,
            max_hp=None,
            hp_confidence=None,
            healing=None,
            wave=None,
            game_time=None,
            levels=levels,
            shots=tracks(shots),
            shot_hits=[t.hits for t in shots],
            enemies=tracks(enemies),
            enemy_hits=[t.hits for t in enemies],
            detections=dict(shots=arena.shots, enemies=arena.enemies),
            gems=arena.gems,
            warnings=arena.warnings,
            delta=delta,
            sent=sent,
            image=filename,
            damage=damage,
        )
        self.command_id = None
        self.press_at = None
        self.costs.append((monotonic() - started) * 1000)

    def close(self):
        self.file.close()
        self.writer.shutdown()
        for job in self.jobs:
            job.result()
        timings = {}
        for name, values in (
            ("reaction", self.latencies),
            ("logging", self.costs),
            ("contact_logging", self.contact_costs),
        ):
            delays = sorted(values)
            if delays:
                for p in (50, 95, 99):
                    timings[f"{name}_ms_p{p}"] = round(
                        delays[int((len(delays) - 1) * p / 100)], 3
                    )
        (self.directory / "summary.json").write_text(
            json.dumps(
                dict(
                    self.stats,
                    schema=SCHEMA,
                    **timings,
                    duration=round(monotonic() - self.start, 2),
                ),
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
