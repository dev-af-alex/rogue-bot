import numpy as np

from rogue_bot.domain.miner import GRID, SHAPES, VALUES, Board, candidates, cell_mask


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
