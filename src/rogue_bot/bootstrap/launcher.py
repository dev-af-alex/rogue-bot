"""Local launcher. No phone input until the user starts a series."""

import argparse
import sys
import webbrowser
from pathlib import Path

from rogue_bot.bootstrap.config import is_portable, series_root


def launch():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if sys.platform == "win32" and is_portable():
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)

    import uvicorn

    from rogue_bot.interfaces.dashboard import create_app, index

    app = create_app()

    if args.self_test:
        from rogue_bot.bootstrap.self_test import check_installation

        check_installation(Path(index().path).parents[1])
        print("Rogue Bot OK")
        return
    if sys.platform == "win32":
        from rogue_bot.adapters.device.windows import request_high_qos

        request_high_qos()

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
