# Rogue Bot agent guide

Run `git status --short --branch` first. Preserve existing changes. Read your task row and applicable `AGENTS.md` files. Nested instructions refine these repo-wide rules in their subtrees. Update this guide when paths or commands change.

See the [README](README.md) for behavior, the [architecture guide](docs/architecture.md) for components and system dependencies on Linux and Windows, and the [developer guide](docs/development.md) for checks.

| Task | Start in [src/rogue_bot](src/rogue_bot) | Check in tests/ |
|---|---|---|
| Actions, skills, events | `domain/decisions.py`, `domain/strategy.py`, `domain/events.py`, `application/skills.py`, `application/planning.py`, `application/actions.py` | `test_bot.py`, `test_local.py`, `test_observations.py`, `test_contracts.py` |
| Adventure, Elite, transitions, resume | `domain/modes.py`, `domain/observations.py`, `domain/worlds.py`, `domain/series.py`, `application/session.py` | `test_modes.py`, `test_join.py`, `test_activity_launch.py` |
| Home screen, navigation, overlays | `domain/home.py`, `domain/navigation.py`, `adapters/vision/entry.py` | `test_home.py`, `test_modes.py`, `test_autonomy.py` |
| Game layout, attempt and event state | `domain/layout.py`, `domain/series.py`, `domain/encounters.py`, `application/context.py`, `application/session.py` | `test_context.py`, `test_local.py`, `test_autonomy.py` |
| Player observations, task selection | `domain/player.py`, `application/context.py`, `application/scheduler.py` | `test_player.py`, `test_scheduler.py` |
| Fishing Journey | `domain/fishing.py`, `adapters/vision/fishing.py`, `application/fishing.py`, `adapters/device/phone.py` | `test_fishing.py`, `test_activity_launch.py` |
| OCR, screens, minigames | `adapters/vision/`, `domain/miner.py`, `application/miner.py` | `test_ocr_events.py`, `test_local.py`, `test_miner.py`, `test_lucky_treasure.py` |
| ADB, scrcpy, emulator gRPC, video | `adapters/device/`, `interfaces/live.py` | `test_phone.py`, `test_capture.py`, `test_emulator.py`, `test_emulator_launcher.py`, `test_live.py` |
| Managed AVD, power, recovery | `adapters/device/managed.py`, `adapters/device/windows.py`, `application/autonomy.py`, `application/controller.py`, `interfaces/static/device.js`, [Linux launcher](tools/emulator.sh), [Windows launcher](StartEmulator.cmd) | `test_autonomy.py`, `test_windows_avd.py`, `test_emulator_launcher.py`, `test_http.py`, [browser smoke test](tools/browser_smoke.py) |
| Managed AVD game updates | `adapters/device/play_store.py`, `adapters/vision/entry.py`, `application/autonomy.py` | `test_game_update.py`, `test_autonomy.py`, [browser smoke test](tools/browser_smoke.py) |
| Codex fallback | `adapters/codex.py`, `application/recognition.py`, `interfaces/benchmark.py` | `test_codex_bridge.py` |
| Logs, frames, analytics | `adapters/storage/`, `application/session_journal.py`, `application/replay.py`, `application/analytics.py`, `interfaces/report.py` | `test_recording.py`, `test_run_analytics.py`, `test_contracts.py` |
| Dashboard, API, CLI | `interfaces/` (SSE in `interfaces/events.py` and `interfaces/static/events.js`, analytics worker in `interfaces/analytics.py`), `application/controller.py`, `application/manual.py`, [locales](src/rogue_bot/locales) | `test_dashboard.py`, `test_manual.py`, `test_http.py`, `test_locales.py`, [browser smoke test](tools/browser_smoke.py) |
| Config, setup | `bootstrap/`, `bootstrap/messages.py`, [WINDOWS.md](WINDOWS.md) | `test_portable.py`, `test_portability.py`, `test_contracts.py` |
| Build, release | [pyproject.toml](pyproject.toml), [packaging/](packaging), [.github/workflows/](.github/workflows) | [Release checks](docs/development.md#release-checks) |

## Checks

Use Python 3.14 and uv from the repo root. After dependency changes, run `uv lock` and review `uv.lock`.

On Linux and Windows, the [Rogue Panel](.run/Rogue%20Panel.run.xml) configuration runs `uv run --locked rogue-panel` in the IntelliJ IDEA terminal. Make sure `uv` is on the terminal's PATH. Choose the mode and start the bot from the dashboard.

On Linux, [Rogue Panel Emulator](.run/Rogue%20Panel%20Emulator.run.xml) runs `bash tools/emulator.sh`. On Windows, [Rogue Panel Emulator Windows](.run/Rogue%20Panel%20Emulator%20Windows.run.xml) runs `StartEmulator.cmd` with `grpc-rgb`. Both serve the dashboard on port 8766 and start headless `RogueLegend37` on `emulator-5554` on demand. Use a fake AVD for power and recovery tests. Use `bash -n tools/emulator.sh` or `.\StartEmulator.cmd --self-test` for checks without device access. See [Android Emulator](README.md#android-emulator) for AVD setup.

```sh
uv sync --locked
uv run --locked python -m unittest tests.test_modes
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked rogue-panel --self-test
```

`tests.test_modes` is a focused test example. For UI changes, also run the [browser smoke test](docs/development.md#browser-smoke-test). Report what you tested, simulated and left unverified.

See [pyproject.toml](pyproject.toml) for entry points. Pass the series directory to `uv run --locked rogue-report`, `uv run --locked rogue-replay` or `uv run --locked rogue-benchmark`.

## Constraints

- Use only the standard library and supplied data in `domain/`. Keep external calls in adapters. Share the launch flow between CLI and dashboard.
- Reproduce bugs in a test before fixing them. Test both action selection and cancellation. Check detector order and `adapters/vision/verification.py` conditions. Preserve focus, frame freshness and cost checks.
- Use temporary directories and a simulated device. Require an explicit user request to start a series, send input to a real phone, send frames to Codex or publish a release. Using `--model` with `rogue-benchmark` uploads images and uses quota.
- Keep screenshots, logs, ADB keys, Codex profiles and personal settings out of Git and builds. Never clear user directories for tests.
