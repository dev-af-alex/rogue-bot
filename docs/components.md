# Компоненты и обмен данными

[Архитектура](architecture.md) · [Запуск](../README.md) · [Проверки](development.md)

Панель FastAPI, рабочий поток серии, распознавание и клиент захвата работают в одном процессе Python. Аналитика по первому запросу запускает отдельный процесс. Браузер, ADB и эмулятор работают отдельно. Журнал SQLite хранится на диске.

```mermaid
flowchart TB
    Browser["Браузер · HTML / CSS / JS"] <-->|"HTTP и SSE на 127.0.0.1"| API["FastAPI / Uvicorn"]
    API --> Control["Controller · состояние и команды"]
    Control --> Device["ManagedAVD · Linux / WindowsAVD · Windows"]
    Device -->|"запуск и выключение"| Android["Android · игра"]
    Control --> Worker["Run · цикл серии"]
    CLI["rogue-bot · CLI"] --> Worker
    Android -->|"gRPC, scrcpy или снимок ADB"| Frames["Источник кадров"]
    Frames --> Vision["OpenCV + Tesseract"]
    Vision -->|"наблюдение"| Worker
    Worker <-->|"правила и состояние"| Domain["domain · активности и решения"]
    Worker --> Verify["Повторная проверка"]
    Frames --> Verify
    Verify -->|"разрешённое действие"| Input["Phone · ADB"]
    Input --> Android
    Worker --> Journal[("run.db и PNG")]
    API -->|"история"| Journal
    API --> Analytics["Процесс аналитики"]
    Analytics --> Journal
    Frames -->|"видео по запросу"| API
    API --> Manual["Ручное управление"]
    Manual -->|"после передачи управления"| Input
```

## Ответственность модулей

| Ответственность | Где искать | Важная граница |
|---|---|---|
| Запуск и конфигурация | [launcher.py](../src/rogue_bot/bootstrap/launcher.py), [config.py](../src/rogue_bot/bootstrap/config.py), [preflight.py](../src/rogue_bot/bootstrap/preflight.py), [сборка сеанса](../src/rogue_bot/bootstrap/session.py), [самопроверка](../src/rogue_bot/bootstrap/self_test.py) | Точки входа объявлены в [pyproject.toml](../pyproject.toml). Диагностика запускается отдельно от серии |
| Панель и API | [dashboard.py](../src/rogue_bot/interfaces/dashboard.py), [index.html](../src/rogue_bot/interfaces/index.html), [static/](../src/rogue_bot/interfaces/static/) | [events.js](../src/rogue_bot/interfaces/static/events.js) получает состояние через SSE и при обрыве опрашивает `/state`. `launch.js` отвечает за форму, `monitor.js` за ход серии и оповещения, `device.js` за AVD. Просмотр, ввод, журнал и аналитика разделены |
| Сеанс | [controller.py](../src/rogue_bot/application/controller.py), [session.py](../src/rogue_bot/application/session.py), [cli.py](../src/rogue_bot/interfaces/cli.py), [launch.py](../src/rogue_bot/application/launch.py) | Панель создаёт рабочий поток. CLI и панель используют общие проверки и `create_run()`. CLI ожидает уже готовое устройство |
| Разбор кадра | [recognition.py](../src/rogue_bot/application/recognition.py), [observations.py](../src/rogue_bot/domain/observations.py) | `RecognitionService` выбирает детектор и ограничивает число обращений к Codex. Распознаватель не отправляет ввод |
| Решение и ввод | [planning.py](../src/rogue_bot/application/planning.py), [actions.py](../src/rogue_bot/application/actions.py) | [Стратегии](../src/rogue_bot/domain/policies.py) реализуют `plan` и `confirm`. `ActionVerifier` проверяет кадр и переход. [Правила повтора](../src/rogue_bot/application/repetition.py) определяют следующий шаг. `ActionExecutor` регистрирует намерение и передаёт [команду](../src/rogue_bot/application/commands.py) [адаптеру устройства](../src/rogue_bot/adapters/device/gestures.py) |
| Правила игры | [domain/](../src/rogue_bot/domain/), [catalog.py](../src/rogue_bot/adapters/catalog.py) | Активность хранит фазу и прогресс. Правила выбора действий работают с наблюдениями и каталогом навыков без доступа к ОС |
| Главный экран и переходы | [home.py](../src/rogue_bot/domain/home.py), [navigation.py](../src/rogue_bot/domain/navigation.py), [worlds.py](../src/rogue_bot/domain/worlds.py) | `Navigator` выбирает следующий шаг входа в кампанию. `OverlayHandler` проверяет допустимые кнопки закрытия. Перед вводом бот повторно проверяет кадр |
| Распознавание | [vision/](../src/rogue_bot/adapters/vision/), [verification.py](../src/rogue_bot/adapters/vision/verification.py) | `entry.py` проверяет меню, `screens.py` задаёт порядок проверок. Для рыбалки и шахты есть отдельные детекторы |
| Устройство и видео | [phone.py](../src/rogue_bot/adapters/device/phone.py), [capture.py](../src/rogue_bot/adapters/device/capture.py), [video.py](../src/rogue_bot/adapters/device/video.py), [live.py](../src/rogue_bot/interfaces/live.py) | `Phone` привязан к серийному номеру. Потоковый источник разделяется между распознаванием и просмотром внутри процесса |
| Управление и восстановление | [managed.py](../src/rogue_bot/adapters/device/managed.py), [autonomy.py](../src/rogue_bot/application/autonomy.py), [manual.py](../src/rogue_bot/application/manual.py) | Системные команды выполняет адаптер. Приложение определяет, когда безопасно переподключиться или передать ввод человеку |
| Журнал и анализ | [session_journal.py](../src/rogue_bot/application/session_journal.py), [запросы](../src/rogue_bot/adapters/storage/queries.py), [запись кадров](../src/rogue_bot/adapters/storage/recording.py), [analytics.py](../src/rogue_bot/application/analytics.py), [replay.py](../src/rogue_bot/application/replay.py) | Записи SQLite позволяют восстановить ход серии и проверить решения. Набор сохранённых PNG зависит от настроек |

