# Rogue Bot

Automate a series of runs in the English version of Rogue Legend on Android. The tested screen size is 1272×2772 in portrait mode. Local recognition works without an account. Codex fallback is optional.

[Architecture and setup for Linux and Windows (RU)](docs/architecture.md) · [Developer guide](docs/development.md) · [Agent guide](AGENTS.md) · [Example configuration](docs/config.example.toml)

## Windows

[Download the Portable ZIP](https://github.com/dev-af-alex/rogue-bot/releases/latest). Extract **RogueBot-v…-windows-x64.zip** in full and run **RogueBot.exe**. Setup checks Tesseract, helps download ADB from Google and connects your phone. Portable runs without a separate Python or Node.js installation.

See [Windows x64 setup, usage and builds](WINDOWS.md). Use `Start.cmd` to run from source and `Build.cmd` to build locally.

## Start a series

To run from source, install uv, Python 3.14, ADB and Tesseract with English language data. Run `uv sync --locked` from the repository root. See [Linux setup and checks](#linux-setup-and-checks).

Open Adventure on your phone and hide notifications. On Windows, run `RogueBot.exe` or `Start.cmd`. On Linux, run the following command from the project directory after setup.

```bash
uv run --locked rogue-panel
```

The [dashboard](http://127.0.0.1:8765) opens in your browser. Use the language selector in the header to switch between English and Russian. Select a mode and click **Start series**. For Adventure and Elite, choose the number of runs and review the total energy cost first. The bot waits until then to send input to the phone.

- **Elite** defaults to chapter 82. The bot toggles Elite to the right of START and opens Star Challenge. It waits for the chapter list to finish loading and stay stable for 3 seconds before tapping READY. If the dialog does not open, it waits another 3 seconds and retries READY once after verifying the same chapter, button and energy balance. It raises the multiplier to 3× Reward or checks the saved maximum. It verifies the ×15 price and that the + button is disabled. If price or multiplier verification fails, the run cannot start. In both campaign modes, the remaining energy reading is informational. After launch it taps Continue in Level Modifiers. It reselects the same chapter before each attempt. Three starts cost 45 energy.
- **Adventure** costs 5 energy per start. The bot plays the current chapter. If the game advances after a win, the next run uses the new chapter.
- **Fishing Journey** uses one bait per cast during the weekly event. It continues until the bait runs out. See [Fishing Journey](#fishing-journey).

In Adventure and Elite the bot checks the lower-left speed control on the board and during combat. It raises ×1, ×2 or ×3 one step at a time toward **×4**. Each tap requires the same visible multiplier on a fresh frame. The bot leaves an unreadable or dimmed control alone.

The dashboard shows the action log, starts and Codex calls. Pause and Stop control the series launched from the dashboard. Automatic rolls and battles already in progress continue in the game. Closing the tab leaves the bot running. To quit, stop the series and press Ctrl+C in the terminal.

### Fishing Journey

Open Fishing Journey or its lake screen and set the multiplier to ×1. The bot can also open the event from Adventure when it recognizes the two-line label on the right. Choose **Fishing Journey** in the panel or start fishing from the CLI. Fishing uses all available bait, including replacements from the shop. Omit `--runs`.

```bash
uv run --locked rogue-bot --mode fishing --capture scrcpy --release-rare
```

**Release Rare** is checked by default in the panel. In the CLI, add `--release-rare` to enable it. At startup the bot reads the Exchange Shop counter and reserves one exchange for each broken tackle already in stock. For example, with 15/20 exchanges used and two broken tackles, it can let three more Rare fish escape. Each confirmed escape uses one of those chances. The bot declines gem retries and reels in Epic, Legendary and unclassified fish. Once all remaining exchanges are reserved, it reels in Rare fish too.

When the bait runs out, the bot exchanges all eligible broken tackle for Fishing Bait using **Max**. It checks the selected quantity against stock and the remaining event limit, verifies the one-for-one price and checks both balances after purchase. It then uses all replacement bait and repeats until there is no bait left and no further exchange is possible. Disable the option to catch all rarities and skip the shop.

After exhausting the available bait and any enabled exchanges, the bot opens **Tasks**. It checks only the first row, where ready rewards appear. It requires a full progress bar, the bait reward and an explicit Claim or Collect button. It never uses GO or scrolls. After each reward it checks the first row again. The empty list of available rewards was tested on a phone. The claim button and payout flow still need live verification.

The bot then opens **Pass** and taps **Claim All** once, even when the button is grey. In **Packs** it only uses the top **Ad Fishing Pack** with the video icon and an unused daily allowance. It skips paid packs. This flow assumes an active ad skip pass. The bot does not navigate external ads. After checking both menus, it returns to fishing if any bait is available. The next check happens when the new supply and eligible exchanges run out.

This mode requires streaming capture (scrcpy or gRPC) and Android input motionevent support, uses local recognition only and starts from a fresh cast. It verifies both the multiplier and the one-bait button. The bot closes recognized paid retry offers, claims the catch and handles separate milestone rewards without counting another catch. The log shows the current lake and weight goal when recognized. From 60 kg onward the bot tries the forward arrow once per lake, checking again after a milestone or re-entry. If the next lake is locked, fishing continues at the current one. It stops at a confirmed zero bait balance after checking event rewards. The 20-minute safety timer resets after each catch or escape. Pausing during a fight can let the fish escape.

The bot tracks the brightest green stripe on two fresh frames and times the tap for **Perfect**. Timing depends on device latency. The action log shows recognized grades and the estimated distance, icon color, tension, lower stop and hold duration. The bot monitors the gauge throughout each hold. It releases before the predicted peak reaches 92%, allowing for video age, touch latency and an immediate turn to red. It starts the next pull above the lower stop to account for the delay before touch-down. Stale video, lost tracking, pause or stop also end the hold.

The stop suggests rarity at ×1. The observed stops are near 18%, 34% and 50%. The 50% stop is treated as Legendary pending confirmation from a catch. The bot measures tension growth separately for each color during the current catch and uses the same release rate for all rarities. The game automatically moved to Tropical Coast at 60 kg. Fishing with Great Rod was verified there.

### Live view

In Chrome or Edge, click **Start stream**. You can watch without starting a series. **The entire phone screen is visible, including notifications.** The button on the right opens full screen. Click **Stop stream** or close the tab to stop viewing. Stopping a series leaves live view on.

Use one tab with WebCodecs and H.264 support. When running from source, the first scrcpy session downloads [scrcpy-server 3.3.4](https://github.com/Genymobile/scrcpy/releases/tag/v3.3.4) to `downloads` in the data directory and verifies SHA-256. Windows Portable includes the server. The scrcpy desktop app is optional.

### Frame capture

By default, the bot and dashboard share one scrcpy video stream per process with audio and control disabled. Starting a series activates capture even with live view off. The connection closes once both the series and live view end. The CLI works independently of the dashboard.

After SPIN in Lucky Treasure, the bot watches the stream for a reward for up to 9 seconds, skipping OCR on intermediate frames. It taps the empty space below the reward only after verifying the text. If no signal appears, normal recognition resumes.

For scrcpy, PyAV decodes H.264 at up to 20 fps and 16 Mbps. For a 1272×2772 screen, the encoder may output 1272×2768. The bot restores the height to 2772 with Lanczos interpolation before analysis and rejects other sizes. Each step needs a fresh frame plus a separate frame for pre-input verification. A disconnect clears buffered data. If a fresh frame is unavailable, the series stops. ADB checks the foreground app, taps and scrolls.

The bot never records the video stream or sends it to Codex. Logs and fallback recognition use individual 636×1386 frames. For diagnostics on Linux, run `ROGUE_CAPTURE=adb uv run --locked rogue-panel` or add `--capture adb` to `rogue-bot`. This switches recognition alone to ADB screenshots. The bot never switches automatically between scrcpy, gRPC and ADB.

### Android Emulator

Use an Android 17 Google Play AVD named `RogueLegend37` with the game installed and a **1272×2772** portrait display. Keep the emulator and the dashboard local.

#### Headless launcher on Windows

From the source checkout, run [StartEmulator.cmd](StartEmulator.cmd) or the IDEA configuration [Rogue Panel Emulator Windows](.run/Rogue%20Panel%20Emulator%20Windows.run.xml). Set `ANDROID_HOME` if the SDK is outside `%LOCALAPPDATA%\Android\Sdk`. The [dashboard](http://127.0.0.1:8766) uses `emulator-5554` and authenticated `grpc-rgb` capture.

Click **Start emulator** to boot Android and open the game without starting a series. Use **Open game** to return from Android Home. Close the stream and expand **Device** to restart or shut down the AVD. Stop the AVD before closing the panel if you want to use these controls. A new panel can reuse a matching AVD but cannot shut down an instance it did not launch.

#### Headless launcher on Linux

The [launcher](tools/emulator.sh) targets a systemd user session with the Android SDK in `$ANDROID_HOME` or `~/Android/Sdk`. The GPU profile was tested on Ubuntu with `libnvidia-compute-595-server:amd64`, Mesa Zink and an RTX 4070 Ti SUPER. Prepare matching NVIDIA graphics and codec libraries once per driver version. This downloads packages into the user cache without installing system packages.

```sh
bash tools/emulator.sh --prepare
bash tools/emulator.sh
```

For subsequent launches use [Rogue Panel Emulator](.run/Rogue%20Panel%20Emulator.run.xml) in IntelliJ IDEA or the second command. It serves the [emulator dashboard](http://127.0.0.1:8766) with `ANDROID_SERIAL=emulator-5554` and `ROGUE_CAPTURE=grpc`. Opening the dashboard leaves a powered-off AVD off.

1. Choose **Adventure** and the number of runs. Check the total energy. **Without Codex** is on by default.
2. Optionally select **Shut down the emulator after a successful series** under **Device**. This applies to one launch or resume. It requires a completed journal, including the final return to the menu. Defeats count as finished runs. Errors, manual stops and closing the browser leave the emulator available for inspection.
3. Click **Start series**. The panel starts the headless AVD if needed, opens the game from Android Home and waits for a recognized screen. An existing game stays open. Use **Start emulator** to inspect the device before beginning a series, or **Open game** if another app is in front.
4. Expand **Device** for the renderer, display size, connection recoveries and capture statistics. The rate counts frames received during the last second. Age is measured from the emulator timestamp. The panel shows the active transport (`grpc-mmap` or `grpc-rgb`), buffer resets, overwritten frames and RGB fallbacks since the current stream started. Checking diagnostics alone never starts a stream. Enable browser alerts here or during a run. Keep the tab open to receive them.
5. For manual shutdown or restart, stop the series and close the stream. Power controls apply only to the matching `roguelegend37-avd` user service. Restart can lose unsaved progress.

The managed panel allows two automatic recovery attempts per launch for transient capture or foreground failures during Adventure and Elite. It keeps the worker, journal, run count and original time budget. If the game closes to Android Home it tries to reopen it. The bot must recognize a compatible screen before proceeding. A menu in place of an unfinished run, an unknown input outcome or a changed device requires intervention. Check **Start stream** and the action log. Use **Resume previous series** only after restoring the correct game screen. Fishing gestures require manual recovery.

**Game updates.** When opening or restarting the emulator, opening the game or preparing a new Adventure or Elite series, the managed panel handles the English **New Update** prompt. It checks the Rogue Legend listing in Google Play, taps **Update** once, waits up to five minutes for a higher installed version and reopens the game. Android and Google Play must use English. The panel declines Rogue Legend's notification request. Other permission prompts require manual handling.

You can watch the stream during the check. **Stop checking** (or **Stop** during series preparation) stops further automation. Google Play may finish an installation already in progress. Once the check has stopped or failed and no series is active, you can use **Take control** on the verified Rogue Legend listing in Google Play, including its bottom sheet. Tap **Update** and wait for **Play** to reopen the game. Joining, resuming, connection recovery during play and Fishing Journey never initiate an update.

For the device alone use `bash tools/emulator.sh --avd-only`. To stop it after closing the panel, run `systemctl --user stop roguelegend37-avd`. For software rendering on the next cold boot, run `ROGUE_GPU=swiftshader bash tools/emulator.sh` (no NVIDIA preparation needed). For CPU video encoding with GPU rendering, set `ROGUE_NVENC=0` when starting the panel.

#### Manual setup on other Linux configurations

Start the local AVD with token authentication. Omit `-no-window` for a desktop window.

```sh
~/Android/Sdk/emulator/emulator -avd RogueLegend37 -port 5554 -grpc 8554 -grpc-use-token -no-snapshot -no-audio -no-metrics -no-window -gpu host
```

In another terminal, explicitly select the emulator, open the game and check the foreground and frame size without tapping.

```sh
export ANDROID_SERIAL=emulator-5554 ROGUE_CAPTURE=grpc
adb -s "$ANDROID_SERIAL" shell am start -W -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n com.pockethaven.roguelegend/com.pockethaven.pocketroll.GameActivity
uv run --locked rogue-doctor
uv run --locked rogue-panel --port 8766
```

For the CLI, use the same environment or pass `--capture grpc` with `ANDROID_SERIAL` set. The bot matches the AVD name and ports against the emulator's local discovery file and reads the token there. ADB still checks focus and sends input.

The gRPC stream supplies full-size frames without resizing. The bot first requests RGBA through shared memory. If the buffer changes during a read, the bot discards pending frames and waits for the next frame. It falls back to RGB on the sixth consecutive overwrite or an overwrite at least 250 ms into the same burst. Unavailable shared memory triggers immediate fallback over the same authenticated channel. Use `grpc-rgb` to skip shared memory. A failed authentication or an unexpected resolution stops capture. The dashboard encodes the shared frames as H.264 only while you watch.

#### Manual control in the emulator

1. On **Overview**, click **Start stream**. Viewing alone keeps the bot running. The GPU profile tries NVENC first and falls back to x264 if necessary. Both encoders stop when viewing ends.
2. Click **Take control** and wait for the gold outline. The bot finishes its current action and pauses. Click to tap or drag to swipe. The panel checks the displayed frame and foreground window. Manual taps go directly to the device, including purchase buttons. Manual skill choices are missing from the bot’s log.
3. Click **Continue** to hand control back to the bot. Exiting manual control, losing the stream, closing the tab or switching to analytics leaves a paused series paused. After an error, exit manual control and use **Resume previous series** once the game shows the expected screen. Avoid starting another run manually.

This control is available only in the gRPC viewer. If Android is showing a different app, bring the game back to the foreground with the launch command above.

### Status and frame retention

During a series the launch form gives way to progress, current activity and controls. Expand the action log to inspect individual decisions. After 15 seconds of little screen movement or no bot updates, it displays a warning and changes the tab title. For desktop alerts, click **Enable alerts for stalls and errors**, grant browser permission and keep the tab open. Pausing disables alerts. Warnings alone never trigger taps or stop the series.

Choose **Frame retention** under **Frame storage**. For a saved series, open **Resume settings**.

| Mode | CLI | Saved frames |
|---|---|---|
| Decisions and errors | `--frames context --context-seconds 12` | Default. Decision frames plus the last 12 seconds before a failure or frozen screen warning. Adjustable from 1 to 60 seconds. |
| Decisions only | `--frames decisions` | Actions, verification frames showing a changed screen, uncertain screens, Codex calls and the failure itself. |
| All analyzed frames | `--frames all` | Every frame passed to the main recognition loop. |

All modes keep complete event and timing logs in SQLite. Use the observation ID (`frame`) to match PNG filenames to log entries. Selective modes may omit PNGs for routine waits. Extra Lucky Treasure spin frames have timestamps in their filenames. The bot saves up to two per second without separate OCR entries.

Context mode compresses one waiting frame at a time in the background. The buffer keeps up to 256 MiB of recent frames for the selected interval, dropping the oldest frames first. A crash or power loss can discard this buffer. Changing modes preserves files from earlier series.

### OCR and screen changes

The bot loads the English Tesseract model once per worker thread. By default, it falls back to the Tesseract CLI if the native library is unavailable. Set `ROGUE_OCR=native` to require the library or `ROGUE_OCR=cli` to force the CLI. A 128-entry cache covers selected labels and names only when preprocessed pixels match exactly. The bot always rechecks prices, balances and confirmations.

After a tap, streaming capture waits at least 150 ms for the screen to change and settle. During automatic play, lightweight video checks watch for a change in controls, a reward or a revive offer. After a purchase or a balance mismatch, the bot watches the silver digits for 100 ms of stability. Both waits end within 600 ms. Each signal triggers a new foreground check and a fresh frame. Every tap still requires separate verification.

In `run.db`, `ocr_timing` records OCR requests (`calls`), cache hits (`hits`) and total reading time (`seconds`) per logged frame, including verification. Join it to `timing` on `frame`. Stage times already include OCR. See [Comparing timings](docs/development.md#comparing-timings).

New observations also store `step_details` in the same transaction. `rogue-report` breaks down capture and verification by transport, focus check, frame wait and repeated focus check. It reports totals, medians and 95th percentiles for timed stages. The `recording` stage measures time spent in `Recorder.observe` on the game thread. The report counts shop rejections by the first failed check, including the screen, layout, stock, refresh availability, balance, button and remaining image. Reports on older journals omit details that were never recorded.

### Local recognition

**Without Codex** is checked by default. Starting or resuming uses only local recognition. Repeated uncertain frames stop the series and leave the last frame and log in its directory. To allow fallback, clear the checkbox before starting or under **Resume settings** for a saved series. Portable offers **Sign in** separately in setup. Only fallback requires sign-in. The CLI runs locally unless you pass `--codex`.

### Join or resume a run

To join a run you started manually, select its mode, check **Run in progress** and click **Join run**. The current run counts toward the limit. A limit of 1 finishes just that run. A limit of 3 adds two more. In the CLI, use `--join` with a new directory. Earlier skills are unknown. The table marks the run as partial. It counts toward frame timings but is excluded from win, skill and duration summaries.

To resume an interrupted series, reopen the same run on your device. If the bot already logged its result, open the game menu. Click **Resume previous series**. The bot restores the mode, limit and skills from the log.

## Run analytics

Open **Run analytics** to review the 30 latest series directories sorted by name. The tab loads a snapshot on first open and refreshes it when a run ends. When hidden, it defers the update until you reopen it. Filters use the same snapshot in the browser without polling the server. Filter by chapter to compare builds under similar conditions or select one series to review bot changes. The dashboard and CLI share the series directory by default.

The run table shows logged skills, shop stat purchases and time from start to result, including pauses. It skips entries without a start. Unfinished runs contribute to frame timings. Win rate and median duration require completed runs.

The skill table compares results with and without each skill in the final build. Each run counts once per skill. Lost skills are excluded. A dash means no observations. Small samples and skills often chosen together can skew comparisons.

Use total time by stage and screen to prioritize performance work. Check P95 for occasional delays. Frame time includes capture, local analysis, Codex, verification and other work within a step. It excludes time between steps and the return to the menu. Codex and verification statistics include only frames with those measurements. The Codex response table also counts calls without a completed frame.

## Dashboard language

Choose **Auto**, **English** or **Русский** in the header, including during setup. Switching languages preserves the form, current series and live stream. The browser remembers your choice for the dashboard address. It takes precedence over `ROGUE_LANGUAGE`, which overrides `language` in `config.toml`. Both accept `auto` (default), `en` or `ru`.

**Auto** uses the first supported language in the browser’s preferences. English is the fallback for unsupported languages and missing translations. The game must still be in English. CLI output and technical logs stay in English.

## Settings and data

Run `uv run --locked rogue-doctor --offline` to find the data directory. Windows uses `%LOCALAPPDATA%\RogueBot`. Linux uses `$XDG_DATA_HOME/rogue-bot` or `~/.local/share/rogue-bot`. Logs and frames live under `series`. If the outcome of the last tap is unknown, the bot blocks resuming. Check the game and join the active run in a new series.

Copy the [example](docs/config.example.toml) to `config.toml` in the data directory. In order of increasing priority, settings come from built-in defaults, TOML, `ROGUE_*` environment variables, then explicit CLI flags or form fields. For example, `ROGUE_FRAMES=decisions` changes frame retention. The config file never stores permission to send frames. Restart the dashboard after editing settings.

## Command line

Choose the first command for three Elite runs or the second for one Adventure run.

```bash
uv run --locked rogue-bot --mode elite --level 82 --runs 3
uv run --locked rogue-bot --mode adventure
```

Wins and losses both count toward the limit. The bot selects the free Continue option, dismisses recognized dialogs and returns to the menu. Each start resets the skill set.

Starting or resuming sets a total time budget of 20 minutes per requested attempt. The bot stops after 120 seconds without an action or visible progress to a later combat round or wave. It also stops after 6 consecutive seconds without a confident decision. Manual pauses suspend the budget. To resume, reuse the mode, chapter, total limit and directory. Use a new directory for a new series. A `done` entry prevents resuming.

For reports and decision checks, set `RUN` to the full path of the series directory containing `run.db`.

```bash
uv run --locked rogue-report "$RUN"
uv run --locked rogue-report "$RUN" --attempt 1
uv run --locked rogue-replay "$RUN"
```

`rogue-replay` checks logged decisions without ADB, network access or OCR. Add `--ocr` to check available screenshots too. Downscaling may affect recognition.

The report measures time from starting or joining a run until its result is confirmed. Codex calls count CLI launches, including failed attempts. The `calls` table records the start before waiting for a response. The `timing` table records capture, local recognition, model and pre-input verification times. The return to the menu is timed separately.

Press Ctrl+C to interrupt a series. To resume, open the game and pass the series directory. This example resumes a three-run Elite series.

```bash
uv run --locked rogue-bot --mode elite --level 82 --runs 3 --run "$RUN"
```

Recovery uses logged actions. Skills you chose manually are missing from the log. Check the last screenshot before restarting if the foreground app changed, ADB disconnected, a command repeated without a transition or several frames went unrecognized.

## Reviving and returning to the menu

In Adventure and Elite, the bot checks **Revive Now!** locally. It taps a single Revive button only when **Free Revives left today** is positive. With two buttons, it taps the orange **Free** button on the right with a purple video icon. The game skips ads with an active pass. The bot does not check for a pass, so an ad may play.

Before tapping, the bot rechecks the offer on a fresh frame. It never spends gems on a revive. If it cannot verify a free option, it waits.

Between a result and the next start, the bot dismisses event notices using **Tap anywhere to close** at the bottom. In **Album Ending Soon!**, it waits for this prompt and taps it, skipping **Go Now**.

## Codex setup and benchmarking

When running from source, install Codex CLI on `PATH` and sign in through ChatGPT for fallback recognition. Check the connection with `uv run --locked rogue-doctor --codex`. Windows Portable bundles the CLI version specified in the [packaging script](packaging/package_windows.py).

The bot reads settings at the start of a series. You can set them in PowerShell before running `Start.cmd`. During recognition the CLI ignores your personal Codex configuration. Rogue Bot applies its own settings separately.

| Variable | Default | Values |
|---|---|---|
| `ROGUE_CODEX_MODEL` | `auto` | Let the CLI choose or name an available model with image support |
| `ROGUE_CODEX_EFFORT` | `low` | `low`, `medium` or `high` |
| `ROGUE_CODEX_TIMEOUT` | `75` | Per-process timeout in seconds, 1–300 |

`rogue-benchmark` reads the series log and screenshots without connecting to a phone. By default, it reruns local recognition on frames with logged Codex calls. Use `--rows` to select `log.rowid` values. **Each explicit `--model` sends one masked copy of each selected frame through the CLI and uses subscription quota.** `--repeat` repeats the full set for each model.

```powershell
$run = (Get-ChildItem "$env:LOCALAPPDATA\RogueBot\series" -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
uv run --locked rogue-benchmark $run
uv run --locked rogue-report $run
```

`matched` counts screen types and actions that agree with the log. Agreement cannot establish correctness. A fresh check may cancel the tap. Saved frames are smaller, so live OCR may differ.

The `call_details` table and `rogue-report` show request settings, image preparation time and CLI event timestamps in seconds from process launch. `turn_to_answer` includes service wait time, network latency and generation. `cli` also includes process startup and shutdown. The table omits raw CLI messages.

## Screen recognition and decisions

OpenCV and Tesseract handle familiar screens. With **Without Codex** unchecked or `--codex` enabled, the bot sends unrecognized frames through `codex exec` using your current ChatGPT sign-in and subscription quota. In local mode, 6 seconds without a confident decision stops the series.

**Privacy.** Before sending a frame, the bot masks the top 144 rows of the 636×1386 copy. Notifications below that area may remain visible. Local screenshots include the entire screen. The SQLite log and screenshots stay in the series directory.

The [strategy](src/rogue_bot/domain/strategy.py) defines priorities, sources of missing effects and purchase limits. On an unclear screen, the bot first gets a fresh frame. During map movement, it retries local recognition for up to 4 seconds before allowing a Codex call. If glare obscures a LEVEL UP or POWER UP card, the bot retries locally for 1.5 seconds. On a second frame, the bot can infer one missing POWER UP name from learned skills. It checks for free revives before detecting animations.

The bot waits locally for the next frame during **Survive 30 Rolls** and while the **Lucky Treasure** reels spin. It looks for **SPIN!** to start a spin. For unusual minigames and pop-ups, Codex can suggest coordinates when enabled. Python checks bounds and captures another frame before tapping. Skill matching is approximate. Both OCR and the model can make mistakes.

### Events

| Event | Decision |
|---|---|
| Another Abandoned Cart | Take 50 tokens without losing attack. |
| Haunting Spirits, A deal you can refuse | Choose Walk Away. |
| A deal you **cannot** refuse | Both options carry penalties. Keep useful tiles at the cost of **all shop tokens for this run**. Tap only after verifying both cards on a fresh frame. |
| Goblin Encampment | Verify the options and conditions, then choose Raid Camp to preserve health. |
| The Magical Shop Taxi | Verify the options and conditions, then choose No Thanks for free healing. |
| The Dark Fissure, Two Fight, the Third Benefits | Take a free common skill to preserve maximum HP. |
| Cursed Vendor | Read both lower penalties. Avoid falling and letting the enemy act first. Among valid options, prioritize health, then revives. Recheck both cards before tapping Sign. |

If local recognition cannot determine an action, `--codex` allows fallback.

### Route choices

On **Elysium** and **Ancient Waterway**, the bot always chooses the shop if either route card offers it, regardless of chapter, other route or silver balance. It reads the map name from the selected Star Challenge card in Elite and the home screen in Adventure.

On other maps, the bot compares the balance with `SHOP_PATH_TOKENS` in the [strategy](src/rogue_bot/domain/strategy.py) at a shop/campfire fork. The threshold of 190 tokens buys one legendary skill or two common skills at full price. Below it, the bot chooses the campfire and always selects Train. Against a house or empty tile, the shop wins at any balance. For unclear labels, the bot retries OCR on a smaller copy and may ask Codex if permitted.

## Minigames

**Dice Battle.** The bot rolls below 16 points and stands at 16–21. It rereads the hero’s score before tapping and waits for the total to change after each roll. It taps CLAIM on the first win or Leave on a loss.

**Treasure Miner.** The bot reads the 7×7 board, remaining pickaxes and visible crystal edges. On each turn the [solver](src/rogue_bot/application/miner.py) enumerates compatible placements without overlaps. It assumes nine pickaxes per visit, one crystal per color and equal probability for all valid placements.

| Color | Width × height | Reward | Weight |
|---|---|---|---:|
| Red | 1×1 | Mythic talent | 10 |
| Yellow | 3×1 | Legendary talent | 6 |
| Purple | 1×4 | Common talent | 3 |
| Blue | 2×2 | 100 silver | 2 |
| Green | 3×2 | 50 silver | 0 |

[`VALUES`](src/rogue_bot/domain/miner.py) defines the weights. The bot scores cells by the probability of a useful find, its weight and the hits needed to uncover it. Crystals that require more pickaxes than remain contribute nothing. Before finding green, the bot discounts likely green cells. After the first green fragment, it excludes every cell that could belong to that crystal. A hidden tile can still yield an accidental first hit.

If revealed cells and spent pickaxes disagree, the bot waits for a screen update. After the last move, it checks for Leave. Rows and columns start at the top left. The dashboard log counts from one and SQLite counts from zero.

## Linux setup and checks

Install uv and the Ubuntu packages `adb tesseract-ocr tesseract-ocr-eng`. Open the game and check the connection without sending taps.

```bash
uv sync --locked
uv run --locked rogue-doctor
uv run --locked rogue-panel
```

Run `uv run --locked python tools/import_skills.py` to refresh data from [Rogue HQ Run Skills](https://rogue.desoware.nl/guide/skills) and [Status Effects](https://rogue.desoware.nl/guide/status-effects).
