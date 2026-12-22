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
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(self.controller)),
                base_url="http://localhost:8765",
            )
        )

    async def test_defaults_and_assets(self):
        for url in (
            "/",
            "/static/panel.js",
            "/static/video.js",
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

    async def test_origin_errors_and_conflicting_commands(self):
        headers = {"origin": "http://localhost:8765"}
        self.assertEqual((await self.client.post("/stop")).status_code, 403)
        self.assertEqual(
            (await self.client.post("/pause/true", headers=headers)).status_code, 409
        )
        response = await self.client.post(
            "/start", json={"mode": "elite", "runs": 1000}, headers=headers
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(self.controller.active)
        self.assertFalse(self.controller.root.exists())