## Распознавание

Все пути ниже относятся к [adapters/vision](../src/rogue_bot/adapters/vision/). Вне активного забега кампания сначала проверяет [экран входа](../src/rogue_bot/adapters/vision/entry.py). Рыбалка идёт через [отдельный обработчик](../src/rogue_bot/application/fishing.py).

В [screens.py](../src/rogue_bot/adapters/vision/screens.py) функция `local()` проверяет предложение возрождения, награду и скорость до автоматической игры. Затем проверяет магазин и диалоги. Экран загрузки может скрывать прежний результат. Для оставшихся случаев `board_screen()` проверяет поле, развилки, мини-игры, результаты и карточки. Последний этап — события. Порядок важен, поскольку один кадр может содержать признаки нескольких экранов.

| Где читать | Что распознаёт | Профильный тест |
|---|---|---|
| [combat.py](../src/rogue_bot/adapters/vision/combat.py) | Движение, скорость, бой, раунды, волны, возрождение, результат | [test_combat.py](../tests/test_combat.py) |
| [shops.py](../src/rogue_bot/adapters/vision/shops.py) | Товары, жетоны, маршруты и стабилизация баланса | [test_shop_paths.py](../tests/test_shop_paths.py) |
| [skill_cards.py](../src/rogue_bot/adapters/vision/skill_cards.py) | Слоты, навыки и этапы POWER UP | [test_skill_cards.py](../tests/test_skill_cards.py) |
| [events.py](../src/rogue_bot/adapters/vision/events.py) | Карточки событий, подтверждения потерь и проклятия | [test_event_choices.py](../tests/test_event_choices.py) |
| [minigames.py](../src/rogue_bot/adapters/vision/minigames.py) | Dice Battle, сундуки, награды, вход в шахту и вращение | [test_lucky_treasure.py](../tests/test_lucky_treasure.py) · [test_miner.py](../tests/test_miner.py) |
| [daily_rewards.py](../src/rogue_bot/adapters/vision/daily_rewards.py), [daily_ads.py](../src/rogue_bot/adapters/vision/daily_ads.py) | Магазин, энергия, VIP, квесты и закрытие рекламы | [test_daily_rewards.py](../tests/test_daily_rewards.py) |
| [daily_modes.py](../src/rogue_bot/adapters/vision/daily_modes.py) | Билеты, зачистки и Dungeon Dive | [test_daily_modes.py](../tests/test_daily_modes.py) |
| [daily.py](../src/rogue_bot/adapters/vision/daily.py) | Daily Routine, таймер Patrol, метка и счётчики Quick Patrol, валюта и стоимость | [test_daily.py](../tests/test_daily.py) |
| [fishing.py](../src/rogue_bot/adapters/vision/fishing.py) | Заброс, натяжение, озёра, обмен и награды | [test_fishing.py](../tests/test_fishing.py) · [обмен](../tests/test_fishing_exchange.py) · [награды](../tests/test_fishing_rewards.py) |

Общие операции с пикселями находятся в [pixels.py](../src/rogue_bot/adapters/vision/pixels.py), чтение текста — в [ocr.py](../src/rogue_bot/adapters/vision/ocr.py). Для каждого нового действия проверьте условия отмены в [verification.py](../src/rogue_bot/adapters/vision/verification.py) и взаимодействие детекторов в [test_local.py](../tests/test_local.py).

## Аналитика

Для `GET /analytics` панель по первому запросу запускает один [дочерний процесс](../src/rogue_bot/interfaces/analytics.py). За один проход по журналам он строит общую сводку и отдельные сводки по главам и сериям. Вкладка получает их одним запросом `?views=true` при первом открытии. После нового результата или остановки серии панель запрашивает новый снимок. Открытая вкладка делает это по событию состояния, скрытая откладывает запрос до открытия. Фильтры работают локально. Расчёт и подготовка JSON выполняются отдельно от захвата кадров. При завершении панели дочерний процесс закрывается. При оценке потребления памяти учитывайте его отдельно.
