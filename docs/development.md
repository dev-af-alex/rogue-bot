# Developing Rogue Bot

Use Git, uv and Python 3.14. [CI](../.github/workflows/checks.yml) pins the uv version. Open the repository root in your IDE and select the `.venv` interpreter after syncing.

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked --group browser ty check --error-on-warning
uv run --locked rogue-panel --self-test
```

Tests use synthetic frames and temporary SQLite databases. To run one module, replace `discover -s tests` with its name, e.g. `tests.test_capture`. Format with `uv run --locked ruff format`.

Edit dependencies in [pyproject.toml](../pyproject.toml) and run `uv lock` to update `uv.lock`. Refresh the skill catalog from [Rogue HQ Run Skills](https://rogue.desoware.nl/guide/skills) and [Status Effects](https://rogue.desoware.nl/guide/status-effects) with `uv run --locked python tools/import_skills.py`. Review the diff and run the strategy tests before committing the catalog.

Refresh the [build reference](build.md) with `uv run --locked python tools/import_build.py`. For an offline import, append a directory containing the source files named in `domain/build.json` under `sources`. Check the recorded version and curated rules, review the data diff and run `uv run --locked python -m unittest tests.test_build tests.test_http`.

## Static type checks

Run `uv run --locked --group browser ty check --error-on-warning` from the repository root. CI checks the application, tests, packaging and tools on Linux and Windows. Warnings fail the check. The browser group supplies the Playwright Python API for `tools/browser_smoke.py`. Type checking requires no browser binary or device.

When the emulator screenshot protocol changes, keep [the stub](../src/rogue_bot/adapters/device/screenshot_pb2.pyi) in sync with [the schema](../src/rogue_bot/adapters/device/screenshot.proto). Run `tests.test_emulator` to check serialization. The wheel check compares the packaged type stubs with their sources.

## Find the relevant checks

| Change | Guide |
|---|---|
| Domain rules, detectors or session | [Task map](task-map.md#game-and-recognition) · [Detector order and tests (RU)](components.md#распознавание) · [Step lifecycle](#how-a-step-works) |
| State events, analytics or translations | [SSE and fallback](dashboard.md#dashboard-state-events) · [Analytics worker](dashboard.md#analytics-and-video-capture) · [Localization](dashboard.md#dashboard-localization) |
| Video, manual input or emulator power | [Stream protocol and protobuf](dashboard.md#android-emulator-capture) · [Managed sessions](dashboard.md#managed-emulator-sessions) · [Browser smoke test](#browser-smoke-test) |
| Performance or packaging | [Timings](#comparing-timings) · [Optimization review (RU)](optimization-review.md) · [Release checks](#release-checks) |

## How a step works

1. The dashboard and CLI share [readiness checks and create_run](../src/rogue_bot/application/controller.py). [Configuration](../src/rogue_bot/bootstrap/config.py) defines directories and valid values.
2. The [session](../src/rogue_bot/application/session.py) holds a per-user lock. The device adapter checks that the game is in the foreground and gets a fresh frame. When the current phase requires it, recognition checks entry screens before running local detectors. Codex requires explicit permission.
3. [Domain rules](../src/rogue_bot/domain) select an action. A second frame can cancel it. The journal records intent before input, then commits the receipt and step result in one transaction. Failure between writes blocks resuming the series. Check the game and, if necessary, join the active run in a new series.
4. Some retention modes omit PNGs. `rogue-replay` checks decisions against logged observations. Add `--ocr` to recheck recognition on available half-resolution PNGs. Rows with a screen change or canceled input cannot validate the strategy.

The [activity policies](../src/rogue_bot/domain/policies.py) share planning and confirmation across live play, restore and offline readers. Test policy changes with `uv run --locked python -m unittest tests.test_policies tests.test_replay_exchange tests.test_commands`.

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

- Build the wheel with `uv build --wheel`. With exactly one wheel in `dist/`, run `uv run --locked python packaging/verify_wheel.py` to compare the catalog, messages and static files against the source tree. Install it in a clean environment and run the self-test.
- Follow the [Windows guide](../WINDOWS.md) for Portable. `Build.cmd` creates `build/windows-env`, runs tests, prepares external components and invokes [PyInstaller](../packaging/RogueBot.spec). Package metadata supplies the version.
- On `main`, the [Windows workflow](../.github/workflows/windows.yml) verifies the ZIP, a fresh profile with Cyrillic paths and OCR model recovery. Before releasing, test on the target OS and match the version in `pyproject.toml` to the new tag. Pushing `vX.Y.Z` publishes the verified archive from the same commit.
