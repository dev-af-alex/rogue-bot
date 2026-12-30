"""Steering in 318 × 693 game coordinates. Shots fire straight up automatically."""

from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from difflib import get_close_matches
from math import hypot
from typing import Literal

type Point = tuple[int, int]
type Tactic = Literal["wave", "stall", "evade", "finish", "shelter"]
EARLY_BOSSES = ("Bat Queen", "Thunder Owl King", "Lantern Demon")
type Tempo = Literal["current", "fast", "adaptive", "first-two"]
type Skills = Literal["current", "attack", "survival"]


@dataclass(frozen=True)
class Controls:
    exits: bool = False
    blink: bool = False
    tempo: Tempo = "current"
    skills: Skills = "current"
    wave_exits: bool = False
    swipe_guard: bool = False


@dataclass(frozen=True)
class Arena:
    hero: Point
    enemies: tuple[Point, ...] = ()
    shots: tuple[Point, ...] = ()
    gems: tuple[Point, ...] = ()
    warnings: tuple[Point, ...] = ()
    hp_width: int = 0
    boss: str | None = None
    boss_center: Point | None = None
    large_shots: tuple[Point, ...] = ()
    shelter: Point | None = None
    damage_flash: bool = False


class Pacing:
    """Choose whether to aim at a boss when no immediate dodge is needed."""

    def __init__(self, tempo: Tempo = "current"):
        self.tempo = tempo
        self.boss: str | None = None
        self.widths: deque[int] = deque(maxlen=18)
        self.peak = 0
        self.finish = False
        self.recheck = 0.0
        self.hold = False

    def update(
        self,
        arena: Arena,
        shots: tuple[Track, ...] | None = None,
        enemies: tuple[Track, ...] | None = None,
        now: float = 0,
    ) -> Tactic:
        if self.boss != arena.boss:
            self.boss = arena.boss
            self.widths.clear()
            self.peak = 0
            self.finish = False
            self.recheck = 0.0
        if not self.boss:
            return "wave"
        # A projectile can temporarily cover part of the 33 px bar. Do not
        # latch an exit until several observations confirm the loss.
        if arena.hp_width:
            self.widths.append(arena.hp_width)
        # Occlusions mostly shorten the bar. Discard one high outlier too.
        hp = sorted(self.widths)[-2] if len(self.widths) >= 2 else arena.hp_width
        if len(self.widths) >= 10:
            self.peak = max(self.peak, hp)
            if self.peak - hp >= 10 or hp <= 16:
                self.finish = True
        hx, hy = arena.hero
        incoming = sum(abs(x - hx) <= 100 and hy - 180 <= y <= hy + 30 for x, y in arena.shots)
        if self.tempo == "adaptive" and now >= self.recheck:
            self.hold = hp >= 23 and self.peak - hp < 5 and incoming < 6
            self.recheck = now + 0.75
        if arena.warnings or incoming >= 10:
            return "evade"
        if shots is None:
            shots = Tracker().update(arena.shots, now)
        if enemies is None:
            enemies = Tracker(90).update(arena.enemies, now)
        # A single incoming shot can be more urgent than a distant volley.
        _, hold_risk = _risk(hx, hy, 0, 0, _forecast(arena, shots, enemies, now))
        if hold_risk:
            return "evade"
        if self.tempo == "first-two":
            # Keep aiming away even after sustained damage, but only on these fights.
            return "stall" if self.boss in ("Bat Queen", "Thunder Owl King") else "finish"
        stall = self.tempo == "current" or (self.tempo == "adaptive" and self.hold)
        if stall and not self.finish and hp > 16 and self.boss in EARLY_BOSSES:
            return "stall"
        return "finish"


