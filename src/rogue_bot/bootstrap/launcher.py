"""Local launcher. No phone input until the user starts a series."""

import argparse
import webbrowser
from pathlib import Path

from rogue_bot.adapters.vision import ocr
from rogue_bot.bootstrap.config import is_portable, series_root


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if is_portable():
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)

    import uvicorn

    from rogue_bot.interfaces.dashboard import create_app, index

    app = create_app()

    if args.self_test:
        import av

        from rogue_bot.adapters.device.emulator import ImageFormat
        from rogue_bot.interfaces.live import encoder

        # Exercise the frozen protobuf runtime and H.264 encoder without a device.
        request = ImageFormat(format=ImageFormat.RGB888)
        if ImageFormat.FromString(request.SerializeToString()) != request:
            raise RuntimeError("Invalid emulator capture schema")
        encoder("libx264")
        av.CodecContext.create("h264", "r")
        if not Path(index().path).is_file():
            raise FileNotFoundError("index.html")
        from rogue_bot.application.skills import policy

        if not policy().skills:
            raise RuntimeError("Missing skill catalog")
        from rogue_bot.bootstrap.messages import CATALOGS

        if not {"en", "ru"} <= CATALOGS.keys():
            raise RuntimeError("Missing dashboard translations")
        assets = Path(index().path).parent / "static"
        for name in (
            "panel.js",
            "launch.js",
            "monitor.js",
            "device.js",
            "i18n.js",
            "analytics.js",
            "video.js",
            "manual.js",
            "history.js",
            "setup.js",
            "panel.css",
        ):
            if not (assets / name).is_file():
                raise FileNotFoundError(name)
        from rogue_bot.bootstrap.portable import prepare_tools
        from rogue_bot.bootstrap.preflight import check_ocr
        from rogue_bot.bootstrap.wizard import check_cli

        if is_portable():
            prepare_tools(codex=True)
            check_ocr()
            if ocr.ocr_engine() is None:
                raise RuntimeError("Native Tesseract unavailable")
            check_cli()
            import cv2
            import numpy as np

            sample = np.full((120, 600, 3), 255, np.uint8)
            cv2.putText(sample, "START", (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 5)
            if ocr.read(sample, (0, 0, 150, 30), 0).strip() != "START":
                raise RuntimeError("English OCR failed")
        print("Rogue Bot OK")
        return
    url = f"http://127.0.0.1:{args.port}"
    print("Rogue Bot", url, flush=True)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=args.port,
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
    from multiprocessing import freeze_support

    freeze_support()
    try:
        launch()
    except (Exception, SystemExit) as exc:
        if not isinstance(exc, SystemExit) or exc.code:
            from rogue_bot.application.session import log_failure

            log_failure(series_root(), "launcher", exc)
        raise


if __name__ == "__main__":
    main()
