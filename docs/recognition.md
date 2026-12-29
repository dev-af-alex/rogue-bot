# Capture, OCR and Codex

[Rogue Bot](../README.md) · [Setup and controls](running.md) · [Recordings](recordings.md)

## Local recognition

**Without Codex** is checked by default. Starting or resuming uses only local recognition. Repeated uncertain frames stop the series and leave the last frame and log in its directory. To allow fallback, clear the checkbox before starting or under **Resume settings** for a saved series. Portable offers **Sign in** separately in setup. Only fallback requires sign-in. The CLI runs locally unless you pass `--codex`.

**Privacy.** Before sending a frame, the bot masks the top 144 rows of the 636×1386 copy. Notifications below that area may remain visible. Local screenshots include the entire screen. The SQLite log and screenshots stay in the series directory.

Campaign recognition allows up to two Codex calls on an unchanged screen before the next action. Fishing and Daily Routine always use local recognition. The bot treats a model-only event choice or minigame target as unknown. On victory and defeat it locates the free Continue button locally. For Treasure Miner it rereads the board and chooses a tile locally. These checks can stop a series when the local detector cannot confirm a target. See [campaign decisions](campaign.md) for retry windows and checks.

## Frame capture

By default, the bot and dashboard share one scrcpy video stream per process with audio and control disabled. Starting a series activates capture even with live view off. The connection closes once both the series and live view end. The CLI works independently of the dashboard.

After SPIN in Lucky Treasure, the bot watches the stream for a reward for up to 9 seconds, skipping OCR on intermediate frames. It taps the empty space below the reward only after verifying the text. If no signal appears, normal recognition resumes.

The scrcpy stream is configured for up to 20 fps and 16 Mbps. PyAV decodes H.264. For a 1272×2772 screen, the encoder may output 1272×2768. The bot restores the height to 2772 with Lanczos interpolation before analysis and rejects other sizes. Each step needs a fresh frame plus a separate frame for pre-input verification. A disconnect clears buffered data. If a fresh frame is unavailable, input stops. A [managed emulator](emulator.md#device-controls-and-recovery) can attempt recovery. ADB checks the foreground app, taps and scrolls.

The bot never records the video stream or sends it to Codex. Logs and fallback recognition use individual 636×1386 frames. For diagnostics on Linux, run `ROGUE_CAPTURE=adb uv run --locked rogue-panel` or add `--capture adb` to `rogue-bot`. This switches recognition alone to ADB screenshots. The bot never switches automatically between scrcpy, gRPC and ADB.

The gRPC stream supplies full-size frames without resizing. The bot first requests RGBA through shared memory. If the buffer changes during a read, the bot discards pending frames and waits for the next frame. It falls back to RGB on the sixth consecutive overwrite or an overwrite at least 250 ms into the same burst. Unavailable shared memory triggers immediate fallback over the same authenticated channel. Use `grpc-rgb` to skip shared memory. A failed authentication or an unexpected resolution stops capture. The dashboard encodes the shared frames as H.264 only while you watch.

## OCR and screen changes

The bot loads the English Tesseract model once per worker thread. By default, it falls back to the Tesseract CLI if the native library is unavailable. Set `ROGUE_OCR=native` to require the library or `ROGUE_OCR=cli` to force the CLI. A 128-entry cache covers selected labels and names only when preprocessed pixels match exactly. When the bot reads prices, balances or confirmations, it bypasses this cache. The remaining campaign energy is generally informational. A [READY retry](campaign.md#elite) also checks the previous energy reading.

After a tap, streaming capture waits at least 150 ms for the screen to change and settle. During automatic play, lightweight video checks watch for a change in controls, a reward or a revive offer for up to 600 ms.

In the shop, recognition resumes as soon as the silver digits stay stable for 100 ms. The wait is capped at 1 second after buying a skill and 900 ms after a stat upgrade, a refresh or a balance mismatch. Each signal or timeout triggers a new foreground check and a fresh frame. Every tap still requires separate verification.

## Codex setup and benchmarking

When running from source, install Codex CLI on `PATH` and sign in through ChatGPT for fallback recognition. Check the connection with `uv run --locked rogue-doctor --codex`. Windows Portable bundles the CLI version specified in the [packaging script](../packaging/package_windows.py).

The bot reads settings at the start of a series. You can set them in PowerShell before running `Start.cmd`. During recognition the CLI ignores your personal Codex configuration. Rogue Bot applies its own settings separately.

| Variable | Default | Values |
|---|---|---|
| `ROGUE_CODEX_MODEL` | `auto` | Let the CLI choose or name an available model with image support |
| `ROGUE_CODEX_EFFORT` | `low` | `low`, `medium` or `high` |
| `ROGUE_CODEX_TIMEOUT` | `75` | Per-process timeout in seconds, 1–300 |

`rogue-benchmark` reads the series log and screenshots without connecting to a phone. By default, it reruns local recognition on frames with logged Codex calls. The benchmark uses journal insertion order even if the system clock changes. It skips missing or damaged PNGs and reports “no measurements” when none can be processed. Use `--rows` to select `log.rowid` values. **Each explicit `--model` sends one masked copy of each selected frame through the CLI and uses subscription quota.** `--repeat` repeats the full set for each model.

```powershell
$run = (Get-ChildItem "$env:LOCALAPPDATA\RogueBot\series" -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
uv run --locked rogue-benchmark $run
uv run --locked rogue-report $run
```

`matched` counts screen types and actions that agree with the log. Agreement cannot establish correctness. A fresh check may cancel the tap. Saved frames are smaller, so live OCR may differ.

The `call_details` table and `rogue-report` show request settings, image preparation time and CLI event timestamps in seconds from process launch. `turn_to_answer` includes service wait time, network latency and generation. `cli` also includes process startup and shutdown. The table omits raw CLI messages.
