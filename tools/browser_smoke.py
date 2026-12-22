"""Run a real loopback panel with an isolated fake device, no Android input."""

import os
import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

import numpy as np
import uvicorn
from playwright.sync_api import expect, sync_playwright

from rogue_bot.application.controller import Controller
from rogue_bot.bootstrap.wizard import Wizard
from rogue_bot.interfaces.dashboard import create_app


def smoke():
    with TemporaryDirectory() as temp, socket.socket() as sock:
        root = Path(temp)
        control = Controller(root / "series")
        control.wizard = Wizard(root)
        control.wizard.state = dict(ocr=True, adb=True, device=True)
        control.wizard.begin = Mock()
        phone = Mock()
        phone.frame.return_value = np.zeros((2772, 1272, 3), np.uint8)
        phone.wait_for_update.side_effect = lambda *args: time.sleep(0.1)
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(control), log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        with (
            patch("rogue_bot.application.controller.Phone", return_value=phone),
            patch("rogue_bot.application.controller.check_components"),
            patch("rogue_bot.application.controller.check_phone"),
            patch(
                "rogue_bot.application.session.entry_screen", return_value={"screen": "wait"}
            ),
            patch("rogue_bot.application.session.data_dir", return_value=root),
            patch("rogue_bot.bootstrap.config.data_dir", return_value=root),
            sync_playwright() as pw,
        ):
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                browser = pw.chromium.launch(
                    executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
                )
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url)
                expect(page.locator("#wizard")).to_be_visible()
                expect(page.locator("#finish")).to_be_enabled()
                page.locator("#finish").click()
                expect(page.locator("#game")).to_be_visible()
                expect(page.locator("#localOnly")).to_be_checked()
                page.locator("#runs").fill("3")
                page.locator("#join").check()
                expect(page.locator("#total")).to_have_text("30 энергии")
                expect(page.locator("#start")).to_have_text("Подключиться к забегу")
                page.locator("#join").uncheck()
                expect(page.locator("#total")).to_have_text("45 энергии")
                page.locator("#start").click()
                expect(page.locator("#pause")).to_be_enabled()
                page.locator("#pause").click()
                expect(page.locator("#status")).to_have_text("Пауза")
                page.locator("#pause").click()
                expect(page.locator("#pause")).to_have_text("Пауза")
                page.locator("#stop").click()
                expect(page.locator("#start")).to_be_visible()
                phone.tap.assert_not_called()
                assert not errors, errors
                browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=8)
    print("Browser smoke OK")


if __name__ == "__main__":
    smoke()
