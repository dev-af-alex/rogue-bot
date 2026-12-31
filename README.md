# Rogue Bot

Rogue Bot plays **Rogue Legend** on an Android phone or emulator. Use the English game UI in portrait mode at **1272×2772**. The local dashboard supports English and Russian. Local recognition works without an account.

## Start a series

- **Windows x64 Portable** — [download the ZIP](https://github.com/dev-af-alex/rogue-bot/releases/latest), extract it in full and run `RogueBot.exe`. The [setup wizard](WINDOWS.md) checks OCR and helps connect the phone.
- **From source on Linux or Windows** — install uv, Python 3.14, ADB and Tesseract with English data. Enable USB debugging, authorize the computer and open Adventure. From the repository root run

  ```sh
  uv sync --locked
  uv run --locked rogue-doctor
  uv run --locked rogue-panel
  ```

- **Android Emulator** — [prepare RogueLegend37](docs/emulator.md). Use `StartEmulator.cmd` on Windows. On Linux, [choose a rendering profile](docs/emulator.md#headless-launcher-on-linux) before running `tools/emulator.sh`. The managed dashboard can boot the emulator on demand.

Open the [phone dashboard](http://127.0.0.1:8765) or [emulator dashboard](http://127.0.0.1:8766). Hide notifications, choose a mode and review the cost before clicking **Start series**. Opening the dashboard alone leaves the game untouched.

| Mode | Goal | Cost |
|---|---|---|
| [Adventure](docs/campaign.md#adventure) | Play the current chapter. After a win the game may advance. | 5 energy per start |
| [Elite](docs/campaign.md#elite) | Select the same chapter each time (default 82) and verify 3× Reward. | 15 energy per start |
| [Fishing Journey](docs/fishing.md) | Fish at ×1 up to a bait limit or until bait and eligible refills run out. | 1 bait per cast |
| [Daily Routine](docs/running.md#daily-routine) | Collect Patrol, Shop, energy, VIP and quest rewards. Sweep Crystal Mines and Pet Kingdom and play Dungeon Dive. | Ads, 10 energy per paid Quick Patrol and available mode tickets. No gems. |

## Character stats

With the Shuriken preset selected and the game on its home screen, choose **Character → Refresh stats**. The bot visits Stats Details, reads the full table locally and returns home. The panel shows the last complete snapshot and an estimated ordinary Shuriken hit. **Refresh inventory** reads the six equipped items, their sockets, spare gear and loose rune stacks. Opening item cards can clear NEW badges. [Build reference and storage (RU)](docs/build.md).

For a quick inventory update without ADB, open **Character → Import from Rogue HQ**. Drag the bookmark link to your bookmarks bar once. Launch Rogue HQ from the panel, sign in on the site and click the bookmark in the planner tab. Review the preview before saving. You can also load an **Export Build** JSON with a complete inventory. Account snapshots, planner models and device scans have separate histories.

## How it works

The bot checks that the game is in front, reads a fresh frame with OpenCV and Tesseract and chooses an action from the current screen and run history. Before sending input through ADB it checks a second frame. A changed offer can cancel the tap. If the last command has an unknown outcome, the bot blocks automatic resume.

In a campaign, wins and defeats both count toward the requested limit. After each result the bot returns to the menu, then starts the next run or finishes. **Pause** suspends bot input. **Stop** ends the series. Automatic play in the game can continue. Closing the browser tab leaves the bot running.

**Privacy.** Live view and saved screenshots can include notifications. Recognition stays local by default. Enabling [Codex fallback](docs/recognition.md#local-recognition) sends individual masked screenshots and uses subscription quota.

## Guides

| Task | Where to go |
|---|---|
| Connect a phone, use the CLI or change defaults | [Setup and controls](docs/running.md) · [Windows Portable](WINDOWS.md) · [Example configuration](docs/config.example.toml) |
| Watch the game, join a run or recover after an error | [Live view](docs/running.md#live-view) · [Join or resume](docs/running.md#join-or-resume-a-run) · [Emulator controls and recovery](docs/emulator.md) |
| Understand decisions and resource use | [Campaign, events and minigames](docs/campaign.md) · [Fishing and exchanges](docs/fishing.md) |
| Investigate a stop or compare runs | [Capture, OCR and Codex](docs/recognition.md) · [Logs, analytics and replay](docs/recordings.md) |
| Change the bot | [Architecture (RU)](docs/architecture.md) · [Development and checks](docs/development.md) · [Agent guide](AGENTS.md) |
