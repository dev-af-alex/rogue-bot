"""Local launcher. No phone input until the user starts a series."""

import argparse
import os
import sys
import webbrowser
from pathlib import Path

import vision


def configure_windows():
    if os.name != "nt":
        return
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable if frozen else __file__).resolve().parent
    if frozen:
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    platform_tools = root / "platform-tools"
    if (platform_tools / "adb.exe").is_file():
        os.environ["PATH"] = (
            str(platform_tools) + os.pathsep + os.environ.get("PATH", "")
        )
    for parent in (root, Path(os.environ.get("ProgramFiles", r"C:\Program Files"))):
        exe = parent / "Tesseract-OCR" / "tesseract.exe"
        if exe.is_file():
            vision.OCR = str(exe)
            vision.ENV["TESSDATA_PREFIX"] = str(exe.parent / "tessdata")
            break
    data = Path(os.environ["LOCALAPPDATA"]) / "RogueBot"
    data.mkdir(parents=True, exist_ok=True)
    os.chdir(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    configure_windows()
    import uvicorn

    from dashboard import app, index

    if args.self_test:
        import av

        av.CodecContext.create("h264", "r")
        if not Path(index().path).is_file():
            raise FileNotFoundError("index.html")
        from portable import is_portable, prepare_tools
        from preflight import check_ocr
        from wizard import check_cli

        if is_portable():
            prepare_tools()
            check_ocr()
            if vision.ocr_engine() is None:
                raise RuntimeError("Native Tesseract unavailable")
            check_cli()
            import cv2
            import numpy as np

            sample = np.full((120, 600, 3), 255, np.uint8)
            cv2.putText(
                sample, "START", (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 0, 0), 5
            )
            if vision.read(sample, (0, 0, 150, 30), 0).strip() != "START":
                raise RuntimeError("English OCR failed")
        print("Rogue Bot OK")
        return
    url = "http://127.0.0.1:8765"
    print("Rogue Bot", url, flush=True)
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=8765, access_log=False,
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


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as exc:
        if not isinstance(exc, SystemExit) or exc.code:
            from bot import log_failure

            log_failure(Path("runs"), "launcher", exc)
        raise
