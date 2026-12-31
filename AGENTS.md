# Rogue Bot agent guide

Run `git status --short --branch` first. Preserve existing changes. Read the relevant [task row](docs/task-map.md) and applicable `AGENTS.md` files. Nested instructions refine these rules in their subtrees. Update the guide and task map when paths or commands change.

| Task | Start here |
|---|---|
| Daily Routine, rewards and Dungeon Dive | [Daily tasks](docs/task-map.md#game-and-recognition) · [Running](docs/running.md#daily-routine) · [Session (RU)](docs/session.md#daily-routine) |
| Wukong Time Attack | [One attempt and training data](docs/campaign.md#wukong-time-attack) · [Linux user service](tools/wukong_time_attack.sh) · [Skills](docs/cloud-flight.md) · [Task map](docs/task-map.md#game-and-recognition) |
| Wukong dodge simulator and PPO | [Fine-tuning and boss models](docs/campaign.md#offline-dodge-training) · [Training CLI](tools/train_wukong.py) · [Simulation tests](tests/test_wukong_sim.py) |
| Wukong survival and RL data | [Mechanics and commands](docs/wukong-rl.md) · [Recording analysis](tools/profile_wukong.py) · [Rollouts and PPO](tools/rollout_wukong.py) · [Tests](tests/test_wukong_survival.py) |
| Wukong boss exercises and long trials | [Training and comparison](docs/wukong-rl.md#тренировка-атак-боссов) · [CLI](tools/boss_wukong.py) · [Tests](tests/test_wukong_boss.py) |
| Wukong ML experiments and 8-minute target | [Step-by-step plan and evaluation](docs/wukong-ml-plan.md) · [First cycle](docs/wukong-ml-plan.md#первый-рабочий-цикл) · [Experiment log](docs/wukong-experiments.md) · [Scoring](tools/score_wukong.py) · [Tests](tests/test_wukong_score.py) |
| Wukong attempt catalog and telemetry | [Recording format and audit](docs/wukong-experiments.md#шаг-2-каталог-и-запись-попыток) · [Catalog CLI](tools/catalog_wukong.py) · [Tests](tests/test_wukong_catalog.py) |
| Wukong data splits | [Fold profiles and synthetic partitions](docs/wukong-experiments.md#шаг-3-разбиение-данных) · [Split CLI](tools/split_wukong.py) · [Tests](tests/test_wukong_split.py) |
| Wukong damage review | [HP labels and controls](docs/wukong-experiments.md#шаг-4-потери-hp) · [Damage CLI](tools/damage_wukong.py) · [Tests](tests/test_wukong_damage.py) |
| Wukong perception and latency | [Sensor audit and E1](docs/wukong-experiments.md#шаг-5-восприятие-и-задержка) · [Audit CLI](tools/perception_wukong.py) · [Tests](tests/test_wukong_perception.py) |
| Wukong mixed scenarios and blinking | [Calibration](docs/wukong-experiments.md#шаг-6-перекрёстный-огонь) · [Episode](tools/crossfire_wukong.py) · [Audit CLI](tools/calibrate_wukong.py) · [Tests](tests/test_wukong_crossfire.py) |
| Wukong movement, pacing and skills | [E2 validation](docs/wukong-experiments.md#шаг-7-управление) · [E6 first two bosses](docs/wukong-experiments.md#e6-первые-два-босса) · [Paired checks](tools/control_wukong.py) · [Pilot](src/rogue_bot/domain/time_attack.py) · [Tests](tests/test_wukong_control.py) |
| Wukong v5 curriculum and teacher | [E3/E4](docs/wukong-experiments.md#шаг-8-обучение) · [Teacher](tools/teacher_wukong.py) · [Training](tools/curriculum_wukong.py) · [Validation](tools/evaluate_mixed_wukong.py) · [Tests](tests/test_wukong_curriculum.py) |
| Wukong candidate and paired confirmation | [Protocol and results](docs/wukong-experiments.md#шаг-9-выбор-кандидата) · [E5](tools/features_wukong.py) · [Frozen comparison](tools/confirm_wukong.py) · [Report](tools/compare_wukong.py) · [Tests](tests/test_wukong_confirmation.py) |
| Wukong limited game trial | [Protocol and results](docs/wukong-experiments.md#шаг-10-проверка-в-игре) · [Offline CLI](tools/trial_wukong.py) · [Decision replay](tools/audit_wukong.py) · [Tests](tests/test_wukong_trial.py) |
| Wukong swipe guard | [Regression and validation](docs/wukong-experiments.md#страховка-свайпа) · [Offline CLI](tools/swipe_wukong.py) · [Tests](tests/test_wukong_trial.py) |
| Wukong Frost Crescent | [Offline checks](docs/wukong-experiments.md#фильтр-frost-crescent) · [Detector](src/rogue_bot/adapters/vision/time_attack.py) · [Pilot](tools/wukong_time_attack.py) (`--frost-filter`) · [Tests](tests/test_time_attack.py) |
| Modes, actions, state, OCR, fishing and minigames | [Game and recognition](docs/task-map.md#game-and-recognition) · [Behavior](README.md) · [Session (RU)](docs/session.md) |
| Character, Rogue HQ, Build Planner and Android catalogs | [Build (RU)](docs/build.md) · [Game and recognition](docs/task-map.md#game-and-recognition) · [Dashboard API](docs/dashboard.md#character-stats) |
| Character stats, inventory scans, equipment, runes and damage | [Build (RU)](docs/build.md) · [Task map](docs/task-map.md#game-and-recognition) |
| ADB, video, emulator power, recovery and updates | [Devices and recovery](docs/task-map.md#devices-and-recovery) · [Launch profiles](docs/task-map.md#launch-profiles) · [AVD setup](docs/emulator.md) |
| Codex, logs, dashboard, CLI, configuration and packaging | [Tools and interfaces](docs/task-map.md#tools-and-interfaces) · [Dashboard](docs/dashboard.md) |
| Documentation or cross-cutting changes | [Architecture (RU)](docs/architecture.md) · [Review (RU)](docs/clean-code-review.md) · [Refactoring results (RU)](docs/refactoring.md) · [Developer guide](docs/development.md) |

## Checks

Use Python 3.14 and uv from the repo root. After dependency changes, run `uv lock` and review `uv.lock`.

```sh
uv sync --locked
uv run --locked python -m unittest tests.test_modes
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked --group browser ty check --error-on-warning
uv run --locked rogue-panel --self-test
```

`tests.test_modes` is a focused test example. For UI changes, also run the [browser smoke test](docs/development.md#browser-smoke-test). Report what you tested, simulated and left unverified.

For distribution changes, build with `uv build --wheel`, then run `uv run --locked python packaging/verify_wheel.py` with one wheel in `dist/`. See [release checks](docs/development.md#release-checks).

See [pyproject.toml](pyproject.toml) for entry points. Pass the series directory to `uv run --locked rogue-report`, `uv run --locked rogue-replay` or `uv run --locked rogue-benchmark`.

Both managed launchers default to `ROGUE_GPU=host`. Set `ROGUE_GPU=swiftshader` before launching the panel for software rendering on a cold boot. Use a fake AVD for power and recovery tests. Check launchers without device access using `bash -n tools/emulator.sh` or `.\StartEmulator.cmd --self-test`.

## Constraints

- Use only the standard library and supplied data in `domain/`. Keep external calls in adapters. Share the launch flow between CLI and dashboard.
- Reproduce bugs in a test before fixing them. Test both action selection and cancellation. Check detector order and `adapters/vision/verification.py` conditions. Preserve focus, frame freshness and cost checks.
- Use temporary directories and a simulated device. Require an explicit user request to start a series, send input to a real phone, send frames to Codex or publish a release. Using `--model` with `rogue-benchmark` uploads images and uses quota.
- Keep screenshots, logs, ADB keys, Codex profiles and personal settings out of Git and builds. Never clear user directories for tests.
- Use synthetic planner exports for tests. Keep account exports, browser sessions and local build history out of Git.
- For read-only Android diagnostics see [game logs](docs/build.md#сетевые-события-игры). Use synthetic lines in tests. Never store raw device logs with the project.
