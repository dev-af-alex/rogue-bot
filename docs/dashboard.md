# Dashboard interfaces

[Development](development.md) · [Emulator setup](emulator.md) · [Browser smoke test](development.md#browser-smoke-test)

## Dashboard state events

The browser opens one same-origin `GET /events` stream while the panel is visible. [StateFeed](../src/rogue_bot/interfaces/events.py) shares a snapshot across viewers for 250 ms. SQLite reads run outside the event loop and finish before waiting. The journal cache checks file changes and rereads at least every two seconds while subscribed. The append-only log is extended from its last row after checking journal identity and continuity.

Each SSE message has a process-local version in `id` and a JSON payload. A connection always begins with a fresh snapshot, including the displayed actions and fishing grades in the last 200 observations. Subsequent messages omit unchanged history. An empty array clears the display. The optional `cursor` identifies the latest log row at snapshot time. Ignore previous IDs after reconnecting. The server sends a `ping` event after ten seconds of silence.

[The client](../src/rogue_bot/interfaces/static/events.js) switches to sequential `GET /state` requests if EventSource is unavailable, the initial snapshot takes over five seconds or the stream goes silent for 25 seconds. Reconnects back off from two to 30 seconds. Commands use individual origin-checked POSTs and are never replayed. Device probes, analytics and video stay separate. Test with `tests.test_http` and the [browser smoke test](development.md#browser-smoke-test).

The launch form uses `supports_runs`, `supports_join` and `supports_codex` from `GET /modes`. The server validates each submission. When `saved` is available, a `resume_issue` of `missing_recording` or `invalid_recording` triggers a warning separate from the last run error. The dashboard rechecks saved options under the device lock before resuming.

For Fishing Journey, `POST /start` accepts an optional integer `bait_limit` from 1 to 999. Omit it for unlimited casts. The journal stores the limit in `launches.requested` and reports it as `stats.limit` even if recording settings are missing. Each confirmed ×1 cast increments `stats.starts`.

### Character stats

[Character](build.md) loads the latest Shuriken stats and inventory independently with `GET /build` and `GET /inventory`. An origin-checked POST to the corresponding URL starts a local ADB scan from the game home screen. `POST /build/cancel` stops either scan. State updates expose `device_action` (`stats` or `inventory`), `inventory_count` (entries checked), `build_error` and `build_revision`. The tab fetches both snapshots after completion. A scan holds the user device lock and cannot run alongside a series or manual input. It never starts the emulator or a series.

The [planner client](../src/rogue_bot/interfaces/static/planner.js) accepts a build message for ten minutes from the exact Rogue HQ tab opened by the panel. Only the two listed HTTPS origins are allowed. The bookmark sends selected game fields to the panel origin. Authentication stays on Rogue HQ. A local file picker accepts the same account format or a saved model.

| Local API | Behavior |
|---|---|
| `POST /planner/import` | Preview a v1 `rogue-planner-rogue-hq-export` or `rogue-legend-planner-build` JSON body up to 8 MiB. Send `Content-Type: application/json` and an `Origin` matching the panel URL. |
| `POST /planner/import?save=true` | Validate again and append the normalized snapshot to SQLite. The reply adds `observed_at` in Unix seconds. |
| `GET /planner` | Latest saved snapshot or `null`. Optionally filter by `source=hq` or `source=planner` and game `uid` when available. |

These endpoints do not access Android or contact the game. Invalid input returns 422, oversize bodies 413, unsupported content types 415 and origin failures 403. No import replaces Stats Details or the device inventory.

### Analytics and video capture

`GET /analytics` starts a single [analytics worker](../src/rogue_bot/interfaces/analytics.py) on demand. It reads journals once per snapshot, aggregates statistics for each filter and serializes JSON in a spawned process. The browser requests `?views=true` on first use and after a result or interruption, using the same state updates as the dashboard. A hidden tab defers the request. Filtering, changing language and reopening an unchanged snapshot use browser memory. `?run=...` remains available for single views. The worker keeps the existing bounded analytics cache and exits with the panel. Keep `freeze_support()` in the launcher for the frozen Windows build. Test with `tests.test_http`, `tests.test_run_analytics`, `tests.test_emulator` and the browser smoke test.

Open **Fishing results** from the series summary or use `/?report=<series-folder-name>` to select one of the last 30 journals. The Fishing Journey filter combines casts from those journals. Grades use all committed casts as the denominator, including ungraded ones. Only an escape preceded by `release_rare` counts as a planned release. Rarity is a prediction from line tension. Unreadable weights are excluded from the total and the panel shows how many fish were weighed.

The report counts one bait per cast and credits exchanges on `claim_bait`. Other rewards are inferred from the final balance plus spent bait minus the opening balance and confirmed exchanges. This estimate requires a complete balance for every included series. The final `done` action refreshes the snapshot to include rewards collected after the last catch.

## Android Emulator capture

Follow the [emulator setup](emulator.md#manual-setup-on-other-linux-configurations) to check a local AVD without tapping. Run `tests.test_emulator` and `tests.test_live` with synthetic data. Changing transport invalidates pending decisions through `FrameBuffer.reset()`. The bot and the panel share the latest BGR image. Only the live viewer needs H.264 encoding.

The browser modules separate coordination (`panel.js`), launch and recovery (`launch.js`), progress and warnings (`monitor.js`), history, analytics, video decoding and manual gestures. The gRPC viewer receives an opaque `X-Rogue-View` header from `POST /live`. Each packet starts with a big-endian uint32 length whose high bit marks a keyframe. For this viewer only, the payload starts with a four-byte big-endian frame sequence followed by Annex B H.264. Match buffered encoder packets by PTS. The browser echoes the sequence of the displayed frame and the view header when sending a gesture.

[Manual control](../src/rogue_bot/application/manual.py) retains frame metadata only. The controller serializes handover, input, stop, disconnect and resume. A running worker must acknowledge the pause before manual input. An idle viewer must acquire the same device lock as the CLI. Disconnect revokes input and preserves a requested pause. Run `tests.test_manual`, `tests.test_http` and the browser smoke test for changes to this flow.

The [protobuf schema](../src/rogue_bot/adapters/device/screenshot.proto) contains the fields used by `streamScreenshot` and the [Time Attack](campaign.md#wukong-time-attack) pilot’s `sendTouch` from the SDK's `emulator/lib/emulator_controller.proto`. Keep the field numbers and enum values compatible. After a schema change, regenerate the Python module from the repository root.

```sh
uv run --locked --with grpcio-tools==1.86.1 python -m grpc_tools.protoc -I src --python_out=src src/rogue_bot/adapters/device/screenshot.proto
```

## Managed emulator sessions

The [Linux launcher](../tools/emulator.sh) and [Windows launcher](../StartEmulator.cmd) enable device management with `ROGUE_MANAGED_AVD=1`. Standard dashboard, CLI and portable sessions keep their own setup. The [shared lifecycle](../src/rogue_bot/adapters/device/managed.py) checks the serial and AVD name. Linux verifies the systemd user unit and process arguments. [Windows](../src/rogue_bot/adapters/device/windows.py) checks the live launcher, its QEMU child, the executable path, arguments and listening ports. The controller serializes power operations with series and viewer ownership. It holds the device lock from managed preflight through optional shutdown.

`GET /device` returns the foreground state. `?details=true` adds the configured AVD name and serial along with available renderer and frame diagnostics. The local-origin POST routes under `/device/` accept only `start`, `restart` and `stop`. These commands never start a series. `POST /start` and `POST /resume/{run_id}` accept an optional `shutdown=true` query parameter. Inspect `/state` for pending actions, failures and the recovery count.

[Autonomy](../src/rogue_bot/application/autonomy.py) handles transient failures in the original worker. It checks pending journal inputs before reconnecting, retires a stale shared capture source and validates the new screen. The next step always takes a fresh frame. Never recreate the run from scratch on transport loss. Use `uv run --locked python -m unittest tests.test_autonomy tests.test_emulator_launcher tests.test_http` for synthetic recovery, cancellation and ownership checks.

## Dashboard localization

Each [catalog](../src/rogue_bot/locales) is a UTF-8 TOML file named after its language code. To add a language, copy `en.toml`, translate the values, set `locale.name` to the language’s own name and restart. Keep keys and `{placeholders}` in sync. For plurals, provide the language’s `Intl.PluralRules` forms and an `other` fallback. The wheel and Portable builds include the directory.

FastAPI serves the catalogs at `/locales` and the configured preference at `/defaults`. Use `data-i18n` on text-only elements, `data-i18n-aria` for accessible names and `data-i18n-title` for tooltips. For dynamic text use `bind(node, key, params)` from [i18n.js](../src/rogue_bot/interfaces/static/i18n.js). For generated tables, render cached data with `t()` on `localechange`. Keep game names and recognition data unchanged.

Shared exceptions carry `Message(key, **params)`. The CLI and logs use English. Dashboard errors use `{"key": "errors.…", "params": {…}}` in `error` or HTTP `detail`, so the browser can translate them after a language change. Never render translations or parameters as HTML.
