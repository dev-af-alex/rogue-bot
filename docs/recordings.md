# Recordings and analytics

[Rogue Bot](../README.md) · [Recognition](recognition.md) · [Emulator](emulator.md)

## Find a series

Run `uv run --locked rogue-doctor --offline` to locate the data directory. Each `series/<id>` contains a SQLite journal (`run.db`), recording settings (`recording.json`) and selected screenshots. Check `errors.log` in the series directory for failures and `series/errors.log` for dashboard launch errors. Keep these files private.

Both the CLI and the dashboard save the effective frame settings and the fishing exchange permission in `recording.json`. A dashboard resume uses the saved permission. If the file is missing or malformed, the dashboard warns you and disables exchange. The CLI uses the options for that invocation. Codex access and emulator shutdown require a fresh opt-in.

## Frame retention

Choose **Frame retention** under **Frame storage**. For a saved series, open **Resume settings**.

| Mode | CLI | Saved frames |
|---|---|---|
| Decisions and errors | `--frames context --context-seconds 12` | Default. Decision frames plus the last 12 seconds before a failure or frozen screen warning. Adjustable from 1 to 60 seconds. |
| Decisions only | `--frames decisions` | Actions, observations rejected during verification, uncertain screens, Codex calls and the failure itself. |
| All analyzed frames | `--frames all` | Every frame passed to the main recognition loop. |

All modes keep complete event and timing logs in SQLite. Use the observation ID (`frame`) to match PNG filenames to log entries. Selective modes may omit PNGs for routine waits. Extra Lucky Treasure spin frames have timestamps in their filenames. The bot saves up to two per second without separate OCR entries.

Context mode compresses one waiting frame at a time in the background. The buffer keeps up to 256 MiB of recent frames for the selected interval, dropping the oldest frames first. A crash or power loss can discard this buffer. Changing modes preserves files from earlier series.

## Run analytics

Open **Run analytics** to review the 30 latest series directories sorted by name. The tab loads a snapshot on first open and refreshes it when a run ends. When hidden, it defers the update until you reopen it. Filters use the same snapshot in the browser without polling the server. Filter by chapter to compare builds under similar conditions or select one series to review bot changes. The dashboard and CLI share the series directory by default.

The run table shows logged skills, shop stat purchases and time from start to result, including pauses. It skips entries without a start. Unfinished runs contribute to frame timings. Win rate and median duration require completed runs.

The skill table compares results with and without each skill in the final build. Each run counts once per skill. Lost skills are excluded. A dash means no observations. Small samples and skills often chosen together can skew comparisons.

Use total time by stage and screen to prioritize performance work. Check P95 for occasional delays. Frame time includes capture, local analysis, Codex, verification and other work within a step. It excludes time between steps and the return to the menu. Codex and verification statistics include only frames with those measurements. The Codex response table also counts calls without a completed frame.

## Reports and replay

For reports and decision checks, set `RUN` to the full path of the series directory containing `run.db`.

```bash
uv run --locked rogue-report "$RUN"
uv run --locked rogue-report "$RUN" --attempt 1
uv run --locked rogue-replay "$RUN"
```

`rogue-replay` checks logged decisions without ADB, network access or OCR. Add `--ocr` to check available screenshots too. Downscaling may affect recognition.

The report measures time from starting or joining a run until its result is confirmed. Codex calls count CLI launches, including failed attempts. The `calls` table records the start before waiting for a response. The `timing` table records capture, local recognition, model and pre-input verification times. The return to the menu is timed separately.

## Timing tables

In `run.db`, `ocr_timing` records OCR requests (`calls`), cache hits (`hits`) and total reading time (`seconds`) per logged frame, including verification. Join it to `timing` on `frame`. Stage times already include OCR. See [Comparing timings](development.md#comparing-timings).

New observations also store `step_details` in the same transaction. `rogue-report` breaks down capture and verification by transport, focus check, frame wait and repeated focus check. It reports totals, medians and 95th percentiles for timed stages. The `recording` stage measures time spent in `Recorder.observe` on the game thread. The report counts shop rejections by the first failed check, including the screen, layout, stock, refresh availability, balance, button and remaining image. Reports on older journals omit details that were never recorded.