# English names from docs/cloud-flight.md. Treat an offered evolution as
# authoritative even if a chest granted an unobserved prerequisite.
EVOLUTIONS = {
    "Staff Shot": ("Attack", "Golden Cudgel"),
    "Cloud Orbs": ("Max HP", "Nimbus Shield"),
    "Peach Missiles": ("Fire Rate", "Peach Storm"),
    "Lightning Chain": ("Critical", "Thunder God"),
    "Frost Crescent": ("Big Shots", "Blizzard"),
    "Monkey Clones": ("XP Boost", "Clone Army"),
}
PRIORITY = {
    "Second Wind": 175,
    "Healing Peaches": 160,
    "Thunder Peaches": 116,
    "Peach Clones": 115,
    "Overcharge": 106,
    "Deadly Crits": 109,
    "Max HP": 150,
    "Fire Rate": 88,
    "Attack": 92,
    "XP Boost": 68,
    "Critical": 72,
    "Lightning Chain": 95,
    "Monkey Clones": 93,
    "Peach Missiles": 90,
    "Cloud Orbs": 126,
    "Frost Crescent": 118,
    "Staff Shot": 96,
    "Big Shots": 52,
    "Fireworks": 63,
    "Storm Clouds": 90,
    "Peach Orchard": 99,
    "Cloud Riders": 88,
    "Twin Blades": 80,
    "Mirror Staff": 86,
    "Charged Shots": 83,
    "Steam Blast": 79,
    "Frost Tips": 120,
    "Giant Crescent": 65,
    "Golden Eye": 70,
}


def skill_name(text: str) -> str:
    """Rank unambiguous OCR variants only after both raw readings agree."""
    known = PRIORITY.keys() | {evolution for _, evolution in EVOLUTIONS.values()}
    if text in known or len(text) < 8:
        return text
    candidates = get_close_matches(text, known, n=2, cutoff=0.7)
    return candidates[0] if len(candidates) == 1 else text


def choose_skill(
    names: tuple[str, ...],
    levels: dict[str, int] | None = None,
    hp_width: int = 0,
    *,
    supplies_taken: int = 0,
    strategy: Skills = "current",
) -> int:
    owned = levels or {}

    def score(name: str) -> int:
        if strategy == "survival":
            if name == "Max HP":
                return 204 if owned.get(name, 0) < 3 else -1
            if name == "Second Wind" and 0 < hp_width <= 16:
                return 203
            if name == "Frost Crescent":
                return 202 if owned.get(name, 0) < 3 else -1
            if name == "Fireworks":
                return 201
            if name in ("Peach Missiles", "Lightning Chain"):
                # Defer homing damage even at low HP until the Owl's reward.
                return 1 if supplies_taken < 2 else 135
        if name == "Max HP" and 0 < hp_width <= 20:
            return 200
        if strategy == "attack" and name in ("Attack", "Staff Shot", "Fire Rate"):
            return 170
        if name == "Nimbus Shield":
            return 190
        if name == "Blizzard":
            return 165
        # Homing attacks damage the boss even when we aim away from it.
        if name in ("Peach Missiles", "Lightning Chain"):
            if supplies_taken >= len(EARLY_BOSSES):
                return 135
            if hp_width > 16:
                # Prefer upgrades that still let Wukong aim away while healthy.
                return 67
        value = PRIORITY.get(name, 0)
        if name == "XP Boost" and name not in owned and sum(owned.values()) < 5:
            value += 40
        if (
            name == "Max HP"
            and "Fire Rate" in owned
            or name == "Fire Rate"
            and "Max HP" in owned
        ):
            value += 12
        if name in ("Max HP", "Cloud Orbs", "Frost Crescent"):
            return value
        for weapon, (boost, evolution) in EVOLUTIONS.items():
            if name == evolution:
                return 155
            if name == weapon:
                if weapon not in owned and sum(w in owned for w in EVOLUTIONS) < 3:
                    value += 10
                if owned.get(weapon) == 2 and boost in owned:
                    value += 22
            if name == boost and boost not in owned and owned.get(weapon, 0) >= 2:
                value += 24
        return value

    return max(range(len(names)), key=lambda i: score(skill_name(names[i])))


@dataclass(frozen=True)
class Track:
    id: int
    position: Point
    vx: float
    vy: float
    seen: float
    hits: int = 1

    def predict(self, at: float) -> tuple[float, float]:
        dt = at - self.seen
        return self.position[0] + self.vx * dt, self.position[1] + self.vy * dt


