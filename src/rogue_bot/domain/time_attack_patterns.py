"""Parameterized movement and attack schedules for numerical survival exercises."""

from dataclasses import dataclass
from math import atan2, cos, hypot, pi, sin
from random import Random

from rogue_bot.domain.time_attack import Point
from rogue_bot.domain.time_attack_sim import BOSSES, TICK, Projectile


@dataclass(frozen=True)
class EnemySpec:
    hp: int
    speed: float
    sway: float
    period: float
    fire_ticks: int
    speed_shot: float
    count: int
    radius: int = 15


# One tick is 50 ms. Roles are visual archetypes, not internal game IDs.
ENEMIES = {
    "bat": EnemySpec(240, 72, 10, 2.8, 0, 0, 0),
    "wisp": EnemySpec(420, 53, 24, 3.4, 43, 134, 1),
    "owl": EnemySpec(680, 47, 42, 4.8, 50, 151, 3),
    "ice": EnemySpec(400, 98, 0, 1, 0, 0, 0),
    "golem": EnemySpec(1350, 34, 6, 3.8, 58, 95, 1, 20),
    "elite": EnemySpec(2850, 29, 65, 5.2, 36, 155, 5, 23),
}


@dataclass
class Enemy:
    ident: int
    kind: str
    x0: float
    y0: float
    born: int
    phase: float
    factor: float
    hp: int
    armed: bool = True

    def position(self, tick: int) -> Point:
        spec = ENEMIES[self.kind]
        age = (tick - self.born) * TICK * self.factor
        # Reflect the horizontal motion rather than clamping a formation at the edge.
        x = self.x0 + spec.sway * (
            sin(self.phase + age * 2 * pi / spec.period) - sin(self.phase)
        )
        return round(300 - abs((x - 18) % 564 - 282)), round(self.y0 + age * spec.speed)


def aim(source: Point, hero: Point) -> float:
    return atan2(hero[0] - source[0], hero[1] - source[1])


def fan(source: Point, angle: float, count: int, spacing: float, speed: float, radius: int = 5):
    for i in range(count):
        theta = angle + (i - (count - 1) / 2) * spacing
        yield Projectile(*source, speed * sin(theta), speed * cos(theta), radius)


def lane(start: Point, end: Point, width: int, hero_y: int) -> tuple[Point, ...]:
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    length = max(1, dx * dx + dy * dy)
    cells = []
    for b in range(hero_y - 55, hero_y + 56, 10):
        for a in range(5, 318, 10):
            t = min(1.0, max(0.0, ((a - x) * dx + (b - y) * dy) / length))
            if hypot(a - x - dx * t, b - y - dy * t) <= width:
                cells.append((a, b))
    return tuple(cells)


@dataclass(frozen=True)
class Schedule:
    period: int
    first: int
    warning: int
    amplitude: int
    y: int
    hp: int


SCHEDULE = {
    "Bat Queen": Schedule(152, 72, 17, 68, 250, 46000),
    "Thunder Owl King": Schedule(240, 0, 20, 80, 245, 70000),
    "Lantern Demon": Schedule(230, 0, 33, 73, 257, 96000),
    "Frost Dragon": Schedule(316, 76, 25, 76, 245, 145000),
}


