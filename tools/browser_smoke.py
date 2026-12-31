"""Run a real loopback panel with an isolated fake device, no Android input."""

import json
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
from pydantic import JsonValue

from rogue_bot.application.controller import Controller
from rogue_bot.bootstrap.wizard import Wizard
from rogue_bot.interfaces.dashboard import create_app


def check_language_fallback(browser, url):
    page = browser.new_page(locale="fr-FR")
    page.goto(url)
    expect(page.locator("#finish")).to_have_text("Go to game →")
    expect(page.locator("html")).to_have_attribute("lang", "en")

    def partial_catalog(route):
        catalogs = route.fetch().json()
        del catalogs["ru"]["setup"]["finish"]
        route.fulfill(json=catalogs)

    page.route("**/locales", partial_catalog)
    page.locator("#language").select_option("ru")
    page.reload()
    expect(page.locator("#language")).to_have_value("ru")
    expect(page.locator("#check")).to_have_text("Проверить снова")
    expect(page.locator("#finish")).to_have_text("Go to game →")
    page.close()


def check_fishing_report(browser, url):
    from contextlib import closing

    from rogue_bot.adapters.storage.journal import open_journal
    from rogue_bot.application.analytics import reports

    with TemporaryDirectory() as temp:
        root = Path(temp)
        folder = root / "lake"
        folder.mkdir()
        with closing(open_journal(folder / "run.db")) as db:
            db.executescript("""
                INSERT INTO settings VALUES (1,'fishing',0);
                INSERT INTO log VALUES
                    (1,'a','{"bait":2}','aim',0),
                    (2,'b','{}','cast',0),
                    (3,'c','{"grade":"Good"}',NULL,0),
                    (4,'d','{"fish":"Pike","weight":"4kg"}','caught',0),
                    (5,'e','{}','cast',0),
                    (6,'f','{"grade":"Perfect","reason":"release_rare"}',NULL,0),
                    (7,'g','{}','escaped',0),
                    (8,'h','{"bait":0}','done',0);
                INSERT INTO timing VALUES
                    ('b',1,'aiming',1,0,0,0,1),('c',1,'playing',1,0,0,0,1),
                    ('d',1,'playing',1,0,0,0,1),('e',2,'aiming',1,0,0,0,1),
                    ('f',2,'playing',1,0,0,0,1),('g',2,'playing',1,0,0,0,1);
            """)
        views = reports(root)

    def state(route):
        data = route.fetch().json()
        data.update(run="lake", active=False, stats=dict(mode="fishing", starts=2, finished=2))
        route.fulfill(json=data)

    page = browser.new_page(locale="ru-RU", viewport={"width": 360, "height": 800})
    page.add_init_script("window.EventSource = undefined")
    page.route("**/state", state)
    page.route("**/analytics?*", lambda route: route.fulfill(json=views))
    page.goto(url)
    page.locator("#fishingResults").click()
    expect(page.locator("#scope")).to_have_value("lake")
    expect(page.locator("#catchMetrics")).to_contain_text("4 кг")
    expect(page.locator("#baitBalance")).to_contain_text("2 → 0")
    expect(page.locator("#buildReport")).to_be_hidden()
    expect(page.locator("#castTable tbody tr")).to_have_count(2)
    page.locator("#castFilter").select_option("Good")
    expect(page.locator("#castTable tbody tr")).to_have_count(1)
    expect(page.locator("#castTable")).to_contain_text("Pike")
    page.locator("#language").select_option("en")
    expect(page.locator("#castFilter")).to_have_value("Good")
    page.locator("#castFilter").select_option("released")
    expect(page.locator("#castTable")).to_contain_text("Released")
    page.locator("#fishingReport summary").click()
    expect(page.locator("#speciesTable")).to_contain_text("4 kg")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#scope").select_option("chapter:Fishing Journey")
    expect(page.locator("#castTable tbody tr")).to_have_count(2)
    page.goto(url + "/?report=lake")
    expect(page.locator("#scope")).to_have_value("lake")
    expect(page.locator("#fishingReport")).to_be_visible()
    page.close()