class Tracker:
    """One-to-one association by predicted position, in pixels per second."""

    def __init__(self, fall_speed: float = 175):
        self.tracks: list[Track] = []
        self.fall_speed = fall_speed
        self.serial = 0

    def update(self, points: tuple[Point, ...], now: float) -> tuple[Track, ...]:
        # Index rows once. Dense boss volleys contain over 100 projectiles.
        rows = sorted((y, x, j) for j, (x, y) in enumerate(points))
        heights = [item[0] for item in rows]
        pairs = []
        for i, t in enumerate(self.tracks):
            dt = now - t.seen
            if not 0 < dt <= 0.15:
                continue
            x, y = t.predict(now)
            gate = min(38, 6 + dt * (420 if t.hits == 1 else 180))
            start = bisect_left(heights, y - gate)
            stop = bisect_right(heights, y + gate)
            for py, px, j in rows[start:stop]:
                error = (px - x) ** 2 + (py - y) ** 2
                if error <= gate**2:
                    pairs.append((error, i, j))
        used = set()
        matched = {}
        for _, i, j in sorted(pairs):
            if i in used or j in matched:
                continue
            t = self.tracks[i]
            dt = now - t.seen
            dx, dy = points[j][0] - t.position[0], points[j][1] - t.position[1]
            if hypot(dx, dy) > dt * 430 + 2:
                continue
            weight = 1 if t.hits == 1 else 0.53
            vx = t.vx + weight * (dx / max(dt, 0.012) - t.vx)
            vy = t.vy + weight * (dy / max(dt, 0.012) - t.vy)
            matched[j] = Track(t.id, points[j], round(vx, 1), round(vy, 1), now, t.hits + 1)
            used.add(i)
        active = []
        for j, point in enumerate(points):
            if j in matched:
                active.append(matched[j])
            else:
                self.serial += 1
                active.append(Track(self.serial, point, 0, self.fall_speed, now))
        # Bridge brief occlusions without persisting old projectiles after a pause.
        active.extend(
            t
            for i, t in enumerate(self.tracks)
            if i not in used and t.hits > 1 and 0 < now - t.seen < 0.095
        )
        self.tracks = active
        return tuple(active)


# The white marker measures 11–12 pixels in the downsampled recordings.
# Keep the visual estimate separate from the margin for uncertain trajectories.
HERO_RADIUS = 6
MOVEMENT_ONSET = 0.075
DRAGON_FORECAST = 0.050
STEP = 0.135
BEAM = 6
MOVES = (
    (0, 0),
    (-12, 0),
    (12, 0),
    (-24, 0),
    (24, 0),
    (-36, 0),
    (36, 0),
    (0, 18),
    (0, -18),
    (0, 36),
    (0, -36),
    (-24, 18),
    (24, 18),
    (-24, -18),
    (24, -18),
)

type Obstacle = tuple[float, float, float, float, int]
type Preference = Callable[
    [Point, list[Obstacle], tuple[Point, ...], Arena], dict[Point, float]
]


def _forecast(
    arena: Arena, shots: tuple[Track, ...], enemies: tuple[Track, ...], at: float
) -> list[Obstacle]:
    hazards = []
    large = set(arena.large_shots)
    for group, body in ((shots, False), (enemies, True)):
        for t in group:
            x, y = t.predict(at)
            if not (290 < y < 760):
                continue
            radius = 17 if body else (7 if t.position in large else 5)
            margin = 5 if t.hits == 1 else 2
            hazards.append((x, y, t.vx * STEP, t.vy * STEP, HERO_RADIUS + radius + margin))
    if arena.boss_center:
        size = 71 if arena.boss == "Frost Dragon" else 53
        hazards.append((*arena.boss_center, 0, 0, size + HERO_RADIUS))
    return hazards


def _risk(
    x: float, y: float, dx: float, dy: float, hazards: list[Obstacle]
) -> tuple[int, float]:
    """Count collisions and score clearance along the entire movement segment."""
    collisions = 0
    risk = 0.0
    for ox, oy, vx, vy, radius in hazards:
        rx, ry = ox - x, oy - y
        ux, uy = vx - dx, vy - dy
        speed2 = ux * ux + uy * uy
        approach = -(rx * ux + ry * uy)
        if approach <= 0:
            distance2 = rx * rx + ry * ry
        elif approach >= speed2:
            distance2 = (rx + ux) ** 2 + (ry + uy) ** 2
        else:
            distance2 = rx * rx + ry * ry - approach * approach / speed2
        if distance2 < (radius + 10) ** 2:
            clearance = max(0.0, distance2) ** 0.5 - radius
            risk += (10 - clearance) * 0.24
            if clearance < 0:
                collisions += 1
                risk += 18 - clearance * 3
        # A late frame must not strand the hero on a projectile's path.
        # Prefer crossing the line of fire to running ahead of the shot.
        if (vx or vy) and radius < 20:
            ex, ey = rx + ux, ry + uy
            pause = min(2.35, max(0.0, -(ex * vx + ey * vy) / (vx * vx + vy * vy)))
            end_gap = hypot(ex + vx * pause, ey + vy * pause) - radius
            risk += max(0, 9 - end_gap) * 0.35
    return collisions, risk


