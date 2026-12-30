"""Small CPU policy shared by offline rollouts and optional live tie breaking."""

from io import BytesIO
from pathlib import Path

import numpy as np

from rogue_bot.domain.time_attack import EARLY_BOSSES, MOVES, STEP, Arena, Obstacle, Point

ACTIONS = np.asarray(MOVES, dtype=np.float32)
TIMES = np.array([0.05, 0.135, 0.24, 0.4, 0.6], dtype=np.float32)
DISPLACEMENT = ACTIONS[:, None, :] * np.minimum(1, TIMES[None, :, None] / STEP)
LEGACY_INPUTS = 14
INPUTS = 21
WIDTHS = {1: LEGACY_INPUTS, 2: 19, 3: INPUTS, 4: 32, 5: 35}
HIDDEN = 24
EXITS = np.array([[-32, 0], [32, 0], [0, -32], [0, 32]], dtype=np.float32)


def features(
    hero: Point,
    hazards: list[Obstacle],
    warnings: tuple[Point, ...] = (),
    *,
    version: int = 3,
    arena: Arena | None = None,
):
    """Per-action clearance and crowding. No simulator state or future spawns."""
    x, y = hero
    destinations = ACTIONS + hero
    edge = np.minimum(destinations - (50, 414), (270, 608) - destinations)
    valid = (edge >= 0).all(axis=1)
    nearby = [
        h
        for h in hazards
        if abs(h[0] - x) < 120 + 5 * abs(h[2]) and abs(h[1] - y) < 120 + 5 * abs(h[3])
    ]
    obs = np.zeros((len(MOVES), WIDTHS[version]), dtype=np.float32)
    # Cloud blades and clones can be tagged as small enemies. Preserve body
    # proximity separately so it does not hide incoming shots.
    if version >= 2:
        bodies = [h for h in nearby if 20 <= h[4] < 50]
        nearby = [h for h in nearby if not 20 <= h[4] < 50]
        if bodies:
            bx, by, vx, vy, r = np.asarray(bodies, dtype=np.float32).T
            gap = (
                np.hypot(destinations[:, 0, None] - bx - vx, destinations[:, 1, None] - by - vy)
                - r
            )
            obs[:, 18] = np.clip(1 - gap.min(axis=1) / 32, 0, 1.5)
    if nearby:
        ox, oy, vx, vy, r = np.asarray(nearby, dtype=np.float32).T
        dx = ox - x + (TIMES[:, None] / STEP) * vx - DISPLACEMENT[:, :, 0, None]
        dy = oy - y + (TIMES[:, None] / STEP) * vy - DISPLACEMENT[:, :, 1, None]
        gap = np.sqrt(dx * dx + dy * dy) - r
        obs[:, :5] = np.clip((35 - gap.min(axis=2)) / 35, 0, 1.5)
        obs[:, 5:10] = np.clip((50 - gap) / 50, 0, 1).sum(axis=2).clip(0, 5) / 5
    obs[:, 10:12] = np.clip(1 - edge / 60, 0, 1)
    obs[:, 12] = np.linalg.norm(ACTIONS, axis=1) / 36
    obs[:, 13] = 1
    if version == 1:
        return obs, valid
    if warnings:
        wx, wy = np.asarray(warnings, dtype=np.float32).T
        dist = np.hypot(destinations[:, 0, None] - wx, destinations[:, 1, None] - wy)
        obs[:, 14] = np.clip(1 - dist.min(axis=1) / 32, 0, 1)
        obs[:, 15] = np.clip(1 - dist / 50, 0, 1).sum(axis=1).clip(0, 12) / 12
        if version >= 5:
            # A wide charge lane saturates both short-range warning inputs.
            # Retain clearance and the direction toward its less crowded side.
            obs[:, 32] = np.minimum(1, dist.min(axis=1) / 70)
            density = np.maximum(0, 1 - dist / 80).sum(axis=1)
            obs[:, 33] = density / max(1.0, float(density.max()))
    obs[:, 16] = np.clip(edge.min(axis=1) / 45, 0, 1)
    exits = destinations[:, None, :] + EXITS
    free = ((exits >= (50, 414)) & (exits <= (270, 608))).all(axis=2)
    if nearby:
        ex = exits[:, :, 0, None] - (ox + vx * (0.24 / STEP))
        ey = exits[:, :, 1, None] - (oy + vy * (0.24 / STEP))
        free &= (ex * ex + ey * ey > (r + 5) ** 2).all(axis=2)
    obs[:, 17] = free.mean(axis=1)
    if version >= 3 and nearby:
        # Sweep the full first move. Two safe endpoints may straddle a shot.
        ux = vx - ACTIONS[:, 0, None]
        uy = vy - ACTIONS[:, 1, None]
        t = np.clip(((x - ox) * ux + (y - oy) * uy) / np.maximum(ux * ux + uy * uy, 1e-6), 0, 1)
        gap = np.hypot(ox - x + t * ux, oy - y + t * uy) - r
        obs[:, 19] = np.clip((12 - gap.min(axis=1)) / 12, 0, 2)
        # Count trajectories passing near each destination over the next second.
        rx = destinations[:, 0, None] - ox
        ry = destinations[:, 1, None] - oy
        at = np.clip((rx * vx + ry * vy) / np.maximum(vx * vx + vy * vy, 1e-6), 1, 1.05 / STEP)
        gap = np.hypot(rx - at * vx, ry - at * vy) - r
        obs[:, 20] = np.clip(1 - gap / 36, 0, 1).sum(axis=1).clip(0, 12) / 12
    if version >= 4 and arena:
        # Only signals also visible on the emulator. No future spawn or attack timers.
        obs[:, 21] = arena.hp_width / 33
        if arena.shelter:
            sx, sy = arena.shelter
            distance = np.hypot(destinations[:, 0] - sx, destinations[:, 1] - sy)
            obs[:, 22] = 1
            obs[:, 23] = np.minimum(1, distance / 210)
            obs[:, 24] = distance <= 50
            if version >= 5:
                obs[:, 34] = (np.hypot(sx - x, sy - y) - distance) / 36
        if arena.boss_center:
            obs[:, 25] = np.clip(1 - abs(destinations[:, 0] - arena.boss_center[0]) / 65, 0, 1)
        if arena.gems:
            gx, gy = np.asarray(arena.gems).T
            gaps = np.hypot(destinations[:, 0, None] - gx, destinations[:, 1, None] - gy)
            obs[:, 26] = np.clip(1 - gaps.min(axis=1) / 105, 0, 1)
        for i, name in enumerate((*EARLY_BOSSES, "Frost Dragon")):
            obs[:, 27 + i] = arena.boss == name
        if arena.enemies:
            xs = [px for px, py in arena.enemies if py < y]
            if xs:
                obs[:, 31] = np.clip(
                    1 - abs(destinations[:, 0, None] - xs).min(axis=1) / 26, 0, 1
                )
    return obs, valid


