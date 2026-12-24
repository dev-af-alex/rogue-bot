# Rogue Bot · архитектура и запуск на Linux и Windows

Документ описывает исходники версии `1.1.0` на коммите `3dbb1b9`. Для продолжения разработки на Windows сначала проверьте, что этот коммит есть в вашей ветке. Версия в имени Portable ZIP сама по себе этого не гарантирует.

**Первый этап на Windows** — открыть игру в уже запущенном Android Emulator, получить кадр 1272×2772 через gRPC и показать его в панели. После этого можно независимо переносить запуск, восстановление и выключение виртуального устройства (AVD).

[Сценарии](#сценарии) · [Компоненты](#компоненты) · [Зависимости](#зависимости) · [Linux](#linux) · [Windows](#windows) · [Данные](#данные) · [Перенос на Windows](#перенос-на-windows)

## Сценарии

| Сценарий | Как запустить | Что управляет устройством |
|---|---|---|
| Телефон, Linux или Windows из исходников | `uv run --locked rogue-panel`, на Windows также [Start.cmd](../Start.cmd) | Пользователь открывает игру. Бот получает видео через scrcpy и отправляет команды через ADB |
| Телефон, Windows x64 Portable | Распаковать ZIP целиком и запустить `RogueBot.exe` | Мастер проверяет инструменты и подключение. Подробности в [WINDOWS.md](../WINDOWS.md) |
| Эмулятор, Linux с управлением из панели | [Rogue Panel Emulator](../.run/Rogue%20Panel%20Emulator.run.xml) или `bash tools/emulator.sh` | Панель запускает AVD по требованию. Полный цикл проверен на Ubuntu с NVIDIA |
| Эмулятор, запущенный отдельно | Задать `ANDROID_SERIAL` и `ROGUE_CAPTURE`, затем запустить обычную панель | Пользователь запускает и останавливает AVD. Захват gRPC проверен на Linux и Windows. См. [результаты проверки Windows](#проверка-трансляции-на-windows) |

Обычная панель слушает [127.0.0.1:8765](http://127.0.0.1:8765), профиль эмулятора использует [127.0.0.1:8766](http://127.0.0.1:8766). Порт задаёт адрес панели. Управление AVD включает отдельная настройка, доступная сейчас только на Linux. Открытие страницы не начинает серию.

## Компоненты

Rogue Bot работает локально. Сервер панели, обработчик серии, распознавание и клиент захвата работают в одном процессе Python. Браузер, ADB и эмулятор работают отдельно. Приложение хранит данные в SQLite на диске и обходится без отдельного сервера БД, очереди сообщений и сборщика JavaScript.

```mermaid
flowchart TB
    Browser["Браузер · HTML / CSS / JS"] <-->|"HTTP на 127.0.0.1"| API["FastAPI / Uvicorn"]
    API --> Control["Controller · состояние и команды"]
    Control --> Device["ManagedAVD · Linux"]
    Device -->|"запуск и выключение"| Android["Android · игра"]
    Control --> Worker["Run · цикл серии"]
    CLI["rogue-bot · CLI"] --> Worker
    Android -->|"gRPC, scrcpy или снимок ADB"| Frames["Источник кадров"]
    Frames --> Vision["OpenCV + Tesseract"]
    Vision -->|"наблюдение"| Worker
    Worker <-->|"правила и состояние"| Domain["domain · Series и решения"]
    Worker --> Verify["Повторная проверка"]
    Frames --> Verify
    Verify -->|"разрешённое действие"| Input["Phone · ADB"]
    Input --> Android
    Worker --> Journal[("run.db и PNG")]
    API -->|"история и аналитика"| Journal
    Frames -->|"видео по запросу"| API
    API --> Manual["Ручное управление"]
    Manual -->|"после передачи управления"| Input
```

Схема показывает движение данных. Фактические вызовы координируют `Controller` и `Run`. Например, решение об отправке нажатия после проверки принимает `Run`. Модуль распознавания сам ввод не отправляет.

| Ответственность | Где искать | Важная граница |
|---|---|---|
| Запуск и конфигурация | [launcher.py](../src/rogue_bot/bootstrap/launcher.py), [config.py](../src/rogue_bot/bootstrap/config.py), [preflight.py](../src/rogue_bot/bootstrap/preflight.py) | Точки входа объявлены в [pyproject.toml](../pyproject.toml). Диагностика запускается отдельно от серии |
| Панель и API | [dashboard.py](../src/rogue_bot/interfaces/dashboard.py), [index.html](../src/rogue_bot/interfaces/index.html), [static/](../src/rogue_bot/interfaces/static/) | `panel.js` опрашивает состояние. `launch.js` отвечает за форму, `monitor.js` за ход серии и оповещения, `device.js` за AVD. Просмотр, ввод, журнал и аналитика разделены |
| Сеанс | [controller.py](../src/rogue_bot/application/controller.py), [session.py](../src/rogue_bot/application/session.py), [cli.py](../src/rogue_bot/interfaces/cli.py) | Панель создаёт рабочий поток. CLI и панель используют общие проверки и `create_run()`. CLI ожидает уже готовое устройство |
| Правила игры | [domain/](../src/rogue_bot/domain/), [skills.py](../src/rogue_bot/application/skills.py) | `Series` хранит фазу и счётчик. `decisions.py`, `strategy.py` и правила режимов работают с наблюдениями и каталогом навыков без доступа к ОС |
| Распознавание | [vision/](../src/rogue_bot/adapters/vision/), [verification.py](../src/rogue_bot/adapters/vision/verification.py) | `entry.py` проверяет меню, `screens.py` распознаёт игровые экраны. Для рыбалки и шахты есть отдельные детекторы |
| Устройство и видео | [phone.py](../src/rogue_bot/adapters/device/phone.py), [capture.py](../src/rogue_bot/adapters/device/capture.py), [live.py](../src/rogue_bot/interfaces/live.py) | `Phone` привязан к серийному номеру. Потоковый источник разделяется между распознаванием и просмотром внутри процесса |
| Управление и восстановление | [managed.py](../src/rogue_bot/adapters/device/managed.py), [autonomy.py](../src/rogue_bot/application/autonomy.py), [manual.py](../src/rogue_bot/application/manual.py) | Системные команды выполняет адаптер. Приложение определяет, когда безопасно переподключиться или передать ввод человеку |
| Журнал и анализ | [storage/](../src/rogue_bot/adapters/storage/), [analytics.py](../src/rogue_bot/application/analytics.py), [replay.py](../src/rogue_bot/application/replay.py) | Записи SQLite позволяют восстановить ход серии и проверить решения. Набор сохранённых PNG зависит от настроек |

### Один шаг серии

1. `Phone` проверяет, что на переднем плане Rogue Legend, и запрашивает свежий кадр. Распознавание использует исходные **1272×2772**. Для областей OCR и большинства автоматических нажатий используется логическая сетка 318×693 с масштабом 4. Ручной ввод передаёт координаты исходного экрана.
2. `Run` выбирает детектор по режиму и фазе. Локальное распознавание возвращает наблюдение, например меню, магазин или выбор навыка. Правила определяют действие и точку нажатия.
3. Перед вводом бот получает ещё один кадр. Он проверяет ожидаемый экран, а в соответствующих сценариях также стоимость, баланс и подтверждение. Смена поколения потока делает старый кадр недействительным.
4. [Журнал](../src/rogue_bot/adapters/storage/journal.py) фиксирует намерение в `inputs`. После проверки паузы и остановки команда уходит через ADB. Итог шага и отметка `completed` записываются одной транзакцией. Неизвестный результат команды блокирует автоматический повтор и возобновление из этого журнала.
5. Для Adventure и Elite фазы идут от `initial` к `playing`, затем к `returning`. Победа или поражение увеличивает счётчик завершённых забегов. После возврата в меню бот начинает следующий забег в пределах лимита либо записывает `done`.

### Захват, просмотр и ввод

| `ROGUE_CAPTURE` | Путь кадра | Ограничения |
|---|---|---|
| `scrcpy` по умолчанию | [scrcpy-server 3.3.4](../src/rogue_bot/adapters/device/scrcpy.py) → H.264 → PyAV → BGR | Сервер передаётся по ADB. Единственная поправка к размеру потока — восстановление 1272×2768 до 1272×2772 |
| `grpc` | [streamScreenshot](../src/rogue_bot/adapters/device/emulator.py) → RGBA в общей памяти → BGR | Для локального AVD. Если общая память недоступна или меняется при чтении, буфер сбрасывается и клиент запрашивает RGB по тому же каналу |
| `grpc-rgb` | RGB внутри сообщения gRPC → BGR | Позволяет отдельно проверить соединение без отображения файла в память |
| `adb` | Отдельный снимок через `screencap` | Диагностика распознавания. Просмотр при этом использует scrcpy. Для Fishing Journey нужен потоковый режим |

Для эмулятора отрисовка Android (`-gpu`), получение кадров (gRPC) и кодирование трансляции (NVENC или x264) выполняют разные задачи. Панель кодирует H.264 из кадров gRPC только при открытой трансляции. При `ROGUE_NVENC=1` сначала пробует NVENC, при ошибке переключается на x264. Бот продолжает получать кадры при выключенной трансляции.

При захвате через gRPC один зритель может запросить ручное управление в панели. Во время серии рабочий поток сначала подтверждает паузу. Вне серии панель захватывает блокировку устройства. Сервер проверяет активную сессию просмотра, номер и свежесть показанного кадра, устройство и фокус игры. Жесты передаются через ADB. Закрытие трансляции отзывает ручной ввод и сохраняет паузу. Выбранные вручную навыки не попадают в журнал автоматически. Формат потока описан в [руководстве разработчика](development.md#android-emulator-capture).

## Зависимости

| Когда нужны | Что установить или подготовить |
|---|---|
| Запуск из исходников | Git для получения кода, Python 3.14.x и uv в `PATH`. В [CI](../.github/workflows/checks.yml) используется uv 0.14.0. В корне выполнить `uv sync --locked` |
| Любое управление игрой | Android Platform-Tools с ADB, английская версия Rogue Legend, портретный экран 1272×2772. На телефоне нужны отладка по USB и авторизация компьютера |
| Распознавание | Tesseract с CLI и `eng.traineddata`. В режиме `auto` используется нативная библиотека при её наличии, иначе вызывается CLI. Проверка `--list-langs` требует исполняемый файл даже при нативном OCR |
| Просмотр | Chrome или Edge с WebCodecs и декодированием H.264. Для scrcpy из исходников при первом запуске нужен доступ к GitHub для загрузки сервера с проверкой SHA-256. Установка настольного клиента scrcpy необязательна |
| Только эмулятор | Android SDK с Emulator и Platform-Tools, образ Google Play, настроенный AVD и аппаратная виртуализация. Для установки игры нужен доступ к Google Play |
| Только резервное распознавание Codex | Codex CLI и вход через ChatGPT. По умолчанию распознавание локальное. При разрешении [адаптер](../src/rogue_bot/adapters/codex.py) передаёт отдельный уменьшенный кадр с закрытой верхней полосой. Это расходует квоту |
| Разработка и сборка | Группа `dev` содержит Ruff и HTTPX, `browser` добавляет Playwright. Группа `windows` нужна для сборки PyInstaller. Инструменты сборки Portable перечислены ниже |

Прямые зависимости Python собраны в [pyproject.toml](../pyproject.toml), точные версии и транзитивные зависимости закреплены в [uv.lock](../uv.lock). FastAPI, Starlette, Uvicorn и AnyIO обслуживают панель. Pydantic проверяет параметры. NumPy и OpenCV обрабатывают изображения, PyAV работает с видео, grpcio и protobuf обеспечивают клиент эмулятора. SQLite входит в Python. Сгенерированный [screenshot_pb2.py](../src/rogue_bot/adapters/device/screenshot_pb2.py) хранится в репозитории. Компилятор protobuf нужен при изменении схемы.

### Профиль AVD для воспроизведения

Параметры взяты из работающей Linux-конфигурации. Значения памяти, плотности и версий служат ориентиром для первого сравнения на Windows.

| Параметр | Значение |
|---|---|
| Имя, консоль, ADB, gRPC | `RogueLegend37`, `5554`, `emulator-5554` (порт ADB `5555`), `8554` |
| Образ | Android 17, API 37.0, Google Play x86_64, ревизия 7. Идентификатор SDK `system-images;android-37.0;google_apis_playstore;x86_64` |
| Экран | `hw.lcd.width=1272`, `hw.lcd.height=2772`, `hw.lcd.density=480` |
| Ресурсы гостевой ОС | 4 виртуальных ядра, 4096 МБ RAM, раздел данных 16 ГБ |
| Проверенные инструменты | Android Emulator 37.3.10, Platform-Tools 37.0.3 |

В [Device Manager](https://developer.android.com/studio/run/managing-avds) выберите профиль и образ с Play Store. Пометка Google APIs сама по себе не подтверждает наличие магазина. Первый запуск выполните с окном. Войдите в Google Play, установите игру из магазина, пройдите первоначальную настройку и откройте Adventure на английском. При переносе создайте AVD заново и проверьте размер через ADB.

Для ускорения виртуальной машины проверьте VT-x или AMD-V/SVM в прошивке, доступ к KVM на Linux либо компонент Windows Hypervisor Platform (WHPX) на Windows. Команда `emulator -accel-check` должна сообщить о доступном гипервизоре. См. [инструкции Android по ускорению](https://developer.android.com/studio/run/emulator-acceleration).

## Linux

Для запуска из исходников на Ubuntu установите uv, Python 3.14 и пакеты `adb`, `tesseract-ocr`, `tesseract-ocr-eng`. Если уже используете SDK, можно брать ADB из `platform-tools`. [OCR](../src/rogue_bot/adapters/vision/ocr.py) отдаёт приоритет локальной копии в `.ocr/usr`, если такой каталог существует.

```bash
uv sync --locked
uv run --locked rogue-doctor --offline
uv run --locked rogue-panel --self-test
```

**Телефон.** Откройте игру, проверьте `adb devices`, выполните `uv run --locked rogue-doctor`, затем `uv run --locked rogue-panel`. Если видны несколько устройств, задайте `ANDROID_SERIAL` в той же оболочке.

**Управляемый эмулятор.** [Сценарий запуска](../tools/emulator.sh) ожидает Bash, пользовательскую сессию systemd, `systemd-run`, `systemctl`, доступ к `/proc`, стандартные утилиты Linux и SDK в `ANDROID_HOME` либо `~/Android/Sdk`. Выберите один профиль.

| Профиль | Команды |
|---|---|
| Программный рендеринг без подготовки NVIDIA | `ROGUE_GPU=swiftshader bash tools/emulator.sh` |
| Проверенный профиль Ubuntu с NVIDIA | Один раз на версию драйвера выполнить `bash tools/emulator.sh --prepare`. Затем `bash tools/emulator.sh` или конфигурация IDEA **Rogue Panel Emulator** |
| Только AVD без панели | `bash tools/emulator.sh --avd-only` с выбранным `ROGUE_GPU` |

Профиль `host` по умолчанию рассчитан на Mesa Zink, Vulkan и пакет `libnvidia-compute-595-server:amd64`, совпадающий с загруженным модулем ядра. Подготовка использует `dpkg-query`, `apt-get download` и `dpkg-deb` для получения подходящих библиотек GL, encode и decode в пользовательский кэш. На другой видеокарте начните со SwiftShader. При смене профиля перезапустите панель и выполните холодный запуск AVD.

Скрипт запуска панели задаёт `ROGUE_MANAGED_AVD=1`, `ANDROID_SERIAL=emulator-5554` и `ROGUE_CAPTURE=grpc`. При старте серии служба `roguelegend37-avd` поднимает эмулятор без окна и снимков быстрого запуска. Перед выключением адаптер сверяет имя AVD, порт и аргументы процесса службы. Следующий запуск ждёт освобождения имени службы. Для диагностики доступны `systemctl --user status roguelegend37-avd` и `journalctl --user -u roguelegend37-avd`.

## Windows

### Разработка из исходников

Для переноса эмулятора используйте **Windows x64, исходники и два окна PowerShell**. Все команды выполняются из корня проекта. Сначала установите Git, uv, Python 3.14 x64 и Tesseract с английским языком. При запуске из исходников бот ищет `Tesseract-OCR\tesseract.exe` в каталоге проекта, затем в `%ProgramFiles%`, затем использует `PATH`. Для нативного OCR нужны совместимые DLL рядом с исполняемым файлом.

```powershell
git log -1 --oneline
git branch --contains 3dbb1b9
uv sync --locked
uv run --locked python --version
uv run --locked rogue-doctor --offline
uv run --locked rogue-panel --self-test
```

Проверьте, что текущая ветка содержит `3dbb1b9`. Установите Android SDK и создайте [AVD с Google Play](#профиль-avd-для-воспроизведения). Если SDK расположен нестандартно, задайте `ANDROID_HOME` в обоих окнах PowerShell.

**Окно 1.** Проверьте ускорение, наличие устройства и запустите эмулятор с видимым окном. Закройте ранее запущенный экземпляр этого AVD перед запуском команды.

```powershell
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$emulator = Join-Path $sdk 'emulator\emulator.exe'
& $emulator -accel-check
& $emulator -list-avds
& $emulator -avd RogueLegend37 -port 5554 -grpc 8554 -grpc-use-token -gpu host -no-snapshot -no-audio -no-metrics
```

Для первого теста сохраните окно, чтобы видеть загрузку Android и сообщения магазина. При проблемах с графикой отдельно попробуйте `-gpu swiftshader`. См. [параметры Android Emulator](https://developer.android.com/studio/run/emulator-commandline).

**Окно 2.** Откройте игру в эмуляторе и оставьте её на переднем плане. Переменные ниже действуют только в текущем PowerShell и порождённых процессах. Управляемый профиль Linux на Windows отключён.

```powershell
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$env:PATH = (Join-Path $sdk 'platform-tools') + ';' + $env:PATH
$env:ANDROID_SERIAL = 'emulator-5554'
$env:ROGUE_CAPTURE = 'grpc'
Remove-Item Env:ROGUE_MANAGED_AVD -ErrorAction SilentlyContinue
adb devices
adb -s $env:ANDROID_SERIAL emu avd name
adb -s $env:ANDROID_SERIAL shell wm size
adb -s $env:ANDROID_SERIAL shell wm density
uv run --locked rogue-doctor
```

Ожидаются `RogueLegend37`, размер 1272×2772 и успешные проверки ADB, OCR, фокуса и кадра. Если диагностика прошла, выполните в этом же окне `uv run --locked rogue-panel --port 8766`. Откройте **Включить трансляцию**, проверьте изображение и закройте поток. Для этой проверки не требуется запуск серии. Управление питанием в таком режиме отсутствует.

Если gRPC не работает, проверьте по очереди следующие границы.

| Симптом | Что проверить |
|---|---|
| ADB не видит AVD или видит несколько устройств | Сверьте `adb devices`, `ANDROID_SERIAL` и путь к исполняемому файлу. [Поиск ADB](../src/rogue_bot/bootstrap/portable.py) также проверяет `platform-tools\adb.exe` рядом с приложением |
| Ошибка `grpc_device` | [Клиент](../src/rogue_bot/adapters/device/emulator.py) ожидает в `%LOCALAPPDATA%\Temp\avd\running` ровно один подходящий `pid_*.ini`. Сверьте фактический каталог SDK, в том числе при перенаправленном `TEMP`. Сопоставляются имя AVD, порты 5554 и 5555, порт gRPC и наличие токена. Не публикуйте содержимое файла |
| Не работает общая память | Повторите `rogue-doctor` с `$env:ROGUE_CAPTURE = 'grpc-rgb'`. В Windows клиент создаёт именованное отображение `SHM_<handle>`, в Linux использует временный файл. При пустом или изменившемся во время чтения буфере клиент сбрасывает кадры и переходит на RGB. Проверьте предупреждения в терминале |
| Кадр получен, но трансляция не открывается | Проверьте Chrome или Edge с H.264, единственную вкладку просмотра и запуск панели с `$env:ROGUE_NVENC = '0'`. Для проверки NVENC задайте `'1'`, перезапустите панель и проверьте фактический кодировщик |
| Панель доступна, но кнопки питания отсутствуют | Это ожидаемо для обычного запуска. Порт 8766 и захват gRPC сами по себе не создают системный адаптер |

### Проверка без окна

Остановите панель через Ctrl+C и закройте окно AVD. В первом PowerShell повторите команду запуска эмулятора с дополнительным флагом `-no-window`. Во втором проверьте имя устройства и дождитесь, пока вторая команда вернёт `1`.

```powershell
adb -s $env:ANDROID_SERIAL emu avd name
adb -s $env:ANDROID_SERIAL shell getprop sys.boot_completed
```

Если это ваш `RogueLegend37`, откройте игру через ADB. Дождитесь загрузки игры, затем повторите диагностику и проверку трансляции.

```powershell
adb -s $env:ANDROID_SERIAL shell am start -W -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n com.pockethaven.roguelegend/com.pockethaven.pocketroll.GameActivity
uv run --locked rogue-doctor
uv run --locked rogue-panel --port 8766
```

После теста остановите панель через Ctrl+C. Повторно сверьте имя AVD и завершите свой экземпляр командой `adb -s emulator-5554 emu kill`. Для работы с телефоном откройте новую оболочку без переменных профиля эмулятора. Обычный [Start.cmd](../Start.cmd) запускает проект через uv и наследует окружение.

### Проверка трансляции на Windows

На Windows x64 с WHPX проверены Android Emulator 37.1.11, образ Google Play x86_64 API 37.1 ревизии 8 с размером страницы 16 КБ, `-gpu host` и экран 1272×2772 при 480 dpi. После установки из Google Play игра запустилась на `RogueLegend37` с окном и после холодного старта с `-no-window`. В обоих случаях `rogue-doctor` прошёл для `grpc` и `grpc-rgb`. Цвета сверены с ADB. Chrome 159 декодировал H.264 (x264) и отображал последовательные кадры игры 1272×2772 на панели. Без окна также подтверждён NVENC с `grpc-rgb`. После отключения трансляции панель освобождала поток.

Фокус и размер кадра могут пройти проверку ещё на однотонном экране загрузки. Дождитесь появления цветного изображения игры в панели. Если экран остаётся однотонным, сравните его с ADB и проверьте, что на переднем плане `GameActivity`. При проверке без окна изображение появилось после возврата с рабочего стола Android в игру. Серия для проверки не запускалась.

В этой конфигурации для повторного запуска используйте `$env:ROGUE_CAPTURE = 'grpc-rgb'`. В режиме `grpc` эмулятор возвращал метаданные кадра, но именованный буфер оставался нулевым. Клиент автоматически переходил на RGB по тому же авторизованному каналу. Работа RGBA через общую память на этой версии не подтверждена.

### Portable и локальная сборка

В готовом ZIP оставьте `_internal` рядом с `RogueBot.exe`. Отдельные установки Python и uv не нужны. [Мастер](../src/rogue_bot/bootstrap/wizard.py) извлекает проверенные инструменты и модель OCR, может получить ADB после принятия условий Google и отдельно поддерживает вход в Codex. Сам Android Emulator, образ Google Play, игровой аккаунт и AVD в комплект не входят.

Для сборки нужны uv, Python 3.14 x64, Git, CMake и Visual Studio с инструментами C++. [Build.cmd](../Build.cmd) создаёт `build\windows-env`, запускает тесты, готовит [OCR](../packaging/build-ocr.ps1) и [внешние компоненты](../packaging/package_windows.py), затем собирает приложение через [PyInstaller](../packaging/RogueBot.spec). Результат находится в `dist`. [Windows CI](../.github/workflows/windows.yml) проверяет ZIP, профиль с кириллицей и восстановление модели OCR. Проверку живого AVD нужно проводить отдельно.

## Данные

| Что | Linux | Windows |
|---|---|---|
| Корень данных | `$XDG_DATA_HOME/rogue-bot` или `~/.local/share/rogue-bot` | `%LOCALAPPDATA%\RogueBot` |
| Поиск gRPC | `$XDG_RUNTIME_DIR/avd/running`, без переменной — `~/.android/avd/running` | `%LOCALAPPDATA%\Temp\avd\running` по текущему коду |
| Инструменты | Кэш NVIDIA в `$XDG_CACHE_HOME/rogue-bot` или `~/.cache/rogue-bot` | Portable распаковывает инструменты в подкаталог `tools` корня данных |

В корне данных находятся [config.toml](config.example.toml), блокировка `phone.lock` и `series/<идентификатор>/`. Настройки применяются в порядке возрастания приоритета — встроенные значения, TOML, переменные `ROGUE_*`, параметры CLI или формы. Разрешение отправлять кадры в Codex задаётся для конкретного запуска. В репозиторий не переносят рабочие настройки, ADB-ключи, токены, профили, образы AVD, кадры и журналы.

Серия хранит `run.db` (SQLite с WAL), `recording.json`, выбранные PNG 636×1386 и при сбое `errors.log`. В таблице `log` записаны наблюдения и действия, в `inputs` — отправка и завершение ввода, в `timing` и `ocr_timing` — измерения. Режим `context` по умолчанию сохраняет решения и до 12 секунд контекста перед сбоем. Для анализа из исходников передайте путь к каталогу серии команде `uv run --locked rogue-report` или `uv run --locked rogue-replay`.

## Перенос на Windows

### Что можно сохранить

Контроллер уже принимает устройство через параметр `device`. [Фабрика панели](../src/rogue_bot/interfaces/dashboard.py) вызывает `managed.configured()`. Сегодня эта функция при `ROGUE_MANAGED_AVD=1` требует Linux, серийный номер `emulator-5554` и gRPC. [Адаптер Linux](../src/rogue_bot/adapters/device/managed.py) опирается на Bash, systemd и проверку аргументов процесса через `/proc`.

Рекомендуемая граница переноса — оставить общий контракт операций, а системную реализацию выбирать в фабрике. Следующая таблица описывает контракт существующего кода и предложения для Windows.

| Операция | Что должна обеспечить реализация Windows |
|---|---|
| `inspect()` и `snapshot(details)` | Различать выключенное, загружающееся, чужое и недоступное устройство, рабочий стол, игру и другое приложение. Возвращать `state` и `owned`. Диагностика не должна запускать захват |
| `boot(cancelled)` | Найти `emulator.exe` и SDK, передать аргументы списком с поддержкой пробелов и кириллицы. Ограничить ожидание, поддержать отмену и проверить готовность Android |
| `ensure(cancelled, explicit=...)` | Повторно использовать подходящий AVD. Открывать игру с домашнего экрана. Поверх другого приложения переключаться только по явной команде. Проверить, что фокус принадлежит пакету `com.pockethaven.roguelegend` |
| `shutdown()` и перезапуск | Подтвердить принадлежность процесса, имя AVD и порт. Одного PID недостаточно. Дождаться исчезновения процесса и освобождения портов. При сомнении оставить устройство включённым |

Панель уже вызывает `GET /device` и `POST /device/{start,stop,restart}`. Для запуска и продолжения есть `POST /start` и `POST /resume/{run_id}` с необязательным `shutdown=true`. `GET /state` передаёт состояние серии, активную команду устройства, ошибки и число восстановлений. Сохраняйте привязку к loopback, проверку Origin и авторизацию gRPC. Не выводите токен в браузер или журнал.

### Порядок работ и критерии приёмки

1. **Подтвердить захват из исходников.** Пройти проверку PowerShell для `grpc` и `grpc-rgb` с окном и без него. Сверить размер, цвет, свежесть кадров, вход в Google Play и запуск игры. Отдельно проверить живую трансляцию.
2. **Реализовать адаптер Windows.** Вынести общие параметры устройства из Linux-реализации, сохранить контроллер, распознавание и правила игры. Проверить холодный запуск, повторное открытие, отмену, рестарт, чужой AVD на 5554 и одновременно подключённый телефон.
3. **Сохранить гарантии восстановления.** Управляемая серия держит `phone.lock` от подготовки до завершения. В Adventure и Elite допускаются две попытки восстановления на запуск с исходным журналом, счётчиками и временем. При несовпадении меню и фазы, неизвестном результате команды или ошибке авторизации нужен человек. Fishing Journey требует отдельной проверки и ручного восстановления.
4. **Адаптировать Portable.** Сейчас `Wizard.ready` требует уже подключённое устройство. Разделить готовность инструментов и готовность запущенного AVD для управляемого режима. Сохранить проверку подключения для телефона. Проверить наличие gRPC, protobuf, статических файлов и DLL в чистой сборке.
5. **Проверить полный цикл.** Начать с тестового устройства и [браузерной проверки](development.md#browser-smoke-test). Реальную серию запускать только после согласования режима, числа забегов и расхода энергии. Проверить завершение с `done`, отсутствие незакрытых `inputs`, выключение только по выбранной опции и сохранение доступа к игре после ошибки.

```powershell
uv run --locked python -m unittest tests.test_autonomy tests.test_emulator tests.test_emulator_launcher tests.test_manual tests.test_live tests.test_http
uv run --locked python -m unittest discover -s tests
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked --group browser playwright install chromium
uv run --locked --group browser python tools/browser_smoke.py
```

**Контрольный результат на Linux.** На Ubuntu и RTX 4070 Ti SUPER серия из двух Adventure прошла от выключенного AVD до автоматического выключения. Оба забега выиграны, расход составил 10 энергии, все 200 команд ввода завершены. Обрыв gRPC и возврат с рабочего стола проверялись отдельно от забегов. Этот результат служит ориентиром для проверки Windows.
