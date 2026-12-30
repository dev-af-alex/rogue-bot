"""Numerical Time Attack environment for seeded, closed-loop RL rollouts."""

from collections import Counter, deque
from dataclasses import dataclass
from math import hypot
from random import Random

from rogue_bot.domain.time_attack import HERO_RADIUS, Arena, Point, Skills, Track, choose_skill
from rogue_bot.domain.time_attack_patterns import ENEMIES, Encounter, Enemy, aim, fan
from rogue_bot.domain.time_attack_sim import TICK, Projectile, crosses

WAVE_TICKS = 180
BOSS_INTERVAL = 6
SHELTER_RADIUS = 56
BASE_HP = 120
HIT_COOLDOWN = 9
BUILD = ("Max HP", "Staff Shot", "Attack", "Fire Rate", "XP Boost", "Critical")
BOOST_SLOTS = 4
MAX_LEVEL = (1 + BOOST_SLOTS) * 3  # One modeled weapon, three ranks per skill.


@dataclass(frozen=True)
class Event:
    tick: int
    name: str
    value: int = 0


@dataclass
class Bolt:
    x: int
    y: int
    damage: int
    vx: int


class Survival:
    """One run or a curriculum slice. All times except now are in simulation ticks."""

    def __init__(
        self,
        seed: int,
        *,
        wave: int = 1,
        delay: int = 2,
        ticks: int = 1800,
        start: Point = (159, 545),
        start_at_warning: bool = False,
        upgrade_seed: int | None = None,
        protection_ms: int = HIT_COOLDOWN * 50,
        skills: Skills | None = None,
    ):
        if protection_ms <= 0 or protection_ms % 50:
            raise ValueError("Protection must be a positive multiple of 50 ms")
        self.hit_cooldown = protection_ms // 50
        self.last_hit: int | None = None
        if min(wave, ticks) < 1 or delay < 0:
            raise ValueError("Invalid initial wave, delay or horizon")
        self.rng = Random(seed)
        self.upgrades = self.rng if upgrade_seed is None else Random(upgrade_seed)
        self.wave = wave
        self.limit = ticks
        self.tick = 0
        self.wave_start = 0
        self.hero: Point = start
        self.queue = deque([self.hero] * delay)
        self.hp = BASE_HP
        self.invulnerable_until = 0
        self.skills = Counter({"Staff Shot": 1})
        self.offers = []
        self.strategy = skills
        self.level = 1
        self.xp = 0
        self.serial = 0
        self.units: list[Enemy] = []
        self.shots: list[Projectile] = []
        self.bolts: list[Bolt] = []
        self.gems: list[Point] = []
        self.events: list[Event] = []
        self.encounter: Encounter | None = None
        self.next_fire = 0
        self.kills = 0
        # A later curriculum start gets a plausible loadout, not five empty waves.
        for _ in range((wave - 1) // 2):
            self._upgrade()
            if self.level >= 14:
                break
        self.hp = self.maximum
        self.events.clear()
        self._start(start_at_warning)

    @property
    def maximum(self) -> int:
        return BASE_HP + 60 * self.skills["Max HP"]

    @property
    def now(self) -> float:
        return self.tick * TICK

    @property
    def boss(self) -> str | None:
        return self.encounter.name if self.encounter else None

    @property
    def terminated(self) -> bool:
        return self.hp <= 0

    @property
    def truncated(self) -> bool:
        return self.tick >= self.limit and not self.terminated

    @property
    def done(self) -> bool:
        return self.terminated or self.truncated

    def _emit(self, name: str, value: int = 0):
        self.events.append(Event(self.tick, name, value))

    def _id(self):
        self.serial += 1
        return self.serial

    def _heal(self, amount: int):
        before = self.hp
        self.hp = min(self.maximum, self.hp + amount)
        if self.hp > before:
            self._emit("heal", self.hp - before)

    def _upgrade(self):
        boosts = sum(skill != "Staff Shot" for skill in self.skills)
        free = [
            skill
            for skill in BUILD
            if self.skills[skill] < 3 and (skill in self.skills or boosts < BOOST_SLOTS)
        ]
        if not free:
            return
        offer = ()
        if self.strategy is None:
            skill = self.upgrades.choice(free)
        else:
            offer = tuple(self.upgrades.sample(free, min(3, len(free))))
            index = choose_skill(
                offer, self.skills, round(33 * self.hp / self.maximum), strategy=self.strategy
            )
            skill = offer[index]
        self.level += 1
        self.skills[skill] += 1
        if offer:
            self.offers.append((self.tick, offer, skill, dict(self.skills)))
        self._emit("level", self.level)
        self._emit(skill, self.skills[skill])
        if skill == "Max HP":
            self._heal(round(self.maximum * 0.4))

    def _start(self, at_warning: bool = False):
        self.wave_start = self.tick
        self._emit("wave", self.wave)
        if self.wave % BOSS_INTERVAL == 0:
            self.encounter = Encounter(self.wave // BOSS_INTERVAL, self.rng)
            self._emit("boss", self.wave // BOSS_INTERVAL)
            if at_warning:
                self.wave_start -= self.encounter.spec.first
            self._boss_step(self.encounter, self.tick - self.wave_start)
            self._attacks()
        else:
            self._formation()

    def _formation(self):
        block = (self.wave - 1) // BOSS_INTERVAL
        count = min(6, 3 + block + self.rng.randrange(2))
        spacing = 255 / (count - 1)
        phase = self.rng.random() * 6.28
        pool = ["bat"]
        if self.wave >= 2:
            pool += ["wisp", "ice"]
        if self.wave >= 4:
            pool += ["owl"]
        if self.wave >= 7:
            pool += ["golem"]
        kind = self.rng.choice(pool)
        if self.encounter:
            count = min(3, count)
            spacing = 96
            kind = self.rng.choice(["bat", "wisp", "owl"])
        for i in range(count):
            x = 159 + (i - (count - 1) / 2) * spacing
            self._spawn(kind, x, 84 - abs(i - (count - 1) / 2) * 10, phase, armed=i % 2 == 0)
        self._emit("formation", count)
        if self.tick == self.wave_start and self.wave % BOSS_INTERVAL == 3:
            self._spawn("elite", 159, 100, phase)
            self._emit("elite")

    def _spawn(self, kind: str, x: float, y: float, phase: float, *, armed: bool = True):
        hp = round(ENEMIES[kind].hp * (1 + 0.12 * ((self.wave - 1) // BOSS_INTERVAL)))
        self.units.append(
            Enemy(
                self._id(), kind, x, y, self.tick, phase, self.rng.uniform(0.9, 1.1), hp, armed
            )
        )
        self._emit("spawn_" + kind, self.serial)

    @property
    def enemies(self) -> tuple[Track, ...]:
        tracks = []
        for unit in self.units:
            x, y = unit.position(self.tick)
            if y < 72:
                continue
            a, b = unit.position(self.tick - 1)
            tracks.append(
                Track(unit.ident, (x, y), (x - a) / TICK, (y - b) / TICK, self.now, 2)
            )
        return tuple(tracks)

    def observe(self) -> tuple[Arena, tuple[Track, ...]]:
        tracks = tuple(
            Track(s.ident, (round(s.x), round(s.y)), s.vx, s.vy, self.now, 2)
            for s in self.shots
            if 0 <= s.x < 318 and 72 <= s.y < 660
        )
        boss = self.encounter
        arena = Arena(
            hero=self.hero,
            hp_width=round(33 * self.hp / self.maximum),
            enemies=tuple(e.position for e in self.enemies),
            shots=tuple(t.position for t in tracks),
            large_shots=tuple(
                (round(s.x), round(s.y))
                for s in self.shots
                if s.radius > 5 and 0 <= s.x < 318 and 72 <= s.y < 660
            ),
            boss=self.boss,
            boss_center=boss.center if boss else None,
            warnings=boss.warnings if boss else (),
            shelter=boss.shelter if boss else None,
            gems=tuple(self.gems),
        )
        return arena, tracks

    def _add(self, s: Projectile):
        s.ident = self._id()
        self.shots.append(s)

    def _boss_step(self, boss: Encounter, age: int):
        boss.update(age, self.hero)
        # Record the cause even if the hero dies before the next volley is queued.
        for name in boss.events:
            self._emit(name)

    def _attacks(self):
        boss = self.encounter
        if boss:
            for s in boss.shots:
                self._add(s)
        for unit in self.units:
            spec = ENEMIES[unit.kind]
            age = self.tick - unit.born
            first = 16 if unit.kind == "elite" else 30
            if not spec.fire_ticks or age < first or (age - first) % spec.fire_ticks:
                continue
            if not unit.armed or (unit.kind != "elite" and age > first):
                continue
            pos = unit.position(self.tick)
            if pos[1] >= self.hero[1]:
                continue
            self._emit(unit.kind + "_shot", spec.count)
            for s in fan(
                pos,
                aim(pos, self.hero),
                spec.count,
                0.19,
                spec.speed_shot,
                7 if unit.kind == "golem" else 5,
            ):
                self._add(s)

    def _damage(self, source: str, amount: int):
        if self.tick < self.invulnerable_until or self.terminated:
            return
        loss = min(self.hp, amount)
        self.hp -= loss
        self.last_hit = self.tick
        self.invulnerable_until = self.tick + self.hit_cooldown
        self._emit(source, loss)
        if self.terminated:
            self._emit("death")

    def _defend(self, old: Point, old_center: Point | None):
        remaining = []
        hit = 0
        for s in self.shots:
            if s.advance(old, self.hero):
                hit = max(hit, 14 if s.radius > 5 else 10 + min(self.wave // BOSS_INTERVAL, 4))
            elif -8 < s.x < 326 and 0 < s.y < 662:
                remaining.append(s)
        self.shots = remaining
        boss = self.encounter
        if boss and boss.blast:
            if (
                hypot(self.hero[0] - boss.blast[0], self.hero[1] - boss.blast[1]) + HERO_RADIUS
                > SHELTER_RADIUS
            ):
                self._damage("blast_hit", 17)
            else:
                self._emit("sheltered")
        if (
            boss
            and old_center
            and crosses(
                old_center,
                boss.center,
                old,
                self.hero,
                HERO_RADIUS + (65 if boss.name == "Frost Dragon" else 48),
            )
        ):
            self._damage("charge_hit" if boss.charge else "boss_contact", 19)
        if hit:
            self._damage("shot_hit", hit)
        alive = []
        for unit in self.units:
            pos = unit.position(self.tick)
            if crosses(
                unit.position(self.tick - 1),
                pos,
                old,
                self.hero,
                HERO_RADIUS + ENEMIES[unit.kind].radius,
            ):
                self._damage("contact", 12)
            elif pos[1] < 665:
                alive.append(unit)
        self.units = alive

    def _staff(self):
        x, y = self.hero
        rank = self.skills["Staff Shot"]
        if self.tick >= self.next_fire:
            self.next_fire = self.tick + round(5 / (1 + 0.28 * self.skills["Fire Rate"]))
            damage = round(245 * (1 + 0.35 * self.skills["Attack"]) * (1.3 if rank == 3 else 1))
            for offset, vx in (
                [(0, 0)]
                if rank == 1
                else [(-6, 0), (6, 0)] + ([(-6, -7), (6, 7)] if rank == 3 else [])
            ):
                crit = self.rng.random() < 0.18 * self.skills["Critical"]
                self.bolts.append(Bolt(x + offset, y - 10, damage * (2 if crit else 1), vx))
        active = []
        boss = self.encounter
        for bolt in self.bolts:
            a = bolt.x, bolt.y
            bolt.x += bolt.vx
            bolt.y -= 26
            b = bolt.x, bolt.y
            # The first intercepted target absorbs the bolt.
            target = None
            nearest = -1
            if boss and boss.hp > 0 and crosses(a, b, boss.center, boss.center, 49):
                target = boss
                nearest = boss.center[1]
            for unit in self.units:
                pos = unit.position(self.tick)
                if (
                    unit.hp > 0
                    and pos[1] > nearest
                    and crosses(a, b, pos, pos, ENEMIES[unit.kind].radius + 3)
                ):
                    target = unit
                    nearest = pos[1]
            if target:
                target.hp = max(0, target.hp - bolt.damage)
                if target.hp == 0 and isinstance(target, Enemy):
                    self.kills += 1
                    self._emit("kill", target.ident)
                    self.gems.append(target.position(self.tick))
            elif bolt.y > 40 and 0 < bolt.x < 318:
                active.append(bolt)
        self.bolts = active
        self.units = [u for u in self.units if u.hp > 0]

    def _collect(self):
        keep = []
        for x, y in self.gems:
            dx, dy = self.hero[0] - x, self.hero[1] - y
            distance = hypot(dx, dy)
            if distance <= 26:
                gain = 100 + 35 * self.skills["XP Boost"]
                self.xp += gain
                self._emit("xp", gain)
                if self.xp >= self.level * 300 + 200 and self.level < MAX_LEVEL:
                    self.xp -= self.level * 300 + 200
                    self._upgrade()
            elif distance < 105:
                keep.append((x + round(17 * dx / distance), y + round(17 * dy / distance)))
            elif y < 660:
                keep.append((x, y + 5))
        self.gems = keep

    def step(self, delta: Point) -> float:
        if self.done:
            raise RuntimeError("Episode already ended")
        old = self.hero
        self.queue.append(
            (min(270, max(50, old[0] + delta[0])), min(608, max(414, old[1] + delta[1])))
        )
        self.hero = self.queue.popleft()
        self.tick += 1
        age = self.tick - self.wave_start
        boss = self.encounter
        center = boss.center if boss else None
        if boss:
            self._boss_step(boss, age)
        self._defend(old, center)
        if not self.terminated:
            self._staff()
            self._collect()
            if boss and not boss.hp:
                self._emit("boss_kill", self.wave // BOSS_INTERVAL)
                self._emit("supplies")
                self._heal(round(self.maximum * 0.25))
                self.encounter = None
                self.units.clear()
                self.shots.clear()
                self.bolts.clear()
                self.wave += 1
                self._start()
            elif not boss and age >= WAVE_TICKS:
                self.wave += 1
                self._start()
            else:
                if age % (95 if boss else 40) == 0:
                    self._formation()
                self._attacks()
        # One unit per second alive. No bonus for forcing a boss transition.
        return TICK