def check_translated_data(browser, url):
    page = browser.new_page(locale="ru-RU", viewport={"width": 360, "height": 800})

    requests = []
    finished = 0

    def analytics(route):
        requests.append(route.request.url)
        data = route.fetch().json()[""]
        data["chapters"] = ["A"]
        data["series"] = ["one"]
        data["skipped"] = 2
        data["stages"]["total"] = dict(total=1.5, count=1, median=1.5, p95=1.5)
        route.fulfill(
            json={
                "": data,
                "chapter:A": dict(data, skipped=3),
                "one": dict(data, skipped=4),
            }
        )

    def state(route):
        data = route.fetch().json()
        data.update(
            run="one",
            stats=dict(starts=1, finished=finished),
            history=[
                ["12:00:00", {"cell": [2, 4]}, "dig"],
                ["12:00:01", {"grade": "Perfect"}, None],
                [
                    "12:00:02",
                    dict(
                        color="green",
                        distance=71,
                        tension=35,
                        floor=34,
                        rarity="Epic",
                        hold_ms=900,
                    ),
                    "reel",
                ],
            ],
            error={"key": "errors.chapter_unavailable", "params": {"level": 82}},
        )
        route.fulfill(json=data)

    page.route("**/analytics?*", analytics)
    page.add_init_script("window.EventSource = undefined")
    page.route("**/state", state)
    with patch.dict(os.environ, ROGUE_LANGUAGE="en"):
        page.goto(url)
        expect(page.locator("#language")).to_have_value("en")
    expect(page.locator("#history")).to_contain_text("Column 3 · row 5")
    expect(page.locator("#error")).to_contain_text("Chapter 82")
    expect(page.locator("#analytics")).to_be_hidden()
    page.locator("#reports").click()
    expect(page.locator("#workspace")).to_be_hidden()
    page.locator("#analytics summary").last.click()
    expect(page.locator("#stageTable")).to_contain_text("1.50")
    page.locator("#language").select_option("ru")
    expect(page.locator("#history")).to_contain_text("Столбец 3 · строка 5")
    expect(page.locator("#error")).to_contain_text("Глава 82")
    expect(page.locator("#history")).to_contain_text("Perfect")
    expect(page.locator("#history")).to_contain_text("Прогноз Epic")
    expect(page.locator("#history")).to_contain_text("упор 34%")
    expect(page.locator("#stageTable")).to_contain_text("1,50")
    status = page.locator("#analysisStatus")
    expect(status).to_contain_text("Пропущены 2 серии")
    page.locator("#scope").select_option("chapter:A")
    expect(status).to_contain_text("Пропущены 3 серии")
    page.locator("#scope").select_option("one")
    expect(status).to_contain_text("Пропущены 4 серии")
    page.locator("#overview").click()
    page.locator("#reports").click()
    expect(status).to_contain_text("Пропущены 4 серии")
    assert len(requests) == 1
    with page.expect_response("**/analytics?*"):
        finished = 1
    expect(page.locator("#scope")).to_have_value("one")
    assert len(requests) == 2
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#overview").click()
    expect(page.locator("#workspace")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.route(
        "**/build",
        lambda route: route.fulfill(
            json={
                "serial": "simulator",
                "observed_at": 1,
                "hit": 12345,
                "stats": [{"name": "Shuriken DMG", "display": "+25%"}],
                "unobserved": ["Parry Rate"],
            }
        ),
    )
    stack = dict(slot="weapon", rarity="Rare", text="Fire DMG +5%", key="fire", quantity=2)
    item = dict(
        name="Katana",
        slot="weapon",
        rank=1,
        rarity="Epic",
        level=12,
        limit=20,
        basic=["ATK +100"],
        infusion=0,
        sockets=[dict(stack, quantity=1), "locked"],
    )
    page.route(
        "**/inventory",
        lambda route: route.fulfill(
            json={
                "serial": "simulator",
                "observed_at": 1,
                "runes": [stack],
                "items": [
                    dict(item, position="weapon"),
                    dict(item, position=None, sockets=["empty"]),
                ],
            }
        ),
    )
    page.locator("#character").click()
    expect(page.locator("#equipped")).to_contain_text("Katana +1")
    expect(page.locator("#equipped")).to_contain_text("Fire DMG +5%")
    page.locator("#sparesTitle").click()
    expect(page.locator("#spares")).to_contain_text("Свободное гнездо")
    page.locator("#runesTitle").click()
    expect(page.locator("#looseRunes")).to_contain_text("2 × Оружие")
    expect(page.locator("#buildStats")).to_contain_text("+25%")
    expect(page.locator("#buildSummary")).to_contain_text("Урон сюрикена")
    page.locator("#buildResults summary").click()
    expect(page.locator("#unobserved")).to_contain_text("Parry Rate")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#language").select_option("en")
    expect(page.locator("#scan")).to_have_text("Refresh stats")
    expect(page.locator("#scanInventory")).to_have_text("Refresh inventory")
    expect(page.locator("#looseRunes")).to_contain_text("2 × Weapon")
    expect(page.locator("#buildSummary")).to_contain_text("Shuriken hit")
    check_planner_import(page, item, stack)
    page.close()


def check_planner_import(page, item, stack):
    """Run the bookmark in a separate, simulated HQ tab. Never use a real login."""
    origin = "https://rogue.desoware.nl"
    page.context.route(
        origin + "/**",
        lambda route: route.fulfill(
            content_type="text/html", body='<iframe class="rlp-frame"></iframe>'
        ),
    )
    export = dict(
        format="rogue-planner-rogue-hq-export",
        version=1,
        sections=dict(
            account=dict(private="omit"),
            equipmentRunes=dict(pieces=[], runes=[]),
            equippedBuild=dict(
                build=dict(
                    slots=[], runes=[], heroes=[dict(name="Sam", level=12, extra=5), None]
                )
            ),
            loadouts=dict(loadouts=[dict(name="Dungeon", missing=1, extra=5)]),
        ),
    )
    requests = []

    def fake_import(route):
        body = route.request.post_data_json
        requests.append(body)
        hq = body["format"] == export["format"]
        route.fulfill(
            json=dict(
                source="hq" if hq else "planner",
                observed_at=1,
                items=[
                    dict(item, position="weapon"),
                    dict(item, position=None, sockets=["unknown"], filled=1),
                ],
                runes=[stack],
                unplaced=[stack] if hq else [],
                team=dict(heroes=[dict(name="Sam", level=12)]) if hq else {},
                loadouts=[dict(name="Dungeon", gear={"weapon": 0}, missing=1, ignored=2)]
                if hq
                else [],
                calculated={} if hq else dict(current=dict(final=dict(ATK=240), power=500)),
            )
        )

    page.route("**/planner/import*", fake_import)
    with page.expect_popup() as popup:
        page.locator("#openHQ").click()
    child = popup.value
    child.wait_for_load_state()
    child.evaluate(
        """data => {
        document.querySelector('iframe').readPlannerBuild = async () => data;
        document.querySelector('iframe').plannerScope = 'player/sim';
    }""",
        export,
    )
    # Neither an unrelated opener nor a different origin may start an import.
    page.evaluate(
        """([origin, data]) => window.dispatchEvent(new MessageEvent('message', {
        source: window, origin, data: {type: 'rogue-build', data}
    }))""",
        [origin, export],
    )
    child.evaluate("window.name = 'test-hq'")
    page.evaluate(
        """data => window.dispatchEvent(new MessageEvent('message', {
        source: window.open('', 'test-hq'), origin: 'https://unrelated.invalid',
        data: {type: 'rogue-build', data}
    }))""",
        export,
    )
    expect(page.locator("#plannerStatus")).to_contain_text("bookmark")
    bookmark = page.locator("#hqBookmark").get_attribute("href")
    child.evaluate("url => { location.href = url; }", bookmark)
    expect(page.locator("#plannerActions")).to_be_visible()
    child.close()
    assert len(requests) == 1
    sent = requests[0]["sections"]
    assert "account" not in sent
    assert sent["equipmentRunes"]["uid"] == "sim"
    assert sent["equippedBuild"]["build"]["heroes"] == [dict(name="Sam", level=12)]
    assert sent["loadouts"]["loadouts"] == [dict(name="Dungeon", missing=1)]
    expect(page.locator("#plannerInventory .equipped ul")).to_contain_text("Fire DMG")
    expect(page.locator("#unplacedTitle")).to_contain_text("2")
    page.locator("#loadoutTitle").click()
    expect(page.locator("#loadoutList")).to_contain_text("Dungeon · 1/6")
    expect(page.locator("#loadoutList small")).to_contain_text("Skipped rune assignments · 2")
    page.locator("#cancelPlanner").click()
    expect(page.locator("#plannerResult")).to_be_hidden()
    assert len(requests) == 1

    model = dict(format="rogue-legend-planner-build", version=1)
    with page.expect_file_chooser() as picker:
        page.locator("#choosePlanner").click()
    picker.value.set_files(
        dict(name="model.json", mimeType="application/json", buffer=json.dumps(model).encode())
    )
    expect(page.locator("#plannerTitle")).to_have_text("Build Planner model")
    page.locator("#plannerNumbers summary").click()
    expect(page.locator("#plannerNumbers dl")).to_contain_text("240")
    expect(page.locator("#buildStats")).to_contain_text("+25%")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    with page.expect_request("**/planner/import?save=true"):
        page.locator("#savePlanner").click()
    expect(page.locator("#plannerActions")).to_be_hidden()
    expect(page.locator("#plannerTitle")).to_contain_text("saved")
    assert requests[1:] == [model, model]


def mock_video(page, *, emulator=False):
    # Keep one synthetic frame on a live stream. Never open an ADB connection.
    page.route("**/live", lambda route: route.abort())
    if emulator:
        page.add_init_script("window.emulator = true")
    page.add_init_script("""
        const fetch = window.fetch;
        window.streams = 0;
        window.fetch = (url, options) => {
          if (url !== '/live') return fetch(url, options);
          window.streams++;
          const body = new ReadableStream({
            start(controller) {
              const next = () => {
                const packet = new Uint8Array(window.emulator
                  ? [0x80,0,0,11,0,0,0,42,0,0,1,7,66,0,30]
                  : [0x80,0,0,7,0,0,1,7,66,0,30]);
                for (const byte of packet) controller.enqueue(Uint8Array.of(byte));
              };
              next();
              const timer = window.emulator && setInterval(next, 100);
              options.signal.addEventListener('abort', () => {clearInterval(timer); controller.close();});
            }
          });
          const headers = window.emulator ? {'X-Rogue-View': 'viewer'} : {};
          return Promise.resolve(new Response(body, {headers}));
        };
        window.EncodedVideoChunk = class { constructor(data) { this.timestamp = data.timestamp; } };
        window.VideoDecoder = class {
          constructor({output}) { this.output = output; this.state = 'unconfigured'; }
          configure() { this.state = 'configured'; }
          decode(chunk) {
            const frame = document.createElement('canvas');
            frame.timestamp = chunk.timestamp;
            frame.displayWidth = frame.width = window.emulator ? 1272 : 318;
            frame.displayHeight = frame.height = window.emulator ? 2772 : 693;
            frame.close = () => { window.closedFrames = (window.closedFrames || 0) + 1; };
            this.output(frame);
          }
          close() { this.state = 'closed'; }
        };
    """)


def check_manual(browser, url):
    page = browser.new_page(locale="ru-RU", viewport={"width": 1200, "height": 850})
    mock_video(page, emulator=True)
    gestures = []
    state: dict[str, JsonValue] = dict(
        status="error",
        error={"key": "errors.no_transition", "params": {"action": "camp"}},
        run="test",
        stats=dict(starts=1, limit=2, calls=0, wins=0, finished=0, mode="adventure"),
        saved=dict(mode="adventure", runs=2, frames="context", context_seconds=12),
        resume_issue="missing_recording",
        active=False,
        history=[],
    )

    def control(route):
        assert route.request.headers["x-rogue-view"] == "viewer"
        manual = route.request.url.endswith("/true")
        state.update(manual=manual, manual_ready=manual)
        route.fulfill(json={"ok": True})

    def record(route):
        gestures.append(route.request.post_data_json)
        route.fulfill(json={"ok": True})

    page.add_init_script("window.EventSource = undefined")
    page.route("**/state", lambda route: route.fulfill(json=state))
    page.route("**/manual/*", control)
    page.route("**/gesture", record)
    page.goto(url)
    expect(page.locator("#resume")).to_be_visible()
    expect(page.locator("#setup")).to_be_hidden()
    warning = page.locator("#resumeWarning")
    expect(warning).to_contain_text("Настройки записи не найдены")
    expect(page.locator("#error")).to_contain_text("Экран не изменился")
    page.locator("#language").select_option("en")
    expect(warning).to_contain_text("Recording settings are missing")
    state["resume_issue"] = "invalid_recording"
    page.evaluate("document.dispatchEvent(new Event('controlchange'))")
    expect(warning).to_contain_text("Could not read the recording settings")
    expect(page.locator("#error")).to_contain_text("No transition")
    page.locator("#language").select_option("ru")
    expect(warning).to_contain_text("Не удалось прочитать настройки записи")
    state["resume_issue"] = None
    page.evaluate("document.dispatchEvent(new Event('controlchange'))")
    expect(warning).to_be_hidden()
    expect(page.locator("#error")).to_be_visible()
    page.locator("#watch").click()
    canvas = page.locator("#phone")
    expect(canvas).to_be_visible()
    canvas.click()
    assert not gestures
    page.locator("#manual").click()
    expect(page.locator("#phone.interactive")).to_be_visible()
    expect(page.locator("#resume")).to_be_disabled()
    with page.expect_response("**/gesture"):
        canvas.click()
    tap = gestures.pop()
    assert tap["frame"] == 42 and "end" not in tap
    assert abs(tap["start"]["x"] - 636) < 8 and abs(tap["start"]["y"] - 1386) < 8
    page.locator("#expand").click()
    page.wait_for_function("document.fullscreenElement !== null")
    page.mouse.click(15, 425)
    with page.expect_response("**/gesture"):
        page.mouse.move(600, 650)
        page.mouse.down()
        page.mouse.move(600, 200, steps=4)
        page.mouse.up()
    assert len(gestures) == 1
    swipe = gestures.pop()
    assert abs(swipe["end"]["x"] - 636) < 8 and swipe["start"]["y"] > swipe["end"]["y"]
    page.evaluate("document.exitFullscreen()")
    page.locator("#manual").click()
    expect(page.locator("#resume")).to_be_enabled()
    page.locator("#watch").click()
    page.locator("#newSeries").click()
    expect(page.locator("#setup")).to_be_visible()
    expect(page.locator("#resume")).to_be_hidden()
    page.locator("#localOnly").uncheck()
    page.locator("#newSeries").click()
    expect(page.locator("#resume")).to_be_visible()
    expect(page.locator("#localOnly")).to_be_checked()
    page.locator("#resumeOptions summary").first.click()
    expect(page.locator("#localOnly")).to_be_visible()
    expect(page.locator("#advanced")).to_be_visible()
    page.set_viewport_size({"width": 360, "height": 865})
    page.locator("#watch").click()
    expect(canvas).to_be_in_viewport(ratio=0.99)
    with page.expect_response("**/analytics?*"):
        page.locator("#reports").click()
    expect(page.locator("#analytics")).to_be_visible()
    page.locator("#overview").click()
    expect(canvas).to_be_hidden()
    expect(page.locator("#resume")).to_be_visible()
    page.close()


def check_managed(browser, url):
    page = browser.new_page(locale="ru-RU", viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    state: dict[str, JsonValue] = dict(
        status="idle", paused=False, active=False, history=[], managed=True
    )
    device: dict[str, JsonValue] = {"state": "off", "owned": False}
    starts = []
    commands = []

    def launch(route):
        starts.append((route.request.url, route.request.post_data_json))
        state.update(active=True, status="checking", options=starts[0][1], run="simulated")
        route.fulfill(json={"ok": True})

    def power(route):
        assert route.request.method == "POST"
        commands.append(route.request.url.split("/")[-1])
        if commands[-1] == "stop":
            device.clear()
            device.update(state="off", owned=False)
            route.fulfill(json={"ok": True})
            return
        device.update(
            state="game",
            owned=True,
            name="Test AVD",
            serial="emulator-1234",
            renderer="Simulated GPU",
            capture={
                "fps": 22,
                "ms": 16,
                "transport": "grpc-rgb",
                "resets": 2,
                "overwrites": 2,
                "fallbacks": 1,
            },
        )
        route.fulfill(json={"ok": True})

    page.add_init_script("window.EventSource = undefined")
    page.route("**/state", lambda route: route.fulfill(json=state))
    page.route("**/device?details=*", lambda route: route.fulfill(json=device))
    page.route("**/device/*", power)
    page.route(url + "/start*", launch)
    page.goto(url)
    expect(page.locator("#deviceState")).to_have_text("Выключено")
    expect(page.locator("#powerActions")).to_be_hidden()
    expect(page.locator("#watch")).to_be_hidden()
    expect(page.locator("#shutdown")).not_to_be_checked()
    with page.expect_response("**/device/start"):
        page.locator("#startDevice").click()
    expect(page.locator("#deviceState")).to_have_text("Игра открыта")
    expect(page.locator("#startDevice")).to_be_hidden()
    restart = page.get_by_role("button", name="Перезапустить", exact=True)
    shutdown = page.get_by_role("button", name="Выключить", exact=True)
    expect(restart).to_be_visible()
    expect(shutdown).to_be_visible()
    for button in (restart, shutdown):
        page.once("dialog", lambda dialog: dialog.dismiss())
        button.click()
    assert commands == ["start"]
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response("**/device/restart"):
        restart.click()
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response("**/device/stop"):
        shutdown.click()
    expect(page.locator("#powerActions")).to_be_hidden()
    page.get_by_role("button", name="Включить эмулятор").click()
    expect(restart).to_be_visible()
    assert commands == ["start", "restart", "stop", "start"]
    assert not starts
    state.update(viewing=True)
    expect(page.locator("#powerActions")).to_be_hidden()
    expect(page.locator("#powerLock")).to_contain_text("Закрой трансляцию")
    state.update(viewing=False, device_action="updating")
    expect(page.locator("#deviceState")).to_contain_text("Google Play")
    expect(page.locator("#watch")).to_be_enabled()
    expect(page.locator("#start")).to_be_disabled()
    page.route(url + "/stop", lambda route: route.fulfill(json={"ok": True}))
    with page.expect_response("**/stop"):
        page.locator("#cancelOpen").click()
    state.update(device_action=None)
    expect(page.locator("#cancelOpen")).to_be_hidden()
    page.locator("#deviceDetails summary").click()
    expect(page.locator("#deviceIdentity")).to_contain_text("Test AVD · emulator-1234")
    expect(page.locator("#renderer")).to_contain_text("Simulated GPU")
    expect(page.locator("#captureStats")).to_contain_text("22")
    expect(page.locator("#captureStats")).to_contain_text("grpc-rgb")
    page.locator('[data-mode="daily"]').click()
    page.locator("#shutdown").check()
    page.locator("#start").click()
    expect(page.locator("#powerActions")).to_be_hidden()
    expect(page.locator("#powerLock")).to_contain_text("останови серию")
    expect(page.locator("#monitor")).to_be_visible()
    assert starts[0][0].endswith("/start?shutdown=true")
    sent = starts[0][1]
    assert sent["mode"] == "daily" and sent["local_only"]
    assert "runs" not in sent and "join" not in sent and not sent["release_rare"]
    expect(page.locator("#runTitle")).to_have_text("Daily Routine")
    expect(page.locator("#runBar")).to_be_hidden()
    state.update(status="updating")
    expect(page.locator("#status")).to_contain_text("Google Play")
    expect(page.locator("#stop")).to_be_enabled()
    expect(page.locator("#pause")).to_be_disabled()
    state.update(status="recovering", recoveries=1)
    expect(page.locator("#activity")).to_contain_text("1 из 2")
    expect(page.locator("#pause")).to_be_disabled()
    state.update(status="error", active=False, error={"key": "errors.resume_run"})
    expect(page.locator("#intervene")).to_be_visible()
    expect(page.locator("#shutdown")).not_to_be_checked()
    page.set_viewport_size({"width": 360, "height": 800})
    expect(restart).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    device.update(owned=False)
    page.locator("#deviceDetails summary").click()
    expect(page.locator("#powerLock")).to_contain_text("вне панели")
    expect(page.locator("#powerActions")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    page.close()


def check_emulator_setup(browser, url):
    page = browser.new_page(locale="en-US")
    page.route(
        "**/setup",
        lambda route: route.fulfill(
            json=dict(
                enabled=True,
                managed=True,
                version="test",
                ocr=True,
                adb=True,
                avd=True,
                ready=True,
            )
        ),
    )
    page.goto(url)
    expect(page.locator("#setupCount")).to_have_text("3 of 3")
    expect(page.locator("#setupTarget")).to_have_text("Android Emulator")
    expect(page.locator("#usbDrivers")).to_be_hidden()
    expect(page.locator("#finish")).to_be_enabled()
    page.locator("#language").select_option("ru")
    expect(page.locator("#setupTarget")).to_have_text("Эмулятор Android")
    page.close()


def check_fishing_limit(browser, url):
    page = browser.new_page(locale="ru-RU")
    page.add_init_script("window.EventSource = undefined")
    state: dict[str, JsonValue] = dict(status="idle", paused=False, active=False, history=[])
    starts = []

    def launch(route):
        options = route.request.post_data_json
        starts.append(options)
        state.update(
            active=True,
            status="running",
            options=options,
            run="simulated",
            stats=dict(starts=4, finished=3, limit=10, mode="fishing"),
        )
        route.fulfill(json={"ok": True})

    page.route("**/state", lambda route: route.fulfill(json=state))
    page.route(url + "/start", launch)
    page.goto(url)
    page.locator('[data-mode="fishing"]').click()
    limit = page.locator("#baitLimit")
    expect(limit).to_have_value("")
    for invalid in ("0", "1.5", "1000"):
        limit.fill(invalid)
        page.locator("#start").click()
        expect(limit).to_be_focused()
    limit.fill("10")
    expect(page.locator("#route")).to_contain_text("10")
    page.locator("#start").click()
    expect(page.locator("#runProgress")).to_contain_text("4 / 10")
    expect(page.locator("#runBar")).to_have_attribute("max", "10")
    assert len(starts) == 1
    assert starts[0]["bait_limit"] == 10 and starts[0]["release_rare"]
    assert "runs" not in starts[0]
    state.update(active=False, status="stopped", saved=starts[0])
    expect(page.locator("#resume")).to_contain_text("4 из 10")
    page.close()


def check_panel(browser, url, control):
    page = browser.new_page(locale="ru-RU")
    mock_video(page)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    language = page.locator("#language")
    expect(page.locator("#wizard")).to_be_visible()
    expect(language).to_have_value("auto")
    expect(page.locator("#finish")).to_have_text("Перейти к игре →")
    language.select_option("en")
    expect(page.locator("#setupCount")).to_have_text("3 of 3")
    expect(page.locator("#finish")).to_be_enabled()
    page.locator("#finish").click()
    expect(page.locator("#game")).to_be_visible()
    expect(page.locator("#localOnly")).to_be_checked()
    expect(page.locator("#expand")).to_have_attribute("aria-label", "Full screen")
    page.locator("#runs").fill("3")
    page.locator('[data-mode="fishing"]').click()
    expect(page.locator("#runs")).to_be_hidden()
    expect(page.locator("#runs")).to_be_disabled()
    expect(page.locator("#releaseRare")).to_be_checked()
    page.locator("#releaseRare").uncheck()
    expect(page.locator("#total")).to_be_hidden()
    expect(page.locator("#route")).to_contain_text("until all bait is used")
    expect(page.locator("#join")).to_be_disabled()
    expect(page.locator("#localOnly")).to_be_checked()
    expect(page.locator("#localOnly")).to_be_disabled()
    language.select_option("ru")
    expect(page.locator("#route")).to_contain_text("до последней приманки")
    page.locator("#baitLimit").fill("0")
    language.select_option("en")
    page.locator('[data-mode="daily"]').click()
    expect(page.locator("#baitLimit")).to_be_disabled()
    expect(page.locator("#baitLimit")).to_be_hidden()
    expect(page.locator("#runs")).to_be_hidden()
    expect(page.locator("#releaseRare")).to_be_hidden()
    expect(page.locator("#join")).to_be_disabled()
    expect(page.locator("#localOnly")).to_be_disabled()
    expect(page.locator("#start")).to_have_text("Start Daily Routine")
    expect(page.locator("#help")).to_contain_text("10 energy")
    expect(page.locator("#route")).to_contain_text("Dungeon Dive")
    expect(page.locator("#help")).to_contain_text("No gems")
    language.select_option("ru")
    expect(page.locator("#route")).to_contain_text("больше 2 часов")
    language.select_option("en")
    page.locator('[data-mode="elite"]').click()
    expect(page.locator("#releaseRare")).to_be_hidden()
    page.locator("#join").check()
    expect(page.locator("#total")).to_have_text("30 energy")
    page.locator("#watch").click()
    expect(page.locator("#caption")).to_have_text("Live · 318 × 693")
    assert page.evaluate("window.closedFrames") == 1
    language.select_option("ru")
    expect(page.locator("#caption")).to_have_text("В эфире · 318 × 693")
    expect(page.locator("#phone")).to_be_visible()
    expect(page.locator("#manual")).to_be_hidden()
    assert page.evaluate("window.streams") == 1
    page.locator("#watch").click()
    expect(page.locator("#total")).to_have_text("30 энергии")
    expect(page.locator("#start")).to_have_text("Подключиться к забегу")
    page.locator("#join").uncheck()
    expect(page.locator("#total")).to_have_text("45 энергии")
    page.locator("#start").click()
    expect(page.locator("#pause")).to_be_enabled()
    expect(page.locator("#setup")).to_be_hidden()
    worker = control.thread
    observer = browser.new_page(locale="en-US")
    observer.route("**/state", lambda route: route.abort())
    observer.goto(url)
    expect(observer.locator("#status")).to_have_attribute("data-status", "running")
    language.select_option("en")
    expect(page.locator("#status")).to_have_text("Series running")
    page.locator("#pause").click()
    expect(page.locator("#status")).to_have_text("Paused")
    expect(observer.locator("#status")).to_have_attribute("data-status", "paused")
    language.select_option("auto")
    expect(page.locator("#status")).to_have_text("Пауза")
    assert control.thread is worker and control.snapshot()[0]["paused"]
    page.locator("#pause").click()
    expect(page.locator("#pause")).to_have_text("Пауза")
    expect(observer.locator("#status")).to_have_attribute("data-status", "running")
    page.locator("#stop").click()
    expect(observer.locator("#status")).to_have_attribute("data-status", "stopped")
    observer.close()
    expect(page.locator("#start")).to_be_visible()
    assert not errors, errors
    page.close()


def check_events(browser, url, control):
    pages = [browser.new_page(locale="en-US") for _ in range(2)]
    try:
        for page in pages:
            page.route("**/setup", lambda route: route.fulfill(json={"enabled": False}))
            page.add_init_script("""
                window.feeds = [];
                window.snapshots = 0;
                window.EventSource = class extends EventSource {
                    constructor(url) {
                        super(url);
                        feeds.push(this);
                        this.addEventListener('message', () => this.received = true);
                    }
                };
                const get = window.fetch;
                window.fetch = (url, opts) => {
                    if (url === '/state') snapshots++;
                    return get(url, opts);
                };
            """)
            page.goto(url)
            page.wait_for_function("feeds[0]?.received")
            expect(page.locator("#status")).to_have_attribute("data-status", "idle")
        with control.lock:
            control.error = {"key": "errors.chapter_unavailable", "params": {"level": 82}}
        for page in pages:
            expect(page.locator("#error")).to_contain_text("Chapter 82")
            assert page.evaluate("snapshots === 0 && feeds.length === 1")
        first, second = pages
        first.evaluate("feeds[0].close(); feeds[0].dispatchEvent(new Event('error'))")
        first.wait_for_function("snapshots >= 1")
        first.wait_for_function("feeds[1]?.received")
        with control.lock:
            control.error = None
        for page in pages:
            expect(page.locator("#error")).to_be_hidden()
        assert second.evaluate("snapshots === 0 && feeds.length === 1")
        first.evaluate("window.dispatchEvent(new Event('pagehide'))")
        assert first.evaluate("feeds.every(s => s.readyState === EventSource.CLOSED)")
    finally:
        with control.lock:
            control.error = None
        for page in pages:
            page.close()


def check_slow_state(browser, url):
    page = browser.new_page()
    page.route("**/setup", lambda route: route.fulfill(json={"enabled": False}))
    page.add_init_script("""
        window.EventSource = undefined;
        const get = window.fetch;
        window.polls = {active: 0, peak: 0, done: 0};
        window.fetch = async (url, options) => {
          if (url !== '/state') return get(url, options);
          polls.peak = Math.max(polls.peak, ++polls.active);
          const data = await (await get(url, options)).json();
          if (!polls.done) await new Promise(resolve => setTimeout(resolve, 2100));
          data.history = [['12:00:00', {stat:'ATK'}, 'stat']];
          polls.done++;
          polls.active--;
          return new Response(JSON.stringify(data));
        };
    """)
    page.goto(url)
    page.wait_for_selector("#history article", state="attached", timeout=6000)
    assert page.evaluate("polls.peak") == 1
    page.evaluate("window.firstAction = document.querySelector('#history article')")
    page.evaluate("document.dispatchEvent(new Event('controlchange'))")
    page.wait_for_function("polls.done >= 2")
    assert page.evaluate("firstAction === document.querySelector('#history article')")
    page.evaluate("""async () => {
        const {renderHistory} = await import('/static/history.js');
        const actions = [['12:00:00', {stat:'ATK'}, 'stat'], ['12:00:00', {stat:'HP'}, 'stat']];
        const history = document.getElementById('history');
        renderHistory({run:'A', history:actions}, {});
        if (history.children.length !== 2) throw Error('Actions merged by timestamp');
        const old = history.firstChild;
        renderHistory({run:'B', history:actions}, {});
        if (history.firstChild === old) throw Error('Previous run retained');
        renderHistory({run:'B', history:Array(200).fill(['12:00:01', {}, null])}, {});
        if (history.querySelector('article')) throw Error('Expired action retained');
    }""")
    check_video_packets(page)
    page.close()


def check_video_packets(page):
    page.evaluate("""async () => {
        const {accessUnits} = await import('/static/video.js');
        async function parse(bytes, step) {
          const packets = [];
          const body = new ReadableStream({start(c) {
            for(let i=0; i<bytes.length; i+=step) c.enqueue(bytes.subarray(i,i+step));
            c.close();
          }});
          for await (const packet of accessUnits(body)) packets.push(packet);
          return packets;
        }
        const bytes = Uint8Array.of(128,0,0,3,12,10,11,0,0,0,1,93);
        for (let step=1;step<=bytes.length;step++) {
          const packets = await parse(bytes,step);
          if (packets.length!==2 || packets[0].type!=='key' || packets[1].type!=='delta'
              || packets[0].data.join()!=='12,10,11' || packets[1].data.join()!=='93')
            throw Error('Frame boundary lost');
        }
        if ((await parse(bytes.subarray(0,6),2)).length) throw Error('Incomplete frame');
        for(const n of [0,8388609]) {
          const header=new Uint8Array(4);
          new DataView(header.buffer).setUint32(0,n);
          let rejected=false;
          try { await parse(header,1); } catch(e) { rejected=e.message==='Invalid video packet'; }
          if(!rejected) throw Error('Invalid length accepted');
        }
        const max = new Uint8Array(8388612);
        new DataView(max.buffer).setUint32(0,8388608);
        if ((await parse(max,65536))[0].data.length!==8388608) throw Error('Truncated frame');
        let cancelled = false;
        const stream = new ReadableStream({start(c){c.enqueue(bytes)},cancel(){cancelled=true}});
        for await(const packet of accessUnits(stream)) break;
        if(!cancelled) throw Error('Reader left open');
    }""")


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
            patch.dict(os.environ, ROGUE_LANGUAGE="auto"),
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
                check_language_fallback(browser, url)
                check_emulator_setup(browser, url)
                check_events(browser, url, control)
                check_slow_state(browser, url)
                check_panel(browser, url, control)
                check_fishing_limit(browser, url)
                check_manual(browser, url)
                check_managed(browser, url)
                check_fishing_report(browser, url)
                check_translated_data(browser, url)
                phone.tap.assert_not_called()
                browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=8)
    print("Browser smoke OK")


if __name__ == "__main__":
    smoke()
