# Setup and controls

[Rogue Bot](../README.md) · [Recognition](recognition.md) · [Emulator](emulator.md)

## Connect a phone

For [Windows Portable](../WINDOWS.md), extract the whole ZIP and start `RogueBot.exe`. For an Android Virtual Device (AVD), use the [emulator guide](emulator.md).

For a source checkout, install uv, Python 3.14, ADB and Tesseract with English data. On Ubuntu the packages are `adb`, `tesseract-ocr` and `tesseract-ocr-eng`. On Windows you can use [Start.cmd](../Start.cmd) to launch the panel.

1. Enable USB debugging, unlock the phone and authorize this computer.
2. Run `adb devices`. If multiple devices are connected, set `ANDROID_SERIAL` to the phone's serial in the same shell.
3. Open Adventure in English at 1272×2772. Hide notifications. Run the following from the repository root. The diagnostic checks the foreground app and frame without tapping.

```bash
uv sync --locked
uv run --locked rogue-doctor
uv run --locked rogue-panel
```

Open the [dashboard](http://127.0.0.1:8765). Select [Adventure or Elite](campaign.md) and review the number of runs and energy cost. For [Fishing Journey](fishing.md), check the bait multiplier and **Release Rare** setting. **Without Codex** keeps [recognition local](recognition.md#local-recognition). Click **Start series** when ready.

The dashboard shows the action log, starts and Codex calls. Pause and Stop control the series launched from the dashboard. Automatic rolls and battles already in progress continue in the game. Closing the tab leaves the bot running. To quit, stop the series and press Ctrl+C in the terminal.

During a series the launch form gives way to progress, current activity and controls. Expand the action log to inspect individual decisions. After 15 seconds of little screen movement or no bot updates, it displays a warning and changes the tab title. For desktop alerts, click **Enable alerts for stalls and errors**, grant browser permission and keep the tab open. Pausing disables alerts. Warnings alone never trigger taps or stop the series.

## Daily Routine

Start from the game's home screen. Choose **Daily Routine** and click **Start Daily Routine**, or run `uv run --locked rogue-bot --mode daily`. This is a single local pass. It never starts a campaign or schedules a background run.

- The bot opens Patrol and presses **Claim** only when **Patrol time** is strictly greater than 2 hours. Accumulation stops at 8 hours. A reward dialog or a reset timer confirms the claim.
- A red dot on **Quick Patrol** triggers the left **Free** ad offers first, then the right offers at **10 energy each**, while the balance permits. The bot waits for the game to return from ads. It checks the currency, price and remaining uses before spending and requires a smaller counter before repeating.
- The next launch can skip Patrol based on the last confirmed collection or a more recent timer reading. The first launch on a new local date checks for fresh Quick Patrol offers. The cache in `daily.db` uses the device serial and assumes one player per device.
- **Shop** checks Silver Chest and Obsidian Chest, then the 120-gem offer and the leftmost Coins bundle under Top Up. Only Free and video buttons are eligible. The same slots can switch to a paid price after collection.
- **Energy** takes the free Daily Pack and available ad refills. **VIP Cards** uses Claim All once if enabled.
- **Modes** sweeps the previous stage of Crystal Mines and Pet Kingdom, using available tickets and ad refills. Dungeon Dive spends one ticket per run, chooses skills locally and holds the die for automatic play. Each new run needs a verified remaining ticket balance.
- **Daily Quests** runs last so earlier tasks count toward the rewards. The bot takes completed quests and earned chests and leaves unfinished tasks alone.

Daily Routine skips offers that cost gems or real money. Known game promotions can interrupt any step. The bot closes a rewarded video only after detecting a completion message and a corner X in the game. If an ad uses an unfamiliar layout or another app takes focus, check the screen before resuming.

## Live view

In Chrome or Edge, click **Start stream**. You can watch without starting a series. **The entire phone screen is visible, including notifications.** The button on the right opens full screen. Click **Stop stream** or close the tab to stop viewing. Stopping a series leaves live view on.

Use one tab with WebCodecs and H.264 support. When running from source, the first scrcpy session downloads [scrcpy-server 3.3.4](https://github.com/Genymobile/scrcpy/releases/tag/v3.3.4) to `downloads` in the data directory and verifies SHA-256. Windows Portable includes the server. The scrcpy desktop app is optional.

## Join or resume a run

To join a run you started manually, select its mode, check **Run in progress** and click **Join run**. The current run counts toward the limit. A limit of 1 finishes just that run. A limit of 3 adds two more. In the CLI, use `--join` with a new directory. Earlier skills are unknown. The table marks the run as partial. It counts toward frame timings but is excluded from win, skill and duration summaries.

To resume an interrupted series, reopen the same run on your device. If the bot already logged its result, open the game menu. Click **Resume previous series**. The bot restores the mode, limit and skills from the log.

If a tap may have reached the device but the journal has no confirmation, resume is blocked. Inspect the game and [last recording](recordings.md). If a campaign run is already in progress, join it in a new series. Starting again from the menu can spend more energy.

## Command line

Choose the first command for three Elite runs or the second for one Adventure run.

```bash
uv run --locked rogue-bot --mode elite --level 82 --runs 3
uv run --locked rogue-bot --mode adventure --runs 1
```

Wins and losses both count toward the limit. The bot selects the free Continue option, dismisses recognized dialogs and returns to the menu. Each start resets the skill set.

Starting or resuming sets a total time budget of 20 minutes per requested attempt. The bot stops after 120 seconds without an action or visible progress to a later combat round or wave. It also stops after 6 seconds of unresolved decisions. Recognized waits, such as a known animation, reset that timer. Manual pauses suspend the budget. To resume, reuse the mode, chapter, total limit and directory. Use a new directory for a new series. A `done` entry prevents resuming.

The CLI expects the device and game to be ready. It runs independently of the dashboard. For a manually started campaign, add `--join`.

Press Ctrl+C to interrupt a series. To resume, open the game and set `RUN` to the directory containing `run.db` and pass it with `--run`. This example resumes a three-run Elite series.

```bash
uv run --locked rogue-bot --mode elite --level 82 --runs 3 --run "$RUN"
```

Recovery uses logged actions. Skills you chose manually are missing from the log. Check the last screenshot before restarting if the foreground app changed, ADB disconnected, a command repeated without a transition or several frames went unrecognized.

## Settings and data

Run `uv run --locked rogue-doctor --offline` to find the data directory. Windows uses `%LOCALAPPDATA%\RogueBot`. Linux uses `$XDG_DATA_HOME/rogue-bot` or `~/.local/share/rogue-bot`. Logs and frames live under `series`.

Copy the [example](config.example.toml) to `config.toml` in the data directory. In order of increasing priority, settings come from built-in defaults, TOML, `ROGUE_*` environment variables, then explicit CLI flags or form fields. For example, `ROGUE_FRAMES=decisions` changes frame retention. The config file never stores permission to send frames. Restart the dashboard after editing settings.

## Dashboard language

Choose **Auto**, **English** or **Русский** in the header, including during setup. Switching languages preserves the form, current series and live stream. The browser remembers your choice for the dashboard address. It takes precedence over `ROGUE_LANGUAGE`, which overrides `language` in `config.toml`. Both accept `auto` (default), `en` or `ru`.

**Auto** uses the first supported language in the browser’s preferences. English is the fallback for unsupported languages and missing translations. The game must still be in English. CLI output and technical logs stay in English.