class DodgePolicy:
    def __init__(self, hidden, output, *, version=3):
        self.version = version
        if (
            version not in WIDTHS
            or hidden.shape != (WIDTHS[version], HIDDEN)
            or output.shape != (HIDDEN,)
            or not np.isfinite(hidden).all()
            or not np.isfinite(output).all()
        ):
            raise ValueError("Invalid Wukong policy weights")
        self.hidden = hidden
        self.output = output

    def logits(self, obs, valid):
        return np.where(valid, np.tanh(obs @ self.hidden) @ self.output, -1e9)

    def __call__(
        self,
        hero: Point,
        hazards: list[Obstacle],
        warnings: tuple[Point, ...] = (),
        arena: Arena | None = None,
    ) -> dict[Point, float]:
        obs, valid = features(hero, hazards, warnings, version=self.version, arena=arena)
        if not valid.any():
            return {}
        scores = self.logits(obs, valid)
        # A common offset carries no preference. Scale the range instead
        # of clipping high logits into a tie.
        scores = (scores - scores[valid].max()) / max(1.0, float(np.ptp(scores[valid])) / 10)
        return {move: float(score) for move, score, ok in zip(MOVES, scores, valid) if ok}

    def save(self, path: Path):
        with path.open("xb") as file:
            np.savez(file, version=self.version, hidden=self.hidden, output=self.output)

    @classmethod
    def load(cls, path: Path | BytesIO):
        with np.load(path, allow_pickle=False) as data:
            return cls(
                data["hidden"].astype(np.float32),
                data["output"].astype(np.float32),
                version=data["version"].item(),
            )
