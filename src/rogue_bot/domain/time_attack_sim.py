"""Seeded dodge exercises in the pilot's 318 x 693 coordinate system."""

from collections import deque
from dataclasses import dataclass, replace
from math import atan2, cos, hypot, pi, sin
from random import Random

from rogue_bot.domain.time_attack import EARLY_BOSSES, HERO_RADIUS, Arena, Point, Track

BOSSES = (*EARLY_BOSSES, "Frost Dragon")
TICK = 0.05
FRAME_AGE = 0.025
SEND_TIME = 0.04


@dataclass(frozen=True)
class VolleyFrame:
    capture: float
    arena: Arena
    shots: tuple[Track, ...]
    enemies: tuple[Track, ...]

    def crossing(self, other: "VolleyFrame", hero: Point, destination: Point) -> bool:
        # Match only IDs from the same uninterrupted clip. Future positions
        # are used for collision scoring, never as input to the policy.
        following = {s.id: s for s in other.shots}
        large = set(self.arena.large_shots)
        for shot in self.shots:
            end = following.get(shot.id)
            if end is None:
                continue
            x, y = shot.predict(self.capture)
            px, py = end.predict(other.capture)
            if hypot(px - x, py - y) > 430 * (other.capture - self.capture) + 5:
                continue
            radius = 7 if shot.position in large else 5
            if Projectile(x, y, (px - x) / TICK, (py - y) / TICK, radius).advance(
                hero, destination
            ):
                return True
        return False


def crosses(
    start: tuple[float, float], end: tuple[float, float], a: Point, b: Point, radius: float
) -> bool:
    """Relative swept discs, including both endpoints."""
    x, y = start[0] - a[0], start[1] - a[1]
    dx, dy = end[0] - b[0] - x, end[1] - b[1] - y
    t = min(1.0, max(0.0, -(x * dx + y * dy) / (dx * dx + dy * dy or 1)))
    return (x + dx * t) ** 2 + (y + dy * t) ** 2 <= radius**2


@dataclass
class Projectile:
    x: float
    y: float
    vx: float
    vy: float
    radius: int
    ident: int = 0

    def advance(self, hero: Point, destination: Point) -> bool:
        """Sweep the shot relative to the moving hero, including both endpoints."""
        start = self.x, self.y
        self.x += self.vx * TICK
        self.y += self.vy * TICK
        return crosses(start, (self.x, self.y), hero, destination, HERO_RADIUS + self.radius)


