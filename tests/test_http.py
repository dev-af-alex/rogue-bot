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
        self.addCleanup(self.app.state.analytics.close)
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

    async def test_build_snapshot_and_exclusive_refresh(self):
        from threading import Event

        from rogue_bot.domain.build import BASE, FINAL, reading

        controller = self.controller
        headers = {"origin": "http://localhost:8765"}
        self.assertIsNone((await self.client.get("/build")).json())
        self.assertEqual((await self.client.post("/build")).status_code, 403)
        rows = [reading(name, "1m") for name in BASE + FINAL]
        started = Event()

        def wait(phone, cancel):
            started.set()
            cancel.wait(5)
            return rows

        with (
            patch("rogue_bot.application.controller.Phone") as device,
            patch(
                "rogue_bot.application.controller.data_dir", return_value=controller.root.parent
            ),
            patch("rogue_bot.application.controller.scan", side_effect=wait) as scan,
        ):
            device.return_value.serial = "sim"
            self.assertEqual(
                (await self.client.post("/build", headers=headers)).status_code, 200
            )
            self.assertTrue(started.wait(2))
            self.assertEqual((await self.client.get("/state")).json()["device_action"], "stats")
            self.assertEqual(
                (await self.client.post("/build", headers=headers)).status_code, 409
            )
            result = await self.client.post("/start", headers=headers, json={"mode": "elite"})
            self.assertEqual(result.status_code, 409)
            await self.client.post("/build/cancel", headers=headers)
            assert controller.thread
            controller.thread.join(2)
            self.assertIsNone((await self.client.get("/build")).json())
            scan.side_effect = None
            scan.return_value = rows
            await self.client.post("/build", headers=headers)
            assert controller.thread
            controller.thread.join(2)
            snapshot = (await self.client.get("/build")).json()
            self.assertEqual(snapshot["serial"], "sim")
            self.assertEqual(snapshot["hit"], 500000)
            self.assertIn("Shuriken Crit Rate", snapshot["unobserved"])
            self.assertNotIn("Final ATK", snapshot["unobserved"])
            self.assertIsNone(controller.folder)

    async def test_inventory_is_exclusive_cancellable_and_independent_of_stats(self):
        from threading import Event

        from tests.test_inventory import example

        headers = {"origin": "http://localhost:8765"}
        self.assertIsNone((await self.client.get("/inventory")).json())
        self.assertEqual((await self.client.post("/inventory")).status_code, 403)
        started = Event()
        result = example()

        def wait(phone, cancel, progress):
            progress()
            started.set()
            cancel.wait(5)
            return result

        controller = self.controller
        with (
            patch("rogue_bot.application.controller.Phone") as device,
            patch(
                "rogue_bot.application.controller.data_dir", return_value=controller.root.parent
            ),
            patch("rogue_bot.application.controller.scan_inventory", side_effect=wait) as scan,
        ):
            device.return_value.serial = "sim"
            self.assertEqual(
                (await self.client.post("/inventory", headers=headers)).status_code, 200
            )
            self.assertTrue(started.wait(2))
            state = (await self.client.get("/state")).json()
            self.assertEqual(
                (state["device_action"], state["inventory_count"]), ("inventory", 1)
            )
            self.assertEqual(
                (await self.client.post("/build", headers=headers)).status_code, 409
            )
            await self.client.post("/build/cancel", headers=headers)
            assert controller.thread
            controller.thread.join(2)
            self.assertIsNone((await self.client.get("/inventory")).json())
            scan.side_effect = None
            scan.return_value = result
            await self.client.post("/inventory", headers=headers)
            assert controller.thread
            controller.thread.join(2)
            inventory = (await self.client.get("/inventory")).json()
            self.assertEqual(inventory["serial"], "sim")
            self.assertEqual(len(inventory["items"]), 8)
            self.assertIsNone((await self.client.get("/build")).json())

    async def test_planner_preview_history_and_invalid_input(self):
        from tests.test_planner import hq_export, planner_export

        headers = {"origin": "http://localhost:8765"}
        url = "/planner/import"
        data = hq_export()
        data["sections"]["account"] = {"unrelated": "do-not-keep"}
        self.assertEqual((await self.client.post(url, json=data)).status_code, 403)
        self.assertEqual(
            (await self.client.post(url, headers=headers, content=b"{}")).status_code, 415
        )
        preview = await self.client.post(url, headers=headers, json=data)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["source"], "hq")
        self.assertNotIn("do-not-keep", preview.text)
        self.assertIsNone((await self.client.get("/planner")).json())
        saved = await self.client.post(url + "?save=true", headers=headers, json=data)
        self.assertEqual((await self.client.get("/planner")).json(), saved.json())
        self.assertIn("observed_at", saved.json())
        self.assertNotIn(b"do-not-keep", self.controller.builds.path.read_bytes())
        self.assertIsNone((await self.client.get("/inventory")).json())
        self.assertIsNone((await self.client.get("/build")).json())
        for bad in [
            {"version": 1, "format": "oops"},
            [],
            None,
            {"format": "rogue-legend-planner-build", "version": 1},
        ]:
            response = await self.client.post(
                url + "?save=true",
                headers={**headers, "content-type": "application/json"},
                json=bad,
            )
            self.assertEqual(response.status_code, 422)
        self.assertEqual((await self.client.get("/planner")).json(), saved.json())
        response = await self.client.post(
            url + "?save=true", headers=headers, json=planner_export()
        )
        self.assertEqual(response.json()["source"], "planner")
        self.assertEqual(
            (await self.client.get("/planner?source=hq&uid=sim")).json(), saved.json()
        )
        self.assertIsNone((await self.client.get("/planner?uid=other")).json())

    async def test_events_reject_foreign_origin(self):
        response = await self.client.get("/events", headers={"Origin": "http://example.org"})
        self.assertEqual(response.status_code, 403)

    async def test_state_stream_reconnect_and_history_window(self):
        import asyncio
        import json
        from contextlib import aclosing, closing

        from rogue_bot.adapters.storage import journal
        from rogue_bot.interfaces.dashboard import recent

        feed = self.app.state.feed
        first = await self.enterAsyncContext(aclosing(feed.stream()))
        second = await self.enterAsyncContext(aclosing(feed.stream()))

        async def receive(stream):
            event = await asyncio.wait_for(anext(stream), timeout=2)
            header, data = event.strip().split("\n")
            return int(header.removeprefix("id: ")), json.loads(data.removeprefix("data: "))

        folder = self.controller.folder = self.controller.root / "one"
        folder.mkdir(parents=True)
        with closing(journal.open_journal(folder / "run.db")) as db:
            journal.bind_series(db, "adventure", 82, 1)
            journal.launch(db, 1, False)
            with db:
                db.execute("INSERT INTO log VALUES (0,'home.png','{}','home',0)")
            with patch("rogue_bot.interfaces.dashboard.recent", wraps=recent) as load:
                version, state = await receive(first)
                self.assertEqual(await receive(second), (version, state))
                self.assertEqual(load.call_count, 1)
                self.assertEqual(state["cursor"], 1)
                self.assertTrue(state["saved"]["local_only"])
                self.assertEqual(state["history"][0][2], "home")
                (folder / "pause").touch()
                feed.next_sample = 0
                newer, paused = await receive(first)
                self.assertGreater(newer, version)
                self.assertTrue(paused["paused"])
                self.assertNotIn("history", paused)
                self.assertEqual(load.call_count, 1)
            journal.begin_input(db, "pending.png", "camp")
            feed.next_sample = feed.cache.expires = 0
            _, pending = await receive(first)
            self.assertIsNone(pending["saved"])
            with db:
                db.executemany(
                    "INSERT INTO log VALUES (0,?,?,'stat',0)",
                    ((f"{i}.png", json.dumps({"stat": i})) for i in range(205)),
                )
            feed.next_sample = 0
            current = await receive(first)
            self.assertEqual(len(current[1]["history"]), 200)
            self.assertEqual(current[1]["history"][0][1]["stat"], 204)
            self.assertEqual(await receive(second), current)
            async with aclosing(feed.stream()) as reconnected:
                self.assertEqual(await receive(reconnected), current)

        other = self.controller.folder = self.controller.root / "other"
        other.mkdir()
        with closing(journal.open_journal(other / "run.db")) as db:
            with db:
                db.execute(
                    "INSERT INTO log VALUES (0,'grade.png',?,NULL,0)", ('{"grade":"Perfect"}',)
                )
            feed.next_sample = 0
            _, switched = await receive(first)
            self.assertEqual(switched["run"], "other")
            self.assertEqual(switched["history"][0][1], {"grade": "Perfect"})

    async def test_feed_extends_previous_history_and_resets_after_truncation(self):
        import json
        from contextlib import closing

        from rogue_bot.adapters.storage import journal

        folder = self.controller.folder = self.controller.root / "current"
        folder.mkdir(parents=True)
        feed = self.app.state.feed

        async def sample():
            feed.next_sample = feed.cache.expires = 0
            return (await feed.sample())[1]

        with closing(journal.open_journal(folder / "run.db")) as db:
            journal.bind_series(db, "adventure", 82, 1)
            journal.launch(db, 1, False)
            with db:
                db.execute("INSERT INTO log VALUES (0,'start.png','{}','home',0)")
            before = await sample()
            with db:
                db.execute("INSERT INTO log VALUES (1,'won.png','{}','victory',0)")
            with patch(
                "rogue_bot.adapters.storage.history.json.loads", wraps=json.loads
            ) as parse:
                after = await sample()
                self.assertEqual(parse.call_count, 1)
            self.assertEqual(after["stats"]["starts"], 1)
            self.assertEqual(after["stats"]["wins"], 1)
            self.assertEqual(len(before["history"]), 1)
            self.assertEqual(len(after["history"]), 2)
            with db:
                db.execute("DELETE FROM log")
                db.execute("INSERT INTO log VALUES (2,'new.png','{}','join',0)")
            replaced = await sample()
            self.assertEqual(replaced["cursor"], 1)
            self.assertEqual(replaced["stats"]["wins"], 0)
            self.assertEqual(replaced["history"][0][2], "join")

    async def test_stream_heartbeat_and_no_timer_only_updates(self):
        from contextlib import aclosing

        from rogue_bot.interfaces.events import StateFeed

        elapsed = 0

        def snapshot(cache):
            return dict(run="a", history=[], progress=dict(state="wait", elapsed=elapsed))

        feed = StateFeed(snapshot)
        with patch("rogue_bot.interfaces.events.HEARTBEAT_SECONDS", 0):
            async with aclosing(feed.stream()) as stream:
                self.assertIn("id: 1", await anext(stream))
                elapsed = 1
                feed.next_sample = 0
                self.assertIn("event: ping", await anext(stream))
                self.assertEqual(feed.version, 1)

    async def test_analytics_uses_separate_process_and_closes_it_with_the_panel(self):
        import os

        from rogue_bot.application import analytics

        async with self.app.router.lifespan_context(self.app):
            with patch.object(analytics, "read_attempts", side_effect=AssertionError("inline")):
                first = await self.client.get("/analytics")
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.json()["attempts"], [])
                worker = self.app.state.analytics.pool
                self.assertNotEqual(worker.submit(os.getpid).result(timeout=5), os.getpid())
                second = await self.client.get("/analytics?run=chapter:Adventure")
                self.assertEqual(second.json(), first.json())
                self.assertIs(worker, self.app.state.analytics.pool)
        self.assertIsNone(self.app.state.analytics.pool)

    async def test_analytics_snapshot_changes_once_per_result(self):
        from contextlib import closing

        from rogue_bot.adapters.storage import journal

        folder = self.controller.folder = self.controller.root / "one"
        folder.mkdir(parents=True)
        with closing(journal.open_journal(folder / "run.db")) as db:
            journal.bind_series(db, "adventure", 82, 2)
            journal.launch(db, 2, False)
            db.executescript("""
                INSERT INTO log VALUES (1,'a','{"chapter":"A"}','home',0);
                INSERT INTO timing VALUES ('a',1,'initial',1,0,0,0,1);
            """)
            first = await self.client.get("/analytics?views=true")
            self.assertEqual(first.json()[""]["finished"], 0)
            pool = self.app.state.analytics.pool
            with patch.object(pool, "submit", wraps=pool.submit) as submit:
                db.executescript("""
                    INSERT INTO log VALUES (2,'b','{}',NULL,0);
                    INSERT INTO timing VALUES ('b',1,'playing',1,0,0,0,1);
                """)
                unchanged = await self.client.get("/analytics?views=true")
                self.assertEqual(unchanged.content, first.content)
                submit.assert_not_called()
                db.executescript("""
                    INSERT INTO log VALUES (3,'c','{}','victory',0);
                    INSERT INTO timing VALUES ('c',1,'playing',1,0,0,0,1);
                """)
                results = await self.client.get("/analytics?views=true")
                self.assertEqual(results.json()[""]["finished"], 1)
                for key in ("one", "chapter:Adventure · A", ""):
                    single = await self.client.get("/analytics", params={"run": key})
                    self.assertEqual(single.json(), results.json()[key])
                    self.assertEqual(
                        single.headers["X-Analytics-Updated"],
                        results.headers["X-Analytics-Updated"],
                    )
                submit.assert_called_once()

    async def test_defaults_and_assets(self):
        for url in (
            "/",
            "/static/panel.js",
            "/static/analytics.js",
            "/static/setup.js",
            "/static/events.js",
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

    async def test_only_local_dashboard_and_one_viewer(self):
        from rogue_bot.interfaces.live import viewer

        with patch("rogue_bot.interfaces.dashboard.live.response") as response:
            foreign = await self.client.post("/live", headers={"origin": "https://example.com"})
            self.assertEqual(foreign.status_code, 403)
            async with viewer:
                busy = await self.client.post(
                    "/live", headers={"origin": "http://localhost:8765"}
                )
            self.assertEqual(busy.status_code, 409)
            response.assert_not_called()

    async def test_only_same_origin_can_launch_login(self):
        from unittest.mock import Mock

        wizard = self.controller.wizard = Mock()
        wizard.snapshot.return_value = {"busy": True}
        for origin in ("", "https://example.org"):
            response = await self.client.post("/setup/login", headers={"origin": origin})
            self.assertEqual(response.status_code, 403)
        wizard.begin.assert_not_called()
        result = await self.client.post(
            "/setup/login", headers={"origin": "http://localhost:8765"}
        )
        self.assertEqual(result.status_code, 200)
        wizard.begin.assert_called_once_with("login")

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
            identity = (await self.client.get("/device?details=true")).json()
            self.assertEqual(identity["state"], "game")
            self.assertEqual(identity["name"], "RogueLegend37")
            self.assertEqual(identity["serial"], "emulator-5554")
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