def _position_score(arena: Arena, x: int, y: int, tactic: Tactic) -> float:
    if arena.boss:
        # Keep room to go either way. The Dragon's charge and the Owl's
        # fan need lateral space. Drop lower for the Demon's radial bursts.
        depth = {"Frost Dragon": 555, "Lantern Demon": 575, "Thunder Owl King": 550}.get(
            arena.boss, 545
        )
        value = -0.026 * abs(y - depth) - 0.05 * max(0, abs(x - 159) - 78)
        if arena.boss_center:
            bx, by = arena.boss_center
            if by > y - 110:
                value += min(100, abs(x - bx)) * 0.065
            elif tactic == "stall":
                # Automatic fire goes straight up. Stop once the line clears
                # the wings, leaving room to dodge on either side.
                value -= max(0, 84 - abs(x - bx)) * 0.055
            elif tactic == "finish":
                value += max(0, 90 - abs(x - bx)) * 0.035
        return value
    value = -0.032 * abs(y - 525) - 0.008 * abs(x - 159)
    # Waves advance on a timer. A crowd or a pile of XP must not outweigh
    # safe spacing. Clear approaching enemies first, ignore distant ones.
    value += min(
        3.0,
        sum(
            max(0, 1 - abs(x - ex) / 52) * (3 - (y - ey) / 180)
            for ex, ey in arena.enemies
            if 80 < y - ey < 330
        ),
    )
    value += min(
        1.6,
        sum(
            max(0, 1 - hypot(x - gx, y - gy - 25) / 65)
            for gx, gy in arena.gems
            if y - 100 < gy < y + 45
        ),
    )
    return value


type Rank = tuple[int, float, float]
type Route = tuple[Rank, int, int, tuple[Point, ...]]


def _enter_shelter(hero: Point, center: Point, hazards: list[Obstacle]) -> Point:
    """Close the gap quickly, then dodge within the inner rim until detonation."""
    x, y = hero
    cx, cy = center
    distances = {
        (dx, dy): hypot(x + dx - cx, y + dy - cy)
        for dx, dy in MOVES
        if 50 <= x + dx <= 270 and 414 <= y + dy <= 608
    }
    if not distances:
        return 0, 0
    # Keep the hitbox and a latency margin inside the 56 px radius.
    limit = max(56 - HERO_RADIUS - 12, min(distances.values()) + 5)
    return min(
        (move for move, distance in distances.items() if distance <= limit),
        key=lambda move: (*_risk(x, y, *move, hazards), distances[move]),
    )


