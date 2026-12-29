"""Shared pixel probes and the recording-scale OCR retry."""

import cv2
import numpy as np


def resample(frame):
    reduced = cv2.resize(frame, (636, 1386), interpolation=cv2.INTER_AREA)
    return cv2.resize(reduced, (1272, 2772))


def near(frame, x, y, bgr):
    return np.max(np.abs(frame[y * 4, x * 4].astype(int) - bgr)) < 18