class Battle:
    """One bounded boss encounter. A touch selects an absolute destination."""

    def __init__(
        self,
        boss: str,
        seed: int,
        *,
        delay: int = 2,
        hp: int = 3,
        ticks: int = 160,
        replay: tuple[VolleyFrame, ...] = (),
    ):
        if boss not in BOSSES or delay < 0 or hp < 1 or ticks < 1:
            raise ValueError("Invalid boss, latency, health or duration")
        self.boss = boss
        self.replay = replay
        if replay and (
            len(replay) < 2
            or any(f.arena.boss != boss for f in replay)
            or any(not 0 < b.capture - a.capture <= 0.24 for a, b in zip(replay, replay[1:]))
        ):
            raise ValueError("Expected one continuous boss clip")
        self.rng = Random(seed)
        self.phase = self.rng.uniform(-pi, pi)
        self.hero: Point = (159, 545)
        if replay:
            x, y = replay[0].arena.hero
            self.hero = min(270, max(50, x)), min(608, max(414, y))
        self.queue = deque([self.hero] * delay)
        self.hp = self.initial_hp = hp
        self.limit = min(ticks, len(replay) - 1) if replay else ticks
        self.tick = 0
        self.invulnerable_until = 0.0
        self.elapsed = 0.0
        self.shots: list[Projectile] = []
        if replay:
            return
        self.aim = 0.0
        self.source: Point = self.center
        # Start with a visible approaching volley rather than empty sky.
        self._fire(0)
        for shot in self.shots:
            shot.x += shot.vx * 0.85
            shot.y += shot.vy * 0.85

    @property
    def center(self) -> Point:
        return 159 + round(68 * sin(self.phase + self.tick * 0.042)), 250

    @property
    def now(self) -> float:
        return self.replay[self.tick].capture if self.replay else self.tick * TICK

    @property
    def enemies(self) -> tuple[Track, ...]:
        return self.replay[self.tick].enemies if self.replay else ()

    @property
    def done(self) -> bool:
        return self.tick >= self.limit or self.hp <= 0

    def _fire(self, tick: int):
        x, y = self.center
        aim = atan2(self.hero[0] - x, self.hero[1] - y)
        if self.boss == "Thunder Owl King":
            if tick % 20 == 12 or not tick:
                self.aim, self.source = aim, (x, y)
            if tick % 20 not in (0, 3):
                return
            x, y = self.source
            angles = [self.aim + i * 0.135 for i in range(-5, 6)]
            speed = self.rng.uniform(148, 181)
        elif self.boss == "Bat Queen":
            if tick % 13:
                return
            angles = [aim + i * 0.19 for i in range(-3, 4)]
            speed = self.rng.uniform(112, 166)
        elif self.boss == "Lantern Demon":
            if tick % 10:
                return
            angles = [self.phase + tick * 0.017 + i * pi / 14 for i in range(28)]
            speed = self.rng.uniform(120, 157)
        else:
            # The Dragon stacks three aimed arcs at different speeds over
            # slower expanding rings. Keep the angles shared across the rows.
            if tick % 24 == 0:
                tilt = aim + self.rng.uniform(-0.09, 0.09)
                spacing = self.rng.uniform(0.096, 0.123)
                for base in (108, 137, 167):
                    speed = base * self.rng.uniform(0.95, 1.05)
                    for i in range(-5, 6):
                        angle = tilt + i * spacing
                        self.shots.append(
                            Projectile(x, y, speed * sin(angle), speed * cos(angle), 5)
                        )
            if tick % 12:
                return
            angles = [self.phase + tick * 0.016 + i * pi / 14 for i in range(28)]
            speed = self.rng.uniform(74, 106)
        for angle in angles:
            self.shots.append(
                Projectile(
                    x,
                    y,
                    speed * sin(angle),
                    speed * cos(angle),
                    7 if self.rng.random() < 0.15 else 5,
                )
            )

    def observe(self) -> tuple[Arena, tuple[Track, ...]]:
        if self.replay:
            frame = self.replay[self.tick]
            return replace(
                frame.arena, hero=self.hero, hp_width=round(33 * self.hp / self.initial_hp)
            ), frame.shots
        now = self.tick * TICK
        tracks = tuple(
            Track(i, (round(s.x), round(s.y)), s.vx, s.vy, now, 2)
            for i, s in enumerate(self.shots)
        )
        warnings = ()
        if self.boss == "Thunder Owl King" and self.tick % 20 >= 12:
            x, y = self.source
            warnings = tuple(
                (round(x + d * sin(a)), round(y + d * cos(a)))
                for i in range(-5, 6)
                for a in [self.aim + i * 0.135]
                for d in range(165, 420, 15)
                if abs(y + d * cos(a) - self.hero[1]) < 60
            )
        arena = Arena(
            self.hero,
            shots=tuple(t.position for t in tracks),
            large_shots=tuple(t.position for t, s in zip(tracks, self.shots) if s.radius == 7),
            warnings=warnings,
            boss=self.boss,
            boss_center=self.center,
            hp_width=round(33 * self.hp / self.initial_hp),
        )
        return arena, tracks

    def step(self, delta: Point) -> float:
        if self.done:
            raise RuntimeError("Episode already ended")
        x, y = self.hero
        self.queue.append((min(270, max(50, x + delta[0])), min(608, max(414, y + delta[1]))))
        destination = self.queue.popleft()
        if self.replay:
            frame, following = self.replay[self.tick : self.tick + 2]
            hit = frame.crossing(following, self.hero, destination)
            dt = following.capture - frame.capture
        else:
            dt = TICK
            hit = False
            for shot in self.shots:
                hit |= shot.advance(self.hero, destination)
            self.shots = [s for s in self.shots if -10 < s.x < 328 and 0 < s.y < 660]
        self.hero = destination
        damage = hit and self.elapsed + 1e-8 >= self.invulnerable_until
        if damage:
            self.hp -= 1
            self.invulnerable_until = self.elapsed + 0.4
        self.elapsed += dt
        self.tick += 1
        if not self.done and not self.replay:
            self._fire(self.tick)
        # A temporary escape to the edge is cheap compared with a hit.
        x, y = destination
        space = min(x - 50, 270 - x, y - 414, 608 - y)
        return dt * (1 - 0.8 * max(0, 1 - space / 42)) - 2.0 * damage - 3.0 * (self.hp == 0)
