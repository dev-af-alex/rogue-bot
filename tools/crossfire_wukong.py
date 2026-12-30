"""Offline crossfire curriculum. The pilot sees only Episode.read() and the clock."""

from dataclasses import replace
from math import cos, pi, sin
from random import Random

from rogue_bot.domain.time_attack import Tracker
from rogue_bot.domain.time_attack_patterns import Encounter, aim, fan
from rogue_bot.domain.time_attack_sim import TICK, Projectile
from rogue_bot.domain.time_attack_survival import Survival
from tools.split_wukong import Scenario, scenario
from tools.train_wukong import Sensors

# Reference speeds, fallback counts and E1 counts on unscaled training templates.
# Ordinary waves use p90 because their median may be zero.
TEMPLATES = {
    "Bat Queen": (125, 7, 10),
    "Thunder Owl King": (152, 22, 50),
    "Lantern Demon": (132, 25, 41),
    "Frost Dragon": (105, 100, 154),
    "wave": (135, 11, 77),
}


class Crossfire(Survival):
    def __init__(
        self,
        spec: Scenario,
        wave,
        ticks,
        protection_ms,
        profile,
        jitter=False,
        skills=None,
        *,
        start=(159, 545),
        start_at_warning=False,
    ):
        self.spec = spec
        self.groups = profile["groups"] if profile else {}
        self.pattern = Random(f"pattern:{spec.world}")
        self.radii = Random(f"radii:{spec.world}") if jitter else None
        self.offset = self.pattern.randrange(8)
        self.hide_marker = -1
        self.scale = {}
        for name, (speed, density, reference) in TEMPLATES.items():
            group = self.groups.get(name, {})
            velocity = group.get("shots_speed", {}).get("p50", speed) / speed
            q = "p90" if name == "wave" else "p50"
            count = group.get("shots_per_frame", {}).get(q, density) / reference
            self.scale[name] = velocity, max(0.1, min(1.5, count)) * spec.density
        super().__init__(
            spec.world,
            start=start,
            start_at_warning=start_at_warning,
            wave=wave,
            delay=spec.delay,
            ticks=ticks,
            upgrade_seed=spec.upgrades,
            protection_ms=protection_ms,
            skills=skills,
        )

    def _formation(self):
        super()._formation()
        if 13 <= self.wave <= 17:
            # Heavies survive long enough for the next formation to pass them.
            self._spawn("golem", self.pattern.choice((72, 246)), 136, pi)
            for x, kind in zip((103, 215), self.spec.composition, strict=True):
                self._spawn(kind, x, 107, self.pattern.random() * 2 * pi)

    def _add(self, s: Projectile):
        speed, count = self.scale[self.boss or "wave"]
        if not self.boss and not 13 <= self.wave <= 17:
            count = self.spec.density
        speed *= self.pattern.uniform(0.97, 1.03)
        for i in range(int(count + self.pattern.random())):
            # Extra shots diverge instead of stacking at the same position.
            angle = i * 0.075
            vx = speed * (s.vx * cos(angle) - s.vy * sin(angle))
            vy = speed * (s.vy * cos(angle) + s.vx * sin(angle))
            radius = self.radii.choice((5, 7)) if self.radii else s.radius
            super()._add(replace(s, vx=vx, vy=vy, radius=radius))

    def _boss_step(self, boss: Encounter, age: int):
        if age == 0:
            group = self.groups.get(boss.name, {})
            spec = boss.spec
            duration = group.get("warning_s", {}).get("p50", spec.warning * TICK)
            period = group.get("warning_period_s", {}).get("p50", spec.period * TICK)
            boss.spec = replace(
                spec,
                warning=min(
                    24 if boss.name == "Thunder Owl King" else 45,
                    max(1, round(duration / TICK)),
                ),
                period=max(60, round(period / TICK)),
            )
            if boss.name == "Thunder Owl King":
                for x, kind in zip((65, 253), self.spec.composition, strict=True):
                    self._spawn(kind, x, 244, 0)
                self._spawn("owl", 159, 189, pi)
        super()._boss_step(boss, age)
        if "shelter_warning" in boss.events and boss.shelter:
            x, y = boss.shelter
            hx, hy = self.hero
            self._spawn("golem", (hx + x) / 2, (hy + y) / 2 - 30, 0)
            self.hide_marker = self.tick + boss.spec.warning - 3

    def _row(self, y: int, speed: int, count: int):
        family = self.spec.family
        source = (159, y)
        angle = aim(source, self.hero)
        if family in ("aimed_fan", "rotating_ring"):
            ring = family == "rotating_ring"
            yield from fan(
                source,
                self.now if ring else angle,
                count,
                2 * pi / count if ring else 0.16,
                speed,
            )
            return
        for i in range(count):
            x = 26 + 266 * i / (count - 1)
            vx = 0
            if family == "staggered_rows":
                y0 = y + 24 * (i % 2)
            else:
                y0 = y
            if family == "crossfire":
                vx = (1 if i % 2 else -1) * speed * 0.36
            elif family == "pincer":
                vx = (159 - x) * 0.55
            yield Projectile(x, y0, vx, (speed**2 - vx**2) ** 0.5, 5)

    def _attacks(self):
        super()._attacks()
        age = self.tick - self.wave_start
        t = age + self.offset
        if self.boss == "Thunder Owl King" and t % 26 == 10:
            # A spreading row crosses the aimed fans and the surviving escorts.
            for i in range(-4, 5):
                self._add(Projectile(159 + i * 23, 247, i * 12, 145, 5))
            self._emit("owl_spread")
        if self.boss == "Frost Dragon" and t % 24 == 12:
            for x in range(27, 316, 24):
                self._add(Projectile(x, 185, 0, 183, 5))
            self._emit("dragon_row")
        if 13 <= self.wave <= 17 and t % 56 == 9:
            for x in (45, 273):
                for shot in fan((x, 259), aim((x, 259), self.hero), 3, 0.15, 142):
                    self._add(shot)
            self._emit("crossing")
        if self.boss == "Bat Queen" or (not self.boss and self.wave < 13):
            return
        if t % (14 if self.boss == "Frost Dragon" else 52) == 12:
            for shot in self._row(200, 156, 9):
                self._add(shot)
            self._emit(self.spec.family)

    def observe(self):
        arena, tracks = super().observe()
        if arena.shelter and self.tick >= self.hide_marker:
            arena = replace(arena, shelter=None)
        return arena, tracks