class Encounter:
    """Capture targets when a warning starts. Never retarget during a charge."""

    def __init__(self, number: int, rng: Random):
        self.name = BOSSES[min(number - 1, len(BOSSES) - 1)]
        self.spec = SCHEDULE[self.name]
        self.hp = self.maximum = round(self.spec.hp * (1 + 0.2 * max(0, number - 4)))
        self.rng = rng
        self.phase = rng.uniform(-0.2, 0.2)
        self.center = self.patrol(0)
        self.source = self.center
        self.target: Point = (159, 545)
        self.warnings: tuple[Point, ...] = ()
        self.shelter: Point | None = None
        self.charge = False
        self.blast: Point | None = None
        self.events: list[str] = []
        self.shots: list[Projectile] = []

    def patrol(self, age: int) -> Point:
        t = age * TICK
        return (
            159 + round(self.spec.amplitude * sin(self.phase + t * 0.94)),
            self.spec.y + round(21 * sin(t * 1.52)),
        )

    def volley(self, label: str, angle: float, count: int, spacing: float, speed: float):
        self.shots.extend(fan(self.center, angle, count, spacing, speed))
        self.events.append(label)

    def update(self, age: int, hero: Point):
        self.events = []
        self.shots = []
        self.warnings = ()
        self.blast = None
        self.charge = False
        self.center = self.patrol(age)
        spec = self.spec
        phase = (age - spec.first) % spec.period if age >= spec.first else -1
        if self.name in ("Bat Queen", "Frost Dragon") and 0 <= phase < spec.warning + 18:
            self._dive(phase, hero)
            return
        angle = aim(self.center, hero)
        if self.name == "Bat Queen":
            if age % 54 == 0:
                self.volley("bat_fan", angle, 7, 0.19, 122)
            if age % 54 in (12, 16, 20):
                self.volley("bat_aim", angle, 1, 0, 174)
        elif self.name == "Thunder Owl King":
            self._owl(phase, hero)
        elif self.name == "Lantern Demon":
            self._lantern(phase, hero)
        else:
            if age % 96 in (0, 24):
                for speed in (108, 137, 167):
                    self.volley("dragon_arc", angle, 11, 0.11, speed)
            if age % 96 in (0, 12, 24, 36, 48):
                self.volley("dragon_ring", self.phase + age * 0.016, 28, pi / 14, 90)

    def _dive(self, phase: int, hero: Point):
        if phase == 0:
            self.source = self.center
            self.target = hero
            self.events.append("charge_warning")
        if phase < self.spec.warning:
            self.center = self.source
            self.warnings = lane(
                self.source, self.target, 32 if self.name == "Bat Queen" else 45, hero[1]
            )
            return
        step = phase - self.spec.warning
        if step == 0:
            self.events.append("charge")
        self.charge = True
        f = min(1, (step + 1) / 7) if step < 8 else (17 - step) / 10
        x, y = self.source if step < 8 else self.center
        self.center = round(x + f * (self.target[0] - x)), round(y + f * (self.target[1] - y))

    def _owl(self, phase: int, hero: Point):
        # Two telegraphed fans, then shorter aimed spreads and flanking shots.
        if phase < 56:
            sub = phase % 28
            if sub == 0:
                self.source = self.center
                self.target = hero
                self.events.append("owl_warning")
            self.center = self.source
            angle = aim(self.source, self.target)
            if sub < self.spec.warning:
                self.warnings = tuple(
                    (round(self.source[0] + d * sin(a)), round(self.source[1] + d * cos(a)))
                    for i in range(-2, 3)
                    for a in [angle + i * 0.23]
                    for d in range(50, 560, 9)
                    if abs(self.source[1] + d * cos(a) - hero[1]) < 60
                    and 0 < self.source[0] + d * sin(a) < 318
                )
            elif sub in (self.spec.warning, self.spec.warning + 3):
                self.volley("owl_lanes", angle, 5, 0.23, 177)
        elif phase % 26 == 0:
            self.volley("owl_fan", aim(self.center, hero), 9, 0.17, 151)
        elif phase % 26 == 6:
            self.volley("owl_cross", pi / 2 * sin(phase * 0.08), 7, 0.32, 135)

    def _lantern(self, phase: int, hero: Point):
        if phase == 0:
            self.shelter = (self.rng.randint(58, 259), self.rng.randint(450, 616))
            self.events.append("shelter_warning")
        if phase == self.spec.warning:
            self.blast = self.shelter
            self.shelter = None
            self.events.append("blast")
        if phase >= self.spec.warning:
            if phase % 36 == 0:
                self.volley("lantern_ring", self.phase + phase * 0.021, 28, pi / 14, 132)
            if phase % 40 == 12:
                self.volley("lantern_fast", aim(self.center, hero), 5, 0.12, 216)
