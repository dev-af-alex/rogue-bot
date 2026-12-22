# Rogue Bot — карта проекта для ИИ-агента

Инструкции действуют от корня репозитория. Прочитай строку своей задачи и ближайшие инструкции в затрагиваемых каталогах. Если появится вложенный `AGENTS.md`, его уточнения действуют в его поддереве. Обновляй эту карту вместе с изменением путей или команд.

## С чего начать

Проверь `git status --short --branch`. Сохрани чужие изменения. Основной пакет находится в [src/rogue_bot](src/rogue_bot). [README](README.md) описывает поведение программы, [руководство разработчика](docs/development.md) — устройство проекта и проверку изменений.

| Задача | Открой в пакете | Проверь в tests/ |
|---|---|---|
| Выбор действия, навык, событие | `domain/decisions.py`, `domain/strategy.py`, `domain/events.py`, `application/skills.py` | `test_bot.py`, `test_local.py` |
| Adventure, Elite, переходы, продолжение | `domain/modes.py`, `domain/series.py`, `adapters/vision/entry.py`, `application/session.py` | `test_modes.py`, `test_join.py` |
| OCR, экран, мини-игра | `adapters/vision/`, `domain/miner.py`, `application/miner.py` | `test_ocr_events.py`, `test_local.py`, `test_miner.py`, `test_lucky_treasure.py` |
| ADB, scrcpy, видео | `adapters/device/`, `interfaces/live.py` | `test_phone.py`, `test_capture.py`, `test_live.py` |
| Резервное распознавание Codex | `adapters/codex.py`, `application/session.py`, `interfaces/benchmark.py` | `test_codex_bridge.py` |
| Журнал, кадры, статистика | `adapters/storage/`, `application/replay.py`, `application/analytics.py`, `interfaces/report.py` | `test_recording.py`, `test_run_analytics.py`, `test_contracts.py` |
| Панель, API, CLI | `interfaces/`, `application/controller.py` | `test_dashboard.py`, `test_http.py`, [браузерный сценарий](tools/browser_smoke.py) |
| Настройки и установка | `bootstrap/`, [WINDOWS.md](WINDOWS.md) | `test_portable.py`, `test_portability.py`, `test_contracts.py` |
| Сборка и выпуск | [pyproject.toml](pyproject.toml), [packaging/](packaging), [.github/workflows/](.github/workflows) | [Проверка поставки](docs/development.md#поставка) |

## Команды из корня

Используй Python 3.14 и uv. После изменения зависимостей выполни `uv lock` и проверь изменения `uv.lock`.

```sh
uv sync --locked
uv run --locked python -m unittest tests.test_modes
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked rogue-panel --self-test
```

Первая команда тестирования — пример точечного запуска. Для изменений интерфейса выполни также браузерный сценарий по руководству разработчика. В отчёте укажи, что проверено, где использовалась имитация и что осталось непроверенным.

Команды пакета описаны в [pyproject.toml](pyproject.toml). Для анализа журнала используй `uv run --locked rogue-report`, `uv run --locked rogue-replay` и `uv run --locked rogue-benchmark` с путём к папке серии.

## Границы изменений

- В `domain/` используй стандартную библиотеку и переданные данные. Внешние вызовы изолируй в адаптерах. CLI и панель разделяют один сценарий запуска.
- При исправлении ошибки сначала воспроизведи её тестом. Проверяй и выбранное действие, и условия его отмены. При изменениях проверь порядок распознавания и условия в `adapters/vision/verification.py`. Сохраняй контроль фокуса, свежести кадра и стоимости.
- Для разработки используй временные каталоги и имитацию устройства. Запуск серии, ввод на реальном телефоне и отправка кадров в Codex требуют явного запроса пользователя. `rogue-benchmark` с флагом `--model` отправляет изображения и расходует лимиты.
- Не включай в Git и сборки снимки, журналы, ключи ADB, профили Codex и личные настройки. Не очищай пользовательские каталоги ради тестов. Релиз публикуй только по явной задаче.