class Episode:
    def __init__(self, sim: Crossfire, mode: str, jitter: bool):
        self.sim = sim
        self.actions = Random(sim.spec.actions)
        self.sensors = Sensors(mode, sim.spec.perception)
        self.jitter = jitter
        self.latency = Random(f"delay:{sim.spec.world}")

    def read(self):
        # The visual pattern lasts one second even in the short-protection stress test.
        sim = self.sim
        age = sim.tick - sim.last_hit if sim.last_hit is not None else 20
        if age < 20 and age % 4 >= 2:
            self.sensors.shots = Tracker()
            self.sensors.enemies = Tracker(90)
            return None
        arena, shots, enemies = self.sensors.read(sim)
        return replace(arena, damage_flash=age < 2), shots, enemies

    def step(self, command):
        sim = self.sim
        queue = sim.queue
        if command is None:
            # UP sends no new destination. Already sent touches can still become visible.
            x, y = queue[-1] if queue else sim.hero
            command = (x - sim.hero[0], y - sim.hero[1])
        elif self.jitter and self.latency.random() < 0.15:
            # Correlated delay changes coalesce commands or repeat the current position.
            target = min(3, max(1, sim.spec.delay + self.latency.choice((-1, 0, 1))))
            while len(queue) < target:
                queue.appendleft(sim.hero)
            while len(queue) > target:
                queue.popleft()
        return sim.step(command)


def episode(
    part,
    index,
    *,
    wave=1,
    ticks=12000,
    protection_ms=1000,
    mode="e1",
    profile=None,
    jitter=False,
    skills=None,
):
    return Episode(
        Crossfire(scenario(part, index), wave, ticks, protection_ms, profile, jitter, skills),
        mode,
        jitter,
    )


def edge_case(*, rescue: bool):
    """Paired descending walls. Compare the first move with exact swept collisions."""
    sim = Survival(1, wave=13, ticks=11, start=(159, 572), delay=1, protection_ms=1000)
    sim.units.clear()
    height, gap = (547, 3) if rescue else (541, 2)
    for i in range(-5, 6):
        if i != gap:
            sim._add(Projectile(159 + i * 17, height, 0, 180, 5))
    return sim