def plan_path(
    arena: Arena,
    shots: tuple[Track, ...],
    enemies: tuple[Track, ...],
    now: float,
    *,
    tactic: Tactic | None = None,
    preferences: dict[Point, float] | None = None,
) -> tuple[Point, ...]:
    """Beam search over four successive moves. Replan before each input."""
    hx, hy = arena.hero
    if arena.boss == "Lantern Demon" and arena.shelter:
        hazards = _forecast(arena, shots, enemies, now)
        return (_enter_shelter(arena.hero, arena.shelter, hazards),)
    if tactic is None:
        tactic = Pacing().update(arena, shots, enemies, now)
    beam: list[Route] = [((0, 0.0, 0.0), hx, hy, ())]
    scores = {}
    for step, weight in enumerate((1.0, 0.75, 0.48, 0.28)):
        hazards = _forecast(arena, shots, enemies, now + step * STEP)
        best: dict[Point, Route] = {}
        for (first_hits, danger, cost), x, y, path in beam:
            nearby = [
                h
                for h in hazards
                if abs(h[0] - x) < 46 + h[4] + abs(h[2])
                and abs(h[1] - y) < 46 + h[4] + abs(h[3])
            ]
            # A reward may leave Wukong more than one step below the
            # flight zone. Permit only upward progress until back inside.
            bottom = max(608, y - 18)
            for dx, dy in MOVES:
                end = x + dx, y + dy
                if not (50 <= end[0] <= 270 and 414 <= end[1] <= bottom):
                    continue
                if end not in scores:
                    value = _position_score(arena, *end, tactic)
                    warning = 0.0
                    if arena.warnings:
                        gap = min(hypot(end[0] - wx, end[1] - wy) for wx, wy in arena.warnings)
                        warning = max(0, 25 - gap) * 2
                    scores[end] = value, warning
                value, warning = scores[end]
                hits, risk = _risk(x, y, dx, dy, nearby)
                effort = 0.026 * hypot(dx, dy)
                if not path and preferences:
                    effort -= preferences.get((dx, dy), 0.0)
                if path and dx * path[-1][0] + dy * path[-1][1] < 0:
                    effort += 0.8
                # Count each immediate threat even if one overlap is unavoidable.
                # Aim only breaks ties after comparing danger over the full path.
                rank = (
                    first_hits if path else hits,
                    danger + weight * (risk + warning),
                    cost + weight * (effort - value),
                )
                if end not in best or rank < best[end][0]:
                    best[end] = (rank, *end, path + ((dx, dy),))
        if not best:
            return ()
        beam = sorted(best.values(), key=lambda item: item[0])[:BEAM]
    return beam[0][3]


# Reserve 300 ms of the reported second for detection and timing error.
# A protected command must also leave room for a slow queue and one full step.
BLINK_WINDOW = 0.70
ARRIVAL_BUDGET = 0.15 + STEP


class Blink:
    """A red flash alone, an obscured HP bar or a lost frame never grants protection."""

    def __init__(self):
        self.widths: deque[int] = deque(maxlen=4)
        self.last: float | None = None
        self.hit: float | None = None
        self.until: float | None = None
        self.boss: str | None = None

    def cancel(self):
        # A reset revokes the move, but the same hit may still be flashing.
        # Keep its monotonic capture time for the entire 950 ms cooldown.
        self.until = None
        self.widths.clear()

    def observe(self, arena: Arena, capture: float) -> float | None:
        if self.last is not None and (
            not 0 < capture - self.last <= 0.24 or arena.boss != self.boss
        ):
            self.cancel()
        self.last = capture
        self.boss = arena.boss
        if arena.boss in ("Lantern Demon", "Boss") or arena.shelter:
            self.cancel()
            return None
        width = arena.hp_width
        if (
            arena.damage_flash
            and 0 < width < max(self.widths, default=0)
            and (self.hit is None or capture - self.hit >= 0.95)
        ):
            self.hit = capture
            self.until = capture + BLINK_WINDOW
        self.widths.append(width)
        if self.until is not None and capture >= self.until:
            self.until = None
        return self.until


def _interval(hazards: list[Obstacle], start: float, length: float) -> list[Obstacle]:
    return [
        (
            x + vx * start / STEP,
            y + vy * start / STEP,
            vx * length / STEP,
            vy * length / STEP,
            r,
        )
        for x, y, vx, vy, r in hazards
    ]


SWIPE_QUEUES_MS = (50, 100, 150)


def intersects(
    origin: Point, move: Point, hazards: list[Obstacle], protected: float = 0
) -> bool:
    """Sweep to the destination and hold there. A blink never excuses a body hit."""
    x, y = origin
    dx, dy = move
    for hazard in hazards:
        start = 0 if hazard[4] >= 20 else max(0, protected)
        if start < STEP:
            phase = start / STEP
            if _risk(
                x + phase * dx,
                y + phase * dy,
                dx * (1 - phase),
                dy * (1 - phase),
                _interval([hazard], start, STEP - start),
            )[0]:
                return True
        start = max(start, STEP)
        if (
            start < STEP + 0.15
            and _risk(x + dx, y + dy, 0, 0, _interval([hazard], start, STEP + 0.15 - start))[0]
        ):
            return True
    return False


def _legal(x: int, y: int):
    for dx, dy in MOVES:
        if 50 <= x + dx <= 270 and 414 <= y + dy <= 608:
            yield dx, dy


