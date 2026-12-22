"""Treasure Miner. Coordinates are zero-based (column, row) from the top left."""

from dataclasses import dataclass, field
from functools import cache

import cv2
import numpy as np

Cell = tuple[int, int]
SHAPES = {
    "red": (1, 1),
    "yellow": (3, 1),
    "purple": (1, 4),
    "blue": (2, 2),
    "green": (3, 2),
}
DIRECTIONS = ((-1, 0), (1, 0), (0, -1), (0, 1))
VALUES = {"red": 10, "yellow": 6, "purple": 3, "blue": 2}
GRID = tuple((x, y) for y in range(7) for x in range(7))


@dataclass
class Board:
    revealed: dict[Cell, str]
    edges: dict[Cell, frozenset[Cell]] = field(default_factory=dict)


@cache
def placements(color):
    width, height = SHAPES[color]
    return tuple(
        frozenset((x + i, y + j) for i in range(width) for j in range(height))
        for x in range(8 - width)
        for y in range(8 - height)
    )


def candidates(board, color):
    known = {cell for cell, value in board.revealed.items() if value == color}
    blocked = board.revealed.keys() - known
    fits = [
        shape
        for shape in placements(color)
        if known <= shape and not blocked.intersection(shape)
    ]

    # Bright crystal edges lead to another tile of the same crystal.
    def consistent(shape):
        for x, y in known & board.edges.keys():
            actual = {(dx, dy) for dx, dy in DIRECTIONS if (x + dx, y + dy) in shape}
            if actual != board.edges[x, y]:
                return False
        return True

    return [shape for shape in fits if consistent(shape)] or fits


def cell_mask(shape):
    return sum(1 << (7 * y + x) for x, y in shape)


def probabilities(board):
    # Enumerate non-overlapping placements of the four large gems. Every
    # arrangement leaves the same number of possible single red tiles.
    if list(board.revealed.values()).count("red") > 1:
        return {}
    colors = ("green", "purple", "blue", "yellow")
    masks = {
        c: np.array([cell_mask(s) for s in candidates(board, c)], dtype=np.uint64)
        for c in colors
    }
    if not all(len(m) for m in masks.values()):
        return {}
    order = sorted(colors, key=lambda c: len(masks[c]))
    used = np.zeros(1, dtype=np.uint64)
    layouts = {}
    for color in order:
        rows, cols = np.nonzero((used[:, None] & masks[color]) == 0)
        if not len(rows):
            return {}
        layouts = {c: m[rows] for c, m in layouts.items()}
        layouts[color] = cols
        used = used[rows] | masks[color][cols]
    result = {}
    for color, indices in layouts.items():
        # Count each placement once, weighted by its compatible layouts.
        weights = np.bincount(indices, minlength=len(masks[color]))
        bits = np.arange(49, dtype=np.uint64)
        occupied = (masks[color][:, None] >> bits) & 1
        result[color] = (weights @ occupied) / len(used)
    free = np.maximum(0, 1 - sum(result.values()))
    for x, y in board.revealed:
        free[7 * y + x] = 0
    if "red" not in board.revealed.values() and free.sum() > 0:
        result["red"] = free / free.sum()
    return result


def choose_tile(board, picks):
    if picks <= 0:
        return None
    chance = probabilities(board)
    if not chance and board.edges:
        # Glints on animated edges can contradict neighbouring shapes.
        chance = probabilities(Board(board.revealed))
    if not chance:
        return None
    scores = np.zeros(49)
    for color, value in VALUES.items():
        if color not in chance:
            continue
        width, height = SHAPES[color]
        found = list(board.revealed.values()).count(color)
        cost = width * height - found
        if 0 < cost <= picks:
            scores += chance[color] * value / cost
    allowed = np.array([cell not in board.revealed for cell in GRID])
    allowed &= chance["green"] < 1 - 1e-8
    if "green" in board.revealed.values():
        allowed &= chance["green"] == 0
    if not allowed.any():
        return None
    # Prefer the lower green risk even before its first fragment appears.
    scores *= 1 - chance["green"]
    scores[~allowed] = -1
    if scores.max() <= 0:
        # Leave is only enabled after the final pick. When no prize can
        # still be completed, spend it away from the green crystal.
        scores[allowed] = 1 - chance["green"][allowed]
    return GRID[int(scores.argmax())]


def treasure_complete(board, cell):
    color = board.revealed.get(tuple(cell))
    if color not in SHAPES:
        return False
    width, height = SHAPES[color]
    return list(board.revealed.values()).count(color) == width * height


def center(cell):
    x, y = cell
    return round(39.5 + 39.8 * x), round(316.5 + 39.8 * y)


def tile(cell):
    h, s, v = cv2.split(cv2.cvtColor(cell, cv2.COLOR_BGR2HSV))
    bright = (v > 130) & (s > 115)
    if bright.mean() < 0.06:
        return "empty"
    if (bright & (h >= 80) & (h < 130)).mean() > 0.055:
        return "blue"
    if (bright & (h >= 130) & (h < 168)).mean() > 0.055:
        return "purple"
    if (bright & (h >= 35) & (h < 80)).mean() > 0.055:
        return "green"
    if (bright & ((h < 6) | (h >= 168))).mean() > 0.12:
        return "red"
    if ((s > 185) & (v > 205) & (h >= 6) & (h < 35)).mean() > 0.12:
        return "yellow"
    return "covered"


def looks_like_board(frame):
    # A previous visit may already have uncovered some of the board.
    b, g, r = cv2.split(frame[1192:2296:32, 80:1192:32])
    if ((r > 140) & (r > g) & (g > b) & (b > 45) & (b < 145)).mean() > 0.5:
        return True
    # After several visits the fixed borders around the picks and remaining
    # treasure count survive even when almost all the dirt is gone.
    corners = frame[np.ix_([263 * 4, 590 * 4], [26 * 4, 292 * 4])]
    return bool(np.max(abs(corners.astype(int) - [55, 64, 91])) < 10)


def scan(frame):
    small = cv2.resize(frame, (318, 693), interpolation=cv2.INTER_AREA)
    picks = sum(small[265:285, x - 10 : x + 10].mean() > 63 for x in range(43, 289, 29))
    board = Board({})
    for cell in GRID:
        x, y = center(cell)
        patch = small[y - 18 : y + 18, x - 18 : x + 18]
        color = tile(patch)
        if color == "covered":
            continue
        board.revealed[cell] = color
        if color in {"yellow", "blue", "green", "purple"}:
            light = patch.max(axis=2)
            sides = (light[:, :4], light[:, -4:], light[:4], light[-4:])
            board.edges[cell] = frozenset(
                d
                for d, side in zip(DIRECTIONS, sides, strict=True)
                if side.mean() > 145
            )
    return board, int(picks)
