"""Local launcher. No phone input until the user starts a series."""

import argparse
import os
import sys
import webbrowser
from pathlib import Path

from rogue_bot.adapters.vision import ocr as vision
from rogue_bot.bootstrap.config import series_root


def configure_windows():
    if os.name != "nt":
        return
    frozen = getattr(sys, "frozen", False)
    if frozen:
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    configure_windows()
    import uvicorn

    from rogue_bot.interfaces.dashboard import create_app, index

    app = create_app()

    if args.self_test:
        import av

        av.CodecContext.create("h264", "r")
        if not Path(index().path).is_file():
            raise FileNotFoundError("index.html")
        from rogue_bot.application.skills import policy

        if not policy().skills:
            raise RuntimeError("Missing skill catalog")
        assets = Path(index().path).parent / "static"
        for name in (
            "panel.js",
            "common.js",
            "analytics.js",
            "video.js",
            "setup.js",
            "panel.css",
        ):
            if not (assets / name).is_file():
                raise FileNotFoundError(name)
        from rogue_bot.bootstrap.portable import is_portable, prepare_tools
        from rogue_bot.bootstrap.preflight import check_ocr
        from rogue_bot.bootstrap.wizard import check_cli

        if is_portable():
            prepare_tools(codex=True)
            check_ocr()
            if vision.ocr_engine() is None:
                raise RuntimeError("Native Tesseract unavailable")
            check_cli()
            import cv2
            import numpy as np

            sample = np.full((120, 600, 3), 255, np.uint8)
            cv2.putText(sample, "START", (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 5)
            if vision.read(sample, (0, 0, 150, 30), 0).strip() != "START":
                raise RuntimeError("English OCR failed")
        print("Rogue Bot OK")
        return
    url = "http://127.0.0.1:8765"
    print("Rogue Bot", url, flush=True)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=8765,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    if not args.no_browser:
        import time
        from threading import Thread

        def open_panel():
            while not server.started and not server.should_exit:
                time.sleep(0.1)
            if server.started:
                webbrowser.open(url)

        Thread(target=open_panel, daemon=True).start()
    server.run()


def main():
    try:
        launch()
    except (Exception, SystemExit) as exc:
        if not isinstance(exc, SystemExit) or exc.code:
            from rogue_bot.application.session import log_failure

            log_failure(series_root(), "launcher", exc)
        raise
