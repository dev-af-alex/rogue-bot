import os
import subprocess
import threading
import time
from pathlib import Path

import cv2

from rogue_bot.adapters.vision.native_ocr import Engine
from rogue_bot.bootstrap.config import defaults, install_dir, is_portable
from rogue_bot.bootstrap.portable import tools_dir

LOCAL = install_dir() / ".ocr/usr"
ENV = dict(os.environ, OMP_THREAD_LIMIT="1")
OCR = "tesseract"
OCR_CWD = None
if is_portable():
    OCR_CWD = tools_dir() / "ocr"
    OCR = str(OCR_CWD / "tesseract.exe")
    ENV["TESSDATA_PREFIX"] = "tessdata"
elif os.name == "nt":
    for parent in (install_dir(), Path(os.environ.get("ProgramFiles", r"C:\Program Files"))):
        exe = parent / "Tesseract-OCR/tesseract.exe"
        if exe.is_file():
            OCR = str(exe)
            ENV["TESSDATA_PREFIX"] = str(exe.parent / "tessdata")
            break
elif LOCAL.exists():
    OCR = str(LOCAL / "bin/tesseract")
    ENV.update(
        LD_LIBRARY_PATH=str(LOCAL / "lib/x86_64-linux-gnu"),
        TESSDATA_PREFIX=str(LOCAL / "share/tesseract-ocr/5/tessdata"),
    )


def crop(frame, rect):
    x, y, right, bottom = rect
    return frame[y * 4 : bottom * 4, x * 4 : right * 4]


_worker = threading.local()


def reset_ocr_stats():
    _worker.stats = dict(calls=0, hits=0, seconds=0.0)


def ocr_stats():
    if not hasattr(_worker, "stats"):
        reset_ocr_stats()
    return _worker.stats


def read(frame, rect, threshold=180, green=False, *, multiline=False):
    started = time.perf_counter()
    stats = ocr_stats()
    stats["calls"] += 1
    try:
        return _read(frame, rect, threshold, green, multiline)
    finally:
        stats["seconds"] += time.perf_counter() - started


def ocr_engine():
    if not hasattr(_worker, "engine"):
        backend = defaults().ocr
        if backend not in ("auto", "native", "cli"):
            raise ValueError("ROGUE_OCR must be auto, native or cli")
        engine = None
        if backend != "cli":
            data = ENV.get("TESSDATA_PREFIX")
            if data and OCR_CWD:
                data = Path(OCR_CWD) / data
            try:
                engine = Engine(LOCAL, OCR, data)
            except OSError, AttributeError, RuntimeError:
                if backend == "native":
                    raise
        _worker.engine = engine
        _worker.read_mask = engine.read if engine is not None else cli_read
    return _worker.engine


def white_text(region, threshold):
    return cv2.inRange(region, (threshold + 1,) * 3, (255,) * 3)


def _read(frame, rect, threshold, green, multiline):
    region = crop(frame, rect)
    if green:
        mask = region[:, :, 1]
        if threshold:
            _, mask = cv2.threshold(mask, threshold, 255, cv2.THRESH_BINARY_INV)
    elif threshold:
        # A pixel is dark in the mask only if all channels strictly exceed t.
        mask = cv2.bitwise_not(white_text(region, threshold))
    else:
        mask = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    # Cache only captions and names. Balances, prices and confirmations
    # always go through recognition, even if the previous pixels match.
    if rect not in CACHEABLE or mask.nbytes > 96000:
        return recognize_mask(mask, multiline)
    if not hasattr(_worker, "cache"):
        _worker.cache = {}
    cache = _worker.cache
    key = (rect, mask.shape, threshold, green, multiline, mask.tobytes())
    if key in cache:
        ocr_stats()["hits"] += 1
        return cache[key]
    result = recognize_mask(mask, multiline)
    if len(cache) >= 128:
        del cache[next(iter(cache))]
    cache[key] = result
    return result


CACHEABLE = {
    # Fishing Event title in both layouts. The bait balance is read separately.
    (2, 45, 113, 70),
    (2, 10, 113, 35),
    (40, 640, 123, 670),
    (150, 632, 238, 657),
    (70, 197, 245, 232),
    (76, 73, 242, 93),
    (76, 38, 242, 58),
    (76, 145, 242, 174),
    (80, 489, 235, 515),
    (52, 91, 266, 126),
    (70, 43, 245, 80),
    (80, 88, 235, 146),
    (40, 56, 279, 90),
    (50, 65, 272, 95),
    (32, 204, 290, 245),
    *((85, y, 290, y + 21) for y in (307, 397, 487)),
    *((89, y, 285, y + 20) for y in (266, 349, 432, 241, 324, 407, 490)),
}


def recognize_mask(mask, multiline):
    if not hasattr(_worker, "read_mask"):
        ocr_engine()
    return _worker.read_mask(mask, 6 if multiline else 7)


def cli_read(mask, psm):
    png = cv2.imencode(".png", mask)[1]
    result = subprocess.run(
        [OCR, "stdin", "stdout", "--psm", str(psm)],
        input=png.tobytes(),
        capture_output=True,
        env=ENV,
        cwd=OCR_CWD,
        timeout=5,
        check=True,
    )
    return result.stdout.decode().strip()
