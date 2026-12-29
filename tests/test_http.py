"""Loopback HTTP contract using in-process ASGI and isolated data."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from rogue_bot.application.controller import Controller
from rogue_bot.interfaces.dashboard import create_app


class PanelTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.controller = Controller(folder / "series")
        self.enterContext(patch("rogue_bot.bootstrap.config.data_dir", return_value=folder))
        self.app = create_app(self.controller)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://localhost:8765",
            )
        )

    async def test_two_clients_recover_same_history_after_missed_refresh(self):
        import sqlite3
        from contextlib import closing

        from rogue_bot.adapters.storage import journal

        folder = self.controller.folder = self.controller.root / "one"
        folder.mkdir(parents=True)
        other = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://localhost:8765"
            )
        )
        with closing(journal.open_journal(folder / "run.db")) as db:
            journal.bind_series(db, "adventure", 82, 1)
            journal.launch(db, 1, False)
            self.assertEqual((await self.client.get("/state")).json()["history"], [])
            with db:
                db.executemany(
                    "INSERT INTO log VALUES (0,?,?,'stat',0)",
                    ((f"{i}.png", '{"stat":"' + str(i) + '"}') for i in range(205)),
                )
            first = (await self.client.get("/state")).json()
            with patch(
                "rogue_bot.interfaces.dashboard.recent",
                side_effect=sqlite3.OperationalError("busy"),
            ):
                missing = (await other.get("/state")).json()
                self.assertIsNone(missing["saved"])
                self.assertTrue(missing["error"])
            second = (await other.get("/state")).json()
            self.assertEqual(first, second)
            self.assertEqual(
                [int(row[1]["stat"]) for row in second["history"]], list(range(204, 4, -1))
            )
            self.assertEqual((await other.post("/stop")).status_code, 403)

    async def test_defaults_and_assets(self):
        for url in (
            "/",
            "/static/panel.js",
            "/static/launch.js",
            "/static/monitor.js",
            "/static/device.js",
            "/static/i18n.js",
            "/static/video.js",
            "/static/manual.js",
            "/static/history.js",
            "/static/panel.css",
            "/setup",
            "/state",
            "/analytics",
        ):
            response = await self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        defaults = (await self.client.get("/defaults")).json()
        self.assertNotIn("codex_model", defaults)
        self.assertNotIn("local_only", defaults)

    async def test_locales_and_defaults(self):
        catalogs = (await self.client.get("/locales")).json()
        self.assertEqual(catalogs["en"]["locale"]["name"], "English")
        self.assertEqual(catalogs["ru"]["locale"]["name"], "Русский")
        with patch.dict("os.environ", ROGUE_LANGUAGE="ru"):
            self.assertEqual((await self.client.get("/defaults")).json()["language"], "ru")

    async def test_state_error_keeps_parameters(self):
        from rogue_bot.bootstrap.messages import Message

        self.controller.error = Message("chapter_unavailable", level=82).payload()
        state = (await self.client.get("/state")).json()
        self.assertEqual(
            state["error"], {"key": "errors.chapter_unavailable", "params": {"level": 82}}
        )

    async def test_origin_errors_and_conflicting_commands(self):
        headers = {"origin": "http://localhost:8765"}
        self.assertEqual((await self.client.post("/stop")).status_code, 403)
        conflict = await self.client.post("/pause/true", headers=headers)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["key"], "errors.no_active")
        response = await self.client.post(
            "/start", json={"mode": "elite", "runs": 1000}, headers=headers
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(self.controller.active)
        self.assertFalse(self.controller.root.exists())

    async def test_manual_endpoints_require_local_origin_and_active_view(self):
        headers = {"x-rogue-view": "expired"}
        gesture = {"frame": 1, "start": {"x": 40, "y": 123}}
        for path in ("/manual/true", "/gesture"):
            result = await self.client.post(path, headers=headers, json=gesture)
            self.assertEqual(result.status_code, 403)
            result = await self.client.post(
                path, headers=headers | {"origin": "http://localhost:8765"}, json=gesture
            )
            self.assertEqual(result.status_code, 409)
        gesture["start"]["y"] = 2772
        response = await self.client.post(
            "/gesture", headers=headers | {"origin": "http://localhost:8765"}, json=gesture
        )
        self.assertEqual(response.status_code, 422)

    async def test_device_commands_require_dedicated_panel_and_origin(self):
        headers = {"origin": "http://localhost:8765"}
        self.assertEqual((await self.client.get("/device")).status_code, 404)
        self.assertEqual(
            (await self.client.post("/device/start", headers=headers)).status_code, 409
        )
        self.assertEqual(
            (
                await self.client.post(
                    "/start?shutdown=true", json={"mode": "adventure"}, headers=headers
                )
            ).status_code,
            409,
        )
        with patch.object(self.controller, "device") as device:
            device.snapshot.return_value = {"state": "game", "owned": True}
            self.assertEqual(
                (await self.client.get("/device?details=true")).json()["state"], "game"
            )
            device.snapshot.assert_called_once_with(True)
            for op in ("start", "restart", "stop"):
                self.assertEqual((await self.client.post("/device/" + op)).status_code, 403)
            self.assertEqual(
                (await self.client.post("/device/wipe", headers=headers)).status_code, 422
            )
            with patch("rogue_bot.application.controller.Thread"):
                self.assertEqual(
                    (await self.client.post("/device/start", headers=headers)).status_code, 200
                )
                self.assertEqual(
                    (await self.client.post("/device/stop", headers=headers)).status_code, 409
                )
                self.assertEqual(
                    (
                        await self.client.post(
                            "/start", json={"mode": "adventure"}, headers=headers
                        )
                    ).status_code,
                    409,
                )
