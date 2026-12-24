import cv2
import numpy as np

from rogue_bot.domain.layout import STANDARD
from rogue_bot.domain.miner import DIRECTIONS, GRID, Board, center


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


def looks_like_board(frame, layout=STANDARD):
    # A previous visit may already have uncovered some of the board.
    dy = layout.center * 4
    b, g, r = cv2.split(frame[1192 - dy : 2296 - dy : 32, 80:1192:32])
    if ((r > 140) & (r > g) & (g > b) & (b > 45) & (b < 145)).mean() > 0.5:
        return True
    # After several visits the fixed borders around the picks and remaining
    # treasure count survive even when almost all the dirt is gone.
    corners = frame[np.ix_([263 * 4 - dy, 590 * 4 - dy], [26 * 4, 292 * 4])]
    return bool(np.max(abs(corners.astype(int) - [55, 64, 91])) < 10)


def scan(frame, layout=STANDARD):
    small = cv2.resize(frame, (318, 693), interpolation=cv2.INTER_AREA)
    dy = layout.center
    picks = sum(
        small[265 - dy : 285 - dy, x - 10 : x + 10].mean() > 63 for x in range(43, 289, 29)
    )
    board = Board({})
    for cell in GRID:
        x, y = center(cell, layout)
        patch = small[y - 18 : y + 18, x - 18 : x + 18]
        color = tile(patch)
        if color == "covered":
            continue
        board.revealed[cell] = color
        if color in {"yellow", "blue", "green", "purple"}:
            light = patch.max(axis=2)
            sides = (light[:, :4], light[:, -4:], light[:4], light[-4:])
            board.edges[cell] = frozenset(
                d for d, side in zip(DIRECTIONS, sides, strict=True) if side.mean() > 145
            )
    return board, int(picks)
