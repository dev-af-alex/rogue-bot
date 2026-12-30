"""A rewarded video must report success and show an unambiguous corner X."""

import cv2
import numpy as np

from rogue_bot.adapters.vision.ocr import crop, read


def close_button(frame):
    corners = crop(frame, (0, 8, 318, 90))
    white = cv2.inRange(corners, (210, 210, 210), (255, 255, 255))
    candidates = []
    for contour in cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (32 <= w <= 84 and abs(w - h) <= 5):
            continue
        cx, cy = round((x + w / 2) / 4), 8 + round((y + h / 2) / 4)
        if not (10 <= cx <= 44 or 274 <= cx <= 308):
            continue
        shape = cv2.resize(white[y : y + h, x : x + w], (21, 21), interpolation=cv2.INTER_AREA)
        if is_cross(shape):
            candidates.append((cx, cy))
    if len(candidates) != 1:
        return None
    x, y = candidates[0]
    for left, right in ((44, 274), (5, 265) if x > 159 else (53, 313)):
        if read(frame, (left, max(0, y - 13), right, y + 13)).casefold() in {
            "reward granted",
            "reward earned",
        }:
            return dict(screen="ad_complete", x=x, y=y)


def is_cross(shape):
    rows, cols = np.indices(shape.shape)
    distance = np.minimum(abs(rows - cols), abs(rows + cols - 20))
    return (shape[distance == 0] > 160).mean() > 0.9 and (
        shape[distance > 4] > 100
    ).mean() < 0.04
