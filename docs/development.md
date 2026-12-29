# Developing Rogue Bot

Use Git, uv and Python 3.14. [CI](../.github/workflows/checks.yml) pins the uv version. Open the repository root in your IDE and select the `.venv` interpreter after syncing.

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked rogue-panel --self-test
```

Tests use synthetic frames and temporary SQLite databases. To run one module, replace `discover -s tests` with its name, e.g. `tests.test_capture`. Format with `uv run --locked ruff format`.

Edit dependencies in [pyproject.toml](../pyproject.toml) and run `uv lock` to update `uv.lock`. Refresh the skill catalog separately with `uv run --locked python tools/import_skills.py`. Review the diff and run the strategy tests before committing the catalog.

## Dashboard state events

The browser opens one same-origin `GET /events` stream while the panel is visible. [StateFeed](../src/rogue_bot/interfaces/events.py) shares a snapshot across viewers for 250 ms. SQLite reads run outside the event loop and finish before waiting. The journal cache checks file changes and rereads at least every two seconds while subscribed. The append-only log is extended from its last row after checking journal identity and continuity.

Each SSE message has a process-local version in `id` and a JSON payload. A connection always begins with a fresh snapshot, including the displayed actions and fishing grades in the last 200 observations. Subsequent messages omit unchanged history. An empty array clears the display. The optional `cursor` identifies the latest log row at snapshot time. Ignore previous IDs after reconnecting. The server sends a `ping` event after ten seconds of silence.

[The client](../src/rogue_bot/interfaces/static/events.js) switches to sequential `GET /state` requests if EventSource is unavailable, the initial snapshot takes over five seconds or the stream goes silent for 25 seconds. Reconnects back off from two to 30 seconds. Commands use individual origin-checked POSTs and are never replayed. Device probes, analytics and video stay separate. Test with `tests.test_http` and the [browser smoke test](#browser-smoke-test).

### Analytics and video capture

`GET /analytics` starts a single [analytics worker](../src/rogue_bot/interfaces/analytics.py) on demand. It reads journals once per snapshot, aggregates statistics for each filter and serializes JSON in a spawned process. The browser requests `?views=true` on first use and after a result or interruption, using the same state updates as the dashboard. A hidden tab defers the request. Filtering, changing language and reopening an unchanged snapshot use browser memory. `?run=...` remains available for single views. The worker keeps the existing bounded analytics cache and exits with the panel. Keep `freeze_support()` in the launcher for the frozen Windows build. Test with `tests.test_http`, `tests.test_run_analytics`, `tests.test_emulator` and the browser smoke test.

## Android Emulator capture

Follow the [emulator setup](../README.md#android-emulator) to check a local AVD without tapping. Run `tests.test_emulator` and `tests.test_live` with synthetic data. Changing transport invalidates pending decisions through `FrameBuffer.reset()`. The bot and the panel share the latest BGR image. Only the live viewer needs H.264 encoding.

The browser modules separate coordination (`panel.js`), launch and recovery (`launch.js`), progress and warnings (`monitor.js`), history, analytics, video decoding and manual gestures. The gRPC viewer receives an opaque `X-Rogue-View` header from `POST /live`. Each packet starts with a big-endian uint32 length whose high bit marks a keyframe. For this viewer only, the payload starts with a four-byte big-endian frame sequence followed by Annex B H.264. Match buffered encoder packets by PTS. The browser echoes the sequence of the displayed frame and the view header when sending a gesture.

[Manual control](../src/rogue_bot/application/manual.py) retains frame metadata only. The controller serializes handover, input, stop, disconnect and resume. A running worker must acknowledge the pause before manual input. An idle viewer must acquire the same device lock as the CLI. Disconnect revokes input and preserves a requested pause. Run `tests.test_manual`, `tests.test_http` and the browser smoke test for changes to this flow.

The [protobuf schema](../src/rogue_bot/adapters/device/screenshot.proto) contains the fields used by `streamScreenshot` from the SDK's `emulator/lib/emulator_controller.proto`. Keep the field numbers and enum values compatible. After a schema change, regenerate the Python module from the repository root.

```sh
uv run --locked --with grpcio-tools==1.86.1 python -m grpc_tools.protoc -I src --python_out=src src/rogue_bot/adapters/device/screenshot.proto
```

## Managed emulator sessions

The [Linux launcher](../tools/emulator.sh) and [Windows launcher](../StartEmulator.cmd) enable device management with `ROGUE_MANAGED_AVD=1`. Standard dashboard, CLI and portable sessions keep their own setup. The [shared lifecycle](../src/rogue_bot/adapters/device/managed.py) checks the serial and AVD name. Linux verifies the systemd user unit and process arguments. [Windows](../src/rogue_bot/adapters/device/windows.py) checks the live launcher, its QEMU child, the executable path, arguments and listening ports. The controller serializes power operations with series and viewer ownership. It holds the device lock from managed preflight through optional shutdown.

`GET /device` returns the foreground state. `?details=true` adds renderer and frame diagnostics if available. The local-origin POST routes under `/device/` accept only `start`, `restart` and `stop`. These commands never start a series. `POST /start` and `POST /resume/{run_id}` accept an optional `shutdown=true` query parameter. Inspect `/state` for pending actions, failures and the recovery count.

[Autonomy](../src/rogue_bot/application/autonomy.py) handles transient failures in the original worker. It checks pending journal inputs before reconnecting, retires a stale shared capture source and validates the new screen. The next step always takes a fresh frame. Never recreate the run from scratch on transport loss. Use `uv run --locked python -m unittest tests.test_autonomy tests.test_emulator_launcher tests.test_http` for synthetic recovery, cancellation and ownership checks.

## Dashboard localization

Each [catalog](../src/rogue_bot/locales) is a UTF-8 TOML file named after its language code. To add a language, copy `en.toml`, translate the values, set `locale.name` to the language’s own name and restart. Keep keys and `{placeholders}` in sync. For plurals, provide the language’s `Intl.PluralRules` forms and an `other` fallback. The wheel and Portable builds include the directory.

FastAPI serves the catalogs at `/locales` and the configured preference at `/defaults`. Use `data-i18n` on text-only elements, `data-i18n-aria` for accessible names and `data-i18n-title` for tooltips. For dynamic text use `bind(node, key, params)` from [i18n.js](../src/rogue_bot/interfaces/static/i18n.js). For generated tables, render cached data with `t()` on `localechange`. Keep game names and recognition data unchanged.

Shared exceptions carry `Message(key, **params)`. The CLI and logs use English. Dashboard errors use `{"key": "errors.…", "params": {…}}` in `error` or HTTP `detail`, so the browser can translate them after a language change. Never render translations or parameters as HTML.

## How a step works

1. The interface passes options to the [controller](../src/rogue_bot/application/controller.py), which checks readiness and creates a series. [Configuration](../src/rogue_bot/bootstrap/config.py) defines directories and valid values.
2. The [session](../src/rogue_bot/application/session.py) holds a per-user lock. The device adapter checks that the game is in the foreground and gets a fresh frame. When the current phase requires it, recognition checks entry screens before running local detectors. Codex requires explicit permission.
3. [Domain rules](../src/rogue_bot/domain) select an action. A second frame can cancel it. The journal records intent before input, then commits the receipt and step result in one transaction. Failure between writes blocks resuming the series. Check the game and, if necessary, join the active run in a new series.
4. Some retention modes omit PNGs. `rogue-replay` checks decisions against logged observations. Add `--ocr` to recheck recognition on available half-resolution PNGs. Rows with a screen change or canceled input cannot validate the strategy.

When adding a screen, check the detector in `adapters/vision`, rules and coordinates in `domain`, the pre-input check in [verification.py](../src/rogue_bot/adapters/vision/verification.py) and detector order in [screens.py](../src/rogue_bot/adapters/vision/screens.py).

## Comparing timings

Set `RUN` to the series directory containing `run.db`. Use the same PNGs and hardware for each comparison. Start each measurement in a fresh process with an empty OCR cache.

```sh
uv run --locked rogue-report "$RUN"
uv run --locked rogue-replay "$RUN" --ocr
```

In the dashboard, compare median and P95 times separately for capture, recognition and pre-input verification. Join `timing` and `ocr_timing` on `frame`. Stage times already include OCR. Investigate discrepancies by checking screen type, text, action and coordinates. Use frame sequences to check animation delays and repeated taps.

`uv run --locked rogue-benchmark "$RUN"` reruns local recognition on frames with logged Codex calls. **`--model` sends masked images to Codex and uses subscription quota.**

## Browser smoke test

```sh
uv run --locked --group browser playwright install chromium
uv run --locked --group browser python tools/browser_smoke.py
```

The script starts a local dashboard on a free port with a simulated phone and video stream. It checks both languages, fallback, switching during a series, recovery settings, read-only viewing, tap and swipe mapping and fullscreen margins. To use an existing Chrome installation, set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to its executable and skip the Chromium install. For manual checks, run `uv run --locked rogue-panel`. **Start series** in the regular dashboard controls the connected phone.

## Release checks

- Build the wheel with `uv build --wheel`. Check that it contains the skill catalog, message templates and static assets. Install it in a clean environment and run the self-test.
- Follow the [Windows guide](../WINDOWS.md) for Portable. `Build.cmd` creates `build/windows-env`, runs tests, prepares external components and invokes [PyInstaller](../packaging/RogueBot.spec). Package metadata supplies the version.
- On `main`, the [Windows workflow](../.github/workflows/windows.yml) verifies the ZIP, a fresh profile with Cyrillic paths and OCR model recovery. Before releasing, test on the target OS and match the version in `pyproject.toml` to the new tag. Pushing `vX.Y.Z` publishes the verified archive from the same commit.
