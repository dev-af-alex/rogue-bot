# Task map

[Agent guide](../AGENTS.md) · [Development checks](development.md) · [Architecture (RU)](architecture.md) · [Package review and refactoring plan (RU)](clean-code-review.md) · [Implemented changes (RU)](refactoring.md)

Use the row for the area you are changing. For detectors, see the [order and module links (RU)](components.md#распознавание). Adjacent filenames in a row share the preceding directory.

## Game and recognition

| Task | Start in [src/rogue_bot](../src/rogue_bot) | Check in tests/ |
|---|---|---|
| Activity policies and catalog | `domain/policies.py`, `adapters/catalog.py`, `application/planning.py`, `application/context.py` | `test_policies.py`, `test_replay_exchange.py`, `test_contracts.py` |
| Verification, repeats and input | `application/commands.py`, `application/repetition.py`, `application/actions.py`, `adapters/vision/verification.py`, `adapters/device/gestures.py` | `test_commands.py`, `test_phone.py`, `test_fishing.py` |
| Actions and strategy | `domain/decisions.py`, `domain/strategy.py`, `application/skills.py`, `application/planning.py`, `application/actions.py` | `test_bot.py`, `test_skill_cards.py`, `test_event_choices.py`, `test_observations.py`, `test_contracts.py` |
| Adventure, Elite, transitions, resume | `domain/modes.py`, `domain/observations.py`, `domain/worlds.py`, `domain/series.py`, `application/session.py` | `test_modes.py`, `test_join.py`, `test_activity_launch.py` |
| Home screen, navigation, overlays | `domain/home.py`, `domain/navigation.py`, `adapters/vision/entry.py` | `test_home.py`, `test_notices.py`, `test_modes.py`, `test_autonomy.py` |
| Game layout, attempt and event state | `domain/layout.py`, `domain/series.py`, `domain/encounters.py`, `application/context.py`, `application/session.py` | `test_context.py`, `test_local.py`, `test_autonomy.py` |
| Time limits and automatic play | `application/run_budget.py`, `application/session.py`, `adapters/vision/combat.py` | `test_run_budget.py`, `test_combat.py`, `test_autonomy.py` |
| [Shuriken build](build.md), Stats Details, equipment and rune import, inventory scan | [import_build.py](../tools/import_build.py), `domain/build.json`, `domain/build.py`, `adapters/vision/stats.py`, `adapters/storage/build.py`, `application/build.py`, `domain/inventory.py`, `adapters/vision/inventory.py`, `application/inventory.py`, `interfaces/static/build.js` | `test_build.py`, `test_inventory.py`, `test_http.py`, [browser smoke test](../tools/browser_smoke.py) |
| [Rogue HQ and Build Planner](build.md), Android reference tables | `domain/planner.py`, `adapters/storage/build.py`, `interfaces/dashboard.py`, `interfaces/static/planner.js`, [inspect_game_catalog.py](../tools/inspect_game_catalog.py) | `test_planner.py`, `test_game_catalog.py`, `test_http.py`, [browser smoke test](../tools/browser_smoke.py) |
| Player observations, task selection | `domain/player.py`, `application/context.py`, `application/scheduler.py` | `test_player.py`, `test_scheduler.py` |
| Daily Routine and Patrol Rewards | `domain/daily.py`, `application/daily.py`, `application/scheduler.py`, `adapters/vision/daily.py`, `adapters/storage/daily.py` | `test_daily.py`, `test_scheduler.py`, `test_activity_launch.py` |
| Daily Shop, energy, VIP Cards, Quests and ads | `domain/daily_rewards.py`, `adapters/vision/daily_rewards.py`, `daily_ads.py`, `entry.py` | `test_daily_rewards.py`, `test_notices.py` |
| Crystal Mines, Pet Kingdom and Dungeon Dive | `domain/daily_modes.py`, `domain/policies.py`, `adapters/vision/daily_modes.py`, `skill_cards.py` | `test_daily_modes.py`, `test_policies.py` |
| Fishing Journey | `domain/fishing.py`, `adapters/vision/fishing.py`, `application/fishing.py`, `adapters/device/phone.py` | `test_fishing.py`, `test_fishing_exchange.py`, `test_fishing_rewards.py`, `test_activity_launch.py` |
| Detector order, OCR and cancellation | `adapters/vision/screens.py`, `ocr.py`, `pixels.py`, `verification.py` | `test_local.py`, `test_ocr_events.py`, `test_contracts.py` |
| Skills, events and shops | `adapters/vision/skill_cards.py`, `events.py`, `shops.py`, `domain/events.py`, `domain/encounters.py` | `test_skill_cards.py`, `test_event_choices.py`, `test_shop_paths.py` |
| [Wukong Time Attack](campaign.md#wukong-time-attack) | [Single attempt](../tools/wukong_time_attack.py), [Linux service](../tools/wukong_time_attack.sh), [skills](cloud-flight.md), `application/time_attack.py`, `adapters/vision/time_attack.py`, `domain/time_attack.py`, `adapters/device/drag.py`, `adapters/device/screenshot.proto`, `adapters/storage/time_attack.py` | `test_time_attack_run.py`, `test_time_attack.py`, `test_emulator.py` |
| [Wukong simulation and PPO](campaign.md#offline-dodge-training) | [Offline training and evaluation](../tools/train_wukong.py) (`--initial`), [boss overrides](../tools/wukong_time_attack.py) (`--boss-model`), `domain/time_attack_sim.py`, `domain/time_attack.py`, `adapters/dodge.py`, `adapters/storage/volleys.py` | `test_wukong_sim.py`, `test_time_attack.py` |
| [Wukong survival and RL data](wukong-rl.md) | [Recording analysis](../tools/profile_wukong.py) (`--compare-sim`), [rollouts and PPO](../tools/rollout_wukong.py) (`--batch-size`), `domain/time_attack_patterns.py`, `domain/time_attack_survival.py` | `test_wukong_survival.py` |
| [Wukong boss exercises and long trials](wukong-rl.md#тренировка-атак-боссов) | [Targeted PPO and paired tests](../tools/boss_wukong.py) (`--candidate`), `adapters/dodge.py`, `domain/time_attack_survival.py` | `test_wukong_boss.py` |
| [Wukong recording audit](wukong-experiments.md#шаг-2-каталог-и-запись-попыток) | [Local catalog](../tools/catalog_wukong.py) (`--root`), [launch labels](../tools/wukong_time_attack.py), `adapters/storage/time_attack.py`, `adapters/storage/volleys.py` | `test_wukong_catalog.py`, `test_time_attack_run.py`, `test_time_attack.py` |
| [Wukong data splits](wukong-experiments.md#шаг-3-разбиение-данных) | [Development folds and synthetic scenarios](../tools/split_wukong.py) (`--final`), [profile](../tools/profile_wukong.py) | `test_wukong_split.py` |
| [Wukong damage review](wukong-experiments.md#шаг-4-потери-hp) | [Local damage and control windows](../tools/damage_wukong.py) from a frozen split and numeric HP labels | `test_wukong_damage.py` |
| [Wukong perception and latency](wukong-experiments.md#шаг-5-восприятие-и-задержка) | [Offline audit](../tools/perception_wukong.py), [Sensors](../tools/train_wukong.py), [rollout](../tools/rollout_wukong.py) (`--e1`), `adapters/vision/time_attack.py` | `test_wukong_perception.py`, `test_time_attack.py` |
| [Wukong mixed scenarios and blinking](wukong-experiments.md#шаг-6-перекрёстный-огонь) | [Calibration](../tools/calibrate_wukong.py), [Episode](../tools/crossfire_wukong.py), `domain/time_attack_survival.py` | `test_wukong_crossfire.py` |
| [Wukong movement, pacing and skills](wukong-experiments.md#шаг-7-управление) | [E2 comparison](../tools/control_wukong.py), [E6 first two bosses](wukong-experiments.md#e6-первые-два-босса), [pilot](../tools/wukong_time_attack.py) (`--exits`, `--blink`, `--tempo first-two`, `--skills survival`), `domain/time_attack.py`, `application/time_attack.py` | `test_wukong_control.py`, `test_wukong_catalog.py`, `test_time_attack.py`, `test_time_attack_run.py` |
| [Wukong v5 curriculum and teacher](wukong-experiments.md#шаг-8-обучение) | [Teacher](../tools/teacher_wukong.py), [training](../tools/curriculum_wukong.py), [masked PPO](../tools/mixed_ppo_wukong.py), [validation](../tools/evaluate_mixed_wukong.py), [480 s forecast](../tools/horizon_wukong.py) | `test_wukong_curriculum.py` |
| [Wukong candidate and paired confirmation](wukong-experiments.md#шаг-9-выбор-кандидата) | [E5](../tools/features_wukong.py), [protocol and simulation](../tools/confirm_wukong.py), [statistics, replay and stress](../tools/compare_wukong.py), [pilot](../tools/wukong_time_attack.py) (`--wave-exits`, `--blink`) | `test_wukong_confirmation.py`, `test_time_attack_run.py` |
| [Wukong limited game trial](wukong-experiments.md#шаг-10-проверка-в-игре) | [Plan, dry-run, audit and report](../tools/trial_wukong.py), [decision replay and risk](../tools/audit_wukong.py), `application/time_attack.py`, `adapters/storage/time_attack.py` | `test_wukong_trial.py`, `test_wukong_catalog.py`, `test_time_attack_run.py` |
| [Wukong swipe guard](wukong-experiments.md#страховка-свайпа) | [Validation and regression replay](../tools/swipe_wukong.py), [pilot](../tools/wukong_time_attack.py) (`--swipe-guard`), `domain/time_attack.py` | `test_wukong_trial.py`, `test_wukong_control.py`, `test_wukong_catalog.py`, `test_time_attack_run.py` |
| [Wukong Frost Crescent](wukong-experiments.md#фильтр-frost-crescent) | [Pilot](../tools/wukong_time_attack.py) (`--frost-filter`), `adapters/vision/time_attack.py`, `application/time_attack.py` | `test_time_attack.py`, `test_time_attack_run.py` |
| [Wukong ML experiment plan](wukong-ml-plan.md) | [Experiment log](wukong-experiments.md), [scoring](../tools/score_wukong.py), [First cycle](wukong-ml-plan.md#первый-рабочий-цикл), [simulator](wukong-rl.md), [live controller](campaign.md#wukong-time-attack) | [Experiment template](wukong-ml-plan.md#карточка-одного-эксперимента), `test_wukong_score.py`, `test_wukong_boss.py`, `test_wukong_survival.py` |
| Minigames | `adapters/vision/minigames.py`, `adapters/vision/miner.py`, `domain/miner.py`, `application/miner.py` | `test_ocr_events.py`, `test_local.py`, `test_miner.py`, `test_lucky_treasure.py` |

## Devices and recovery

| Task | Start in [src/rogue_bot](../src/rogue_bot) | Check in tests/ |
|---|---|---|
| [Passive game diagnostics](build.md#сетевые-события-игры) | [observe_game_network.py](../tools/observe_game_network.py) | `test_game_network.py` |
| ADB, scrcpy, emulator gRPC, video | `adapters/device/capture.py`, `phone.py`, `video.py`, `interfaces/live.py` | `test_phone.py`, `test_capture.py`, `test_emulator.py`, `test_emulator_launcher.py`, `test_live.py` |
| Managed AVD, power, recovery | `adapters/device/managed.py`, `adapters/device/windows.py`, `application/autonomy.py`, `application/device_errors.py`, `application/controller.py`, `interfaces/static/device.js`, [Linux launcher](../tools/emulator.sh), [Windows launcher](../StartEmulator.cmd) | `test_autonomy.py`, `test_windows_avd.py`, `test_emulator_launcher.py`, `test_http.py`, [browser smoke test](../tools/browser_smoke.py) |
| Managed AVD game updates | `adapters/device/play_store.py`, `adapters/vision/entry.py`, `application/autonomy.py` | `test_game_update.py`, `test_autonomy.py`, [browser smoke test](../tools/browser_smoke.py) |

## Tools and interfaces

| Task | Start in [src/rogue_bot](../src/rogue_bot) | Check in tests/ |
|---|---|---|
| Codex fallback | `adapters/codex.py`, `application/recognition.py`, `interfaces/benchmark.py` | `test_codex_bridge.py` |
| Logs, frames, analytics | `adapters/storage/queries.py`, `recording.py`, `journal.py`, `history.py`, `application/session_journal.py`, `interfaces/replay.py`, `application/replay.py`, `application/analytics.py`, `interfaces/report.py` | `test_recording.py`, `test_run_analytics.py`, `test_contracts.py` |
| Launch and resume | `application/controller.py`, `application/launch.py`, `bootstrap/session.py`, `bootstrap/config.py` | `test_activity_launch.py`, `test_dashboard.py` |
| Dashboard, API, CLI | `interfaces/` (SSE in `interfaces/events.py` and `interfaces/static/events.js`, analytics worker in `interfaces/analytics.py`), `application/controller.py`, `application/manual.py`, [locales](../src/rogue_bot/locales) | `test_dashboard.py`, `test_manual.py`, `test_http.py`, `test_locales.py`, [browser smoke test](../tools/browser_smoke.py) |
| Config, setup | `bootstrap/portable.py`, `wizard.py`, `messages.py`, `adapters/installer.py`, [WINDOWS.md](../WINDOWS.md) | `test_portable.py`, `test_portability.py`, `test_contracts.py` |
| Skill imports | [import_skills.py](../tools/import_skills.py) | `test_import_skills.py` |
| Static typing | [pyproject.toml](../pyproject.toml), [CI](../.github/workflows/checks.yml), `adapters/device/screenshot_pb2.pyi` alongside `screenshot.proto` | [Type checks](development.md#static-type-checks), `test_contracts.py`, `test_emulator.py` |
| Build, release | `bootstrap/self_test.py`, [verify_wheel.py](../packaging/verify_wheel.py), [pyproject.toml](../pyproject.toml), [packaging/](../packaging), [.github/workflows/](../.github/workflows) | `test_distribution.py`, [Release checks](development.md#release-checks) |

## Launch profiles

On Linux and Windows, the [Rogue Panel](../.run/Rogue%20Panel.run.xml) configuration runs `uv run --locked rogue-panel` in the IntelliJ IDEA terminal. Make sure `uv` is on the terminal's PATH. Choose the mode and start the bot from the dashboard.

On Linux, [Rogue Panel Emulator](../.run/Rogue%20Panel%20Emulator.run.xml) runs `bash tools/emulator.sh`. On Windows, [Rogue Panel Emulator Windows](../.run/Rogue%20Panel%20Emulator%20Windows.run.xml) runs `StartEmulator.cmd`. Both default to `ROGUE_GPU=host` and support `ROGUE_GPU=swiftshader` on a cold boot. Both use `grpc` with shared memory first and RGB fallback. Both serve the dashboard on port 8766 and start headless `RogueLegend37` on `emulator-5554` on demand. Use a fake AVD for power and recovery tests. Use `bash -n tools/emulator.sh` or `.\StartEmulator.cmd --self-test` for checks without device access. See [Android Emulator](emulator.md) for AVD setup.