def _guard_swipe(
    arena: Arena,
    observed: Point,
    shots: tuple[Track, ...],
    enemies: tuple[Track, ...],
    decision: float,
    at: float,
    planned: Point,
    exit_move: Point | None,
    scores: dict[Point, float] | None,
) -> Point:
    """Veto worse exits. Rescue a network swipe only on unanimous predicted danger."""
    origin = arena.hero
    x, y = origin
    offset = x - observed[0], y - observed[1]

    # Bound both starting positions and every legal target over the swipe and pause.
    def nearby(onset: float):
        return [
            h
            for h in _forecast(arena, shots, enemies, onset)
            if abs(h[0] - x) <= max(36, abs(offset[0])) + h[4] + 3 * abs(h[2])
            and abs(h[1] - y) <= max(36, abs(offset[1])) + h[4] + 3 * abs(h[3])
        ]

    def command(move: Point):
        return move[0] + offset[0], move[1] + offset[1]

    queues = []
    for ms in SWIPE_QUEUES_MS:
        hazards = nearby(decision + ms / 1000)
        if not intersects(origin, planned, hazards):
            if exit_move is None or intersects(origin, exit_move, hazards):
                return planned
        queues.append(hazards)
    immediate = nearby(at) if scores else []
    bodies = [h for hazards in queues for h in hazards if h[4] >= 20]
    visible = [h for h in queues if not intersects(observed, command(planned), h)]
    limit = _risk(x, y, *planned, immediate)[0]
    seen_limit = _risk(*observed, *command(planned), immediate)[0]

    def acceptable(move: Point) -> bool:
        if scores and (move not in scores or move not in _legal(x, y)):
            return False
        delta = command(move)
        if _risk(x, y, *move, immediate)[0] > limit:
            return False
        if _risk(*observed, *delta, immediate)[0] > seen_limit:
            return False
        if any(intersects(observed, delta, h) for h in visible):
            return False
        # A body may already overlap the hero. Never introduce a new crossing,
        # even when another body or projectile masks it in the aggregate count.
        for body in bodies:
            if intersects(origin, move, [body]) and not intersects(origin, planned, [body]):
                return False
            if intersects(observed, delta, [body]) and not intersects(
                observed, command(planned), [body]
            ):
                return False
        return True

    if exit_move is not None:
        return exit_move if acceptable(exit_move) else planned
    if scores:
        best, rank = planned, (2, 0)
        for move in sorted(scores, key=scores.__getitem__, reverse=True):
            if move == planned:
                continue
            hits = sum(intersects(origin, move, h) for h in queues)
            if hits <= rank[0] and hits < 2 and acceptable(move):
                seen = sum(intersects(observed, command(move), h) for h in queues)
                if (hits, seen) < rank:
                    best, rank = move, (hits, seen)
                    if rank == (0, 0):
                        break
        return best
    return planned


def _escape(
    arena: Arena, hazards: list[Obstacle], planned: Point, observed: Point, *, protected: bool
) -> Point | None:
    """Check a short swipe, then count continuations able to withstand a late frame."""
    x, y = arena.hero
    if arena.warnings or not (50 <= x <= 270 and 414 <= y <= 608):
        return None
    local = [
        h
        for h in hazards
        if abs(h[0] - x) <= 72 + h[4] + abs(h[2]) * 3
        and abs(h[1] - y) <= 72 + h[4] + abs(h[3]) * 3
    ]
    if not local:
        return None
    first = _interval(local, 0, 0.05)
    if protected:
        # Only projectiles can be crossed. Avoid bodies throughout, even on a hit.
        bodies = [h for h in hazards if h[4] >= 20]
        if not _risk(x, y, *planned, local)[1] and not _risk(x, y, 0, 0, local)[1]:
            return None
        # The destination itself must remain clear over a range of arrival times.
        arrival = _interval(local, 0.05, 0.30)
        choices = []
        for move in _legal(x, y):
            dx, dy = move
            delta = x + dx - observed[0], y + dy - observed[1]
            if _risk(x, y, dx, dy, bodies)[0] or _risk(*observed, *delta, bodies)[0]:
                continue
            if _risk(x + dx, y + dy, 0, 0, arrival)[1]:
                continue
            choices.append((hypot(dx, dy), move))
        return min(choices)[1] if choices else None

    if not _risk(x, y, *planned, first)[1] and not _risk(x, y, 0, 0, local)[1]:
        return None
    second = _interval(local, 0.05, 0.05)
    pause = _interval(local, 0.10, 0.20)
    safe = {}

    def routes(move: Point):
        dx, dy = move
        hits, risk = _risk(x, y, dx, dy, first)
        if hits:
            return -1, -risk
        px, py = x + dx, y + dy
        exits = []
        for ax, ay in _legal(px, py):
            end = px + ax, py + ay
            if end not in safe:
                safe[end] = not _risk(*end, 0, 0, pause)[0]
            if safe[end] and not _risk(px, py, ax, ay, second)[0]:
                exits.append((ax, ay))
        # Count independent directions as well as endpoints. Several sideways
        # moves against a wall can still leave no room to move vertically.
        if not exits:
            return 0, -risk
        xs, ys = zip(*exits)
        span = max(xs) - min(xs) + max(ys) - min(ys)
        return len(exits) + span / 18, -risk

    current = routes(planned)
    if current[0] >= 6:
        return None
    score, move = max((routes(m), m) for m in _legal(x, y))
    return move if score[0] > max(0, current[0]) else None


