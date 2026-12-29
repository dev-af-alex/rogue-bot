"""Treasure Miner. Coordinates are zero-based (column, row) from the top left."""

from dataclasses import dataclass, field
from functools import cache

from rogue_bot.domain.layout import STANDARD, Layout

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


@dataclass(frozen=True)
class MineReading:
    board: Board
    picks: int
    footer: str
    layout: Layout

    def plan(self, choose):
        view = self.layout.mark({"screen": "miner", "picks": self.picks})
        if self.picks == 0 and self.footer == "leave":
            return {**view, "leave": True}
        # A revisit grants nine more picks. During a reveal the totals disagree.
        if "tap tiles" not in self.footer or (self.picks + len(self.board.revealed)) % 9:
            return view
        cell = choose(self.board, self.picks)
        return {**view, "cell": list(cell)} if cell else view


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


def treasure_complete(board, cell):
    color = board.revealed.get(tuple(cell))
    if color not in SHAPES:
        return False
    width, height = SHAPES[color]
    return list(board.revealed.values()).count(color) == width * height


def center(cell, layout=STANDARD):
    x, y = cell
    return round(39.5 + 39.8 * x), round(316.5 + 39.8 * y) - layout.center
