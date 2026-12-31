# Fishing Journey

[Rogue Bot](../README.md) · [Setup and controls](running.md) · [Recordings](recordings.md)

## Start a cast

Open Fishing Journey or its lake screen and set the multiplier to ×1. The bot can also open the event from Adventure when it recognizes the two-line label on the right. Choose **Fishing Journey** in the panel.

Enter a **Bait limit** of 1–999 or leave it blank to use all available bait. Each cast counts once, including escapes and intentional releases. Resuming keeps the original limit and progress. With **Release Rare** enabled, the bot exchanges eligible broken tackle after the last cast even if bait remains. For example, starting with 38 bait, a limit of 10 and two successful exchanges leaves 30 bait. Reaching the limit skips the event reward sweep.

The CLI uses all available bait, including replacements from the shop. Omit `--runs`.

```bash
uv run --locked rogue-bot --mode fishing --capture scrcpy --release-rare
```

This mode requires streaming capture (scrcpy or gRPC) and Android input motionevent support, uses local recognition only and starts from a fresh cast. It verifies both the multiplier and the one-bait button. The bot closes recognized paid retry offers, claims the catch and handles separate milestone rewards without counting another catch. The log shows the current lake and weight goal when recognized. From 60 kg onward the bot tries the forward arrow once per lake, checking again after a milestone or re-entry. If the next lake is locked, fishing continues at the current one. It stops at a confirmed zero bait balance after checking event rewards. The 20-minute safety timer resets after each catch or escape. Pausing during a fight can let the fish escape.

## Release Rare and refill bait

**Release Rare** is checked by default in the panel. In the CLI, add `--release-rare` to enable it. At startup the bot reads the Exchange Shop counter and reserves one exchange for each broken tackle already in stock. For example, with 15/20 exchanges used and two broken tackles, it can let three more Rare fish escape. Each confirmed escape uses one of those chances. The bot declines gem retries and reels in Epic, Legendary and unclassified fish. Once all remaining exchanges are reserved, it reels in Rare fish too.

When the bait runs out or the series reaches its limit, the bot exchanges all eligible broken tackle for Fishing Bait using **Max**. It checks the first two slots because Bonus Sticker can occupy the first one. Selecting bait requires the 20-exchange limit, the broken tackle icon and a price of one. The bot checks the selected quantity against stock and the remaining event limit, verifies the one-for-one price and checks both balances after purchase. It uses replacements only while the series has casts left. Disable the option to catch all rarities and skip the shop.

## Screen layouts

In the exchange dialog the button centres the broken tackle icon and the stock/cost text together. The icon moves left when either number gains a digit. Recognition checks the three icon positions and still requires the Bait label, Max control, price, multiplier and a matching shop balance. A live exchange of 11 tackle showed `11/1` before Max and `11/11` afterwards.

The detector checks both positions of the Fishing Event title and reads the balance from the matching header. At 1272×2772 the higher layout moves the header and shop rows up 140 pixels and the Tasks, Event Packs and Retry Now dialogs up 72 pixels. The reel, exchange confirmation and reward prompt stay in place. On the Windows emulator a single ×1 cast, a declined retry and an exchange of one broken tackle restored the original bait balance. The task and pass rewards were inspected without claiming them.

## Event rewards

After exhausting the available bait and any enabled exchanges, the bot opens **Tasks**. It checks only the first row, where ready rewards appear. It requires a full progress bar, the bait reward and an explicit Claim or Collect button. It never uses GO or scrolls. After each reward it checks the first row again. The empty list of available rewards was tested on a phone. The claim button and payout flow still need live verification.

The bot then opens **Pass** and taps **Claim All** once, even when the button is grey. In **Packs** it only uses the top **Ad Fishing Pack** with the video icon and an unused daily allowance. It skips paid packs. This flow assumes an active ad skip pass. The bot does not navigate external ads. After checking both menus, it returns to fishing if any bait is available. The next check happens when the new supply and eligible exchanges run out.

## Timing and tension

Two taps have separate timings. On opening the scale, the bot watches a 55 × 80 crop of the reel until the bait cost disappears. On casting, it watches a 324 × 108 crop of the scale. Both watches start before ADB dispatch and use timestamps from the existing video stream. The bot discards the crops after measurement. No extra tap or screen capture is required.

The cast measurement starts at dispatch. After movement in the expected direction, three stationary samples confirm a stop. Its timestamp comes from the first of those samples. If the moving scale disappears directly, two clear frames confirm disappearance. In that case the bot estimates the transition halfway between the last moving frame and the first clear one. Missing markers, reversed movement, large gaps, cancellation and stream changes invalidate the measurement. A missing measurement after dispatch never causes a second tap.

The bot prefers directly observed stops among the last seven valid observations. It uses disappearance estimates only when this window has no visible stops. Within the selected group it takes the median after filtering deviations larger than three median absolute deviations. Only a cold start uses the measured opening response. The panel retains the sample window in memory for consecutive new fishing series on the same device and transport. Restarting the panel clears it.

The bot tracks the brightest green stripe and the needle on two verified frames. It schedules the tap at the timestamp of the second frame plus the predicted travel time minus the measured response. Video delivery, OCR, recording and focus checks already consume part of that interval. After verifying focus the bot recalculates the deadline using the latest needle position. It checks again immediately before dispatch, projecting forward by the frame age plus the measured response. Both the nominal and measured speed must predict a position within three preview pixels of the centre of **Perfect**. A moved target, changed stream or stale frame cancels the tap. If the opening tap produced no reliable measurement within 200 ms, the bot stops. Resuming directly on the moving scale also requires a fresh measurement.

Before dispatch the bot checks the last four frame intervals and the latest frame age against the observed frame cadence. It also checks the cost of the ADB focus check against recent readings. An unstable pass is skipped. The bot keeps watching the same scale until a new pass meets all checks. A sudden change after dispatch can still affect the grade.

In `run.db`, the `step_details.metrics` JSON stores times in seconds under `verification[0]`. Compare `aim.latency` (opening), `cast.latency` and `cast.latency_source` (prediction) with `cast.stop_latency`, `cast.stop_source` and `cast.stop_position` (observation). The `stop_trace` records relative timestamps and needle positions. Check `skip` for a rejected pass and `stop_rejected` for invalid feedback. The cast also records frame age, deadline correction, lateness and ADB duration as `age`, `correction`, `late` and `adb`. The interval from `inputs.issued` to `inputs.completed` includes waiting, focus verification and feedback observation.

The action log shows recognized grades and the estimated distance, icon color, tension, lower stop and hold duration. The bot monitors the gauge throughout each hold. It releases before the predicted peak reaches 92%, allowing for video age, touch latency and an immediate turn to red. It starts the next pull above the lower stop to account for the delay before touch-down. Stale video, lost tracking, pause or stop also end the hold.

During an active reel hold, an overwritten gRPC MMAP frame is discarded. The hold can continue only if an intact frame from the same stream arrives within 75 ms of the last sample and the new gauge and marker are safe. A stream restart, lost marker, missing tension or unsafe pressure ends the hold. A discarded frame still invalidates any pending input decision. In `step_details.metrics`, `verification[0].reel` records the release reason and how many overwritten frames the hold bridged.

The stop suggests rarity at ×1. The observed stops are near 18%, 34% and 50%. The 50% stop is treated as Legendary pending confirmation from a catch. The bot measures tension growth separately for each color during the current catch and uses the same release rate for all rarities. The game automatically moved to Tropical Coast at 60 kg. Fishing with Great Rod was verified there.