@dataclass(frozen=True)
class Decision:
    origin: Point
    tactic: Tactic
    path: tuple[Point, ...]
    proposed: Point | None = None
    source: str = "planner"
    effective_shelter: Point | None = None
    override: str | None = None
    protected_until: float | None = None
    nominal: Point | None = None

    @property
    def guard(self):
        if self.override:
            return self.override
        if self.source == "shelter":
            return "shelter"
        if self.source == "network" and self.proposed != self.nominal:
            return "collision"
        return None

    @property
    def send_by(self) -> float | None:
        if self.override == "blink" and self.protected_until is not None:
            return self.protected_until - ARRIVAL_BUDGET
        return None

    @property
    def mask(self) -> tuple[bool, ...]:
        """Geometric first-step limits before collision ranking, in MOVES order."""
        x, y = self.origin
        bottom = (
            max(608, y - 18) if self.source != "network" and self.tactic != "shelter" else 608
        )
        return tuple(50 <= x + dx <= 270 and 414 <= y + dy <= bottom for dx, dy in MOVES)


class Motion:
    """Keep the last absolute destination while its effect is still in flight."""

    def __init__(
        self,
        *,
        compensate: bool = True,
        policy: Preference | None = None,
        neural_boss: bool = False,
        boss_policies: dict[str, Preference] | None = None,
        controls: Controls = Controls(),
    ):
        if neural_boss and policy is None:
            raise ValueError("A boss policy requires weights")
        self.compensate = compensate
        self.policy = policy
        self.boss_policies = boss_policies or {}
        self.neural_boss = neural_boss
        self.controls = controls
        self.pacing = Pacing(controls.tempo)
        self.blink = Blink()
        self.pending: tuple[Point, float] | None = None
        self.shelter: tuple[Point, float] | None = None

    def reset(self, *, gap: bool = False):
        self.pending = None
        self.shelter = None
        # A first flash may only become visible on the warmup after a blink.
        # Blink.observe invalidates both width history and deadline after 240 ms.
        if not gap:
            self.blink.cancel()

    def warmup(self, arena: Arena, capture: float):
        if self.controls.blink:
            self.blink.observe(arena, capture)

    def sent(self, hero: Point, delta: Point, at: float):
        self.pending = ((hero[0] + delta[0], hero[1] + delta[1]), at)

    def project(self, hero: Point, capture: float) -> Point:
        if not self.compensate or self.pending is None:
            return hero
        (tx, ty), sent = self.pending
        x, y = hero
        if not 0 <= capture - sent <= 0.095 or hypot(tx - x, ty - y) > 72:
            return hero
        # Partial correction limits overshoot when touch events are coalesced.
        return x + round((tx - x) * 0.65), y + round((ty - y) * 0.65)

    def plan(
        self,
        arena: Arena,
        shots: tuple[Track, ...],
        enemies: tuple[Track, ...],
        capture: float,
        decision: float,
    ) -> Decision:
        origin = self.project(arena.hero, capture)
        projected = replace(arena, hero=origin)
        until = self.blink.observe(arena, capture) if self.controls.blink else None
        # Predict threats at movement onset, before the target is fully visible.
        onset = MOVEMENT_ONSET
        if self.neural_boss and arena.boss == "Frost Dragon":
            # A shorter extrapolation keeps the leading row in the sweep.
            onset = DRAGON_FORECAST
        at = decision + (onset if self.compensate else 0.035)
        tactic = self.pacing.update(projected, shots, enemies, at)
        if arena.boss != "Lantern Demon":
            self.shelter = None
        elif arena.shelter:
            self.shelter = arena.shelter, capture
        elif self.shelter and 0 <= capture - self.shelter[1] <= 0.16:
            # Hold through brief occlusion and the white flash at detonation.
            projected = replace(projected, shelter=self.shelter[0])
        else:
            self.shelter = None
        preferences = None
        if self.shelter:
            tactic = "shelter"
        elif (
            self.policy
            and arena.boss
            and (self.neural_boss or tactic == "evade")
            and not (
                arena.boss in EARLY_BOSSES
                and arena.boss_center
                and tactic in ("stall", "finish")
            )
        ):
            hazards = _forecast(projected, shots, enemies, at)
            policy = self.boss_policies.get(arena.boss, self.policy)
            preferences = policy(origin, hazards, arena.warnings, projected)
        source = "shelter" if self.shelter else "planner"
        if self.neural_boss and preferences:
            source = "network"
            tactic = "evade"
            # Keep the network's ranking among moves with the fewest immediate
            # collisions. An isolated safe endpoint can hide a crossing.
            nearby = [
                h
                for h in hazards
                if abs(h[0] - origin[0]) < 36 + h[4] + abs(h[2])
                and abs(h[1] - origin[1]) < 36 + h[4] + abs(h[3])
            ]
            path = (
                min(
                    preferences,
                    key=lambda move: (_risk(*origin, *move, nearby)[0], -preferences[move]),
                ),
            )
        else:
            if preferences:
                source = "tie_break"
            path = plan_path(
                projected, shots, enemies, at, tactic=tactic, preferences=preferences
            )
        proposed = (
            max(preferences, key=preferences.__getitem__)
            if preferences
            else (path[0] if path else None)
        )
        nominal = path[0] if path else None
        override = None
        protected = until is not None and decision + ARRIVAL_BUDGET < until
        exits = self.controls.exits or (self.controls.wave_exits and not arena.boss)
        exit_move = None
        if path and not self.shelter and (protected or exits and tactic in ("wave", "evade")):
            early = _forecast(projected, shots, enemies, decision + 0.025)
            exit_move = _escape(projected, early, path[0], arena.hero, protected=protected)
            if source == "network" and exit_move and not protected:
                # Retain the network's swept collision guard at its normal horizon.
                if _risk(*origin, *exit_move, nearby)[0] > _risk(*origin, *path[0], nearby)[0]:
                    exit_move = None
        if exit_move == nominal:
            exit_move = None
        if (
            self.controls.swipe_guard
            and nominal is not None
            and not (projected.shelter or arena.warnings or protected)
            and arena.boss not in ("Lantern Demon", "Boss")
            and (exit_move is not None or source == "network")
        ):
            move = _guard_swipe(
                projected,
                arena.hero,
                shots,
                enemies,
                decision,
                at,
                nominal,
                exit_move,
                preferences if source == "network" else None,
            )
            if move == nominal and exit_move is not None:
                override = "exit_veto"
                exit_move = None
            elif move != nominal and exit_move is None:
                override = "swipe"
                path = (move,)
        if exit_move is not None:
            override = "blink" if protected else "exits"
            path = (exit_move,)
        if path:
            # Drag resolves its target from the observed position, not the forecast.
            dx, dy = path[0]
            first = (origin[0] + dx - arena.hero[0], origin[1] + dy - arena.hero[1])
            path = (first, *path[1:])
        return Decision(
            origin, tactic, path, proposed, source, projected.shelter, override, until, nominal
        )


def steer(
    arena: Arena,
    shots: tuple[Track, ...] | None = None,
    enemies: tuple[Track, ...] | None = None,
    now: float = 0,
) -> Point | None:
    if shots is None:
        shots = Tracker().update(arena.shots, now)
    if enemies is None:
        enemies = Tracker(90).update(arena.enemies, now)
    path = plan_path(arena, shots, enemies, now)
    return path[0] if path and path[0] != (0, 0) else None
