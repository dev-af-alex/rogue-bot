# Campaign decisions

[Rogue Bot](../README.md) · [Setup and controls](running.md) · [Recordings](recordings.md)

## Adventure

Adventure costs 5 energy per start. The bot plays the current chapter. If the game advances after a win, the next run uses the new chapter.

## Elite

Elite defaults to chapter 82. The bot toggles Elite to the right of START and opens Star Challenge. It waits for the chapter list to finish loading and stay stable for 3 seconds before tapping READY. If the dialog does not open, it waits another 3 seconds and retries READY once after verifying the same chapter, button and energy balance. It raises the multiplier to 3× Reward or checks the saved maximum. It verifies the ×15 price and that the + button is disabled. If price or multiplier verification fails, the run cannot start. The remaining energy reading is informational for the initial launch. After launch it taps Continue in Level Modifiers. It reselects the same chapter before each attempt. Three starts cost 45 energy.

## During a run

Standard campaign routes cover worlds 1 and 2. A recognized unsupported world blocks the start. The dashboard does not switch worlds. Each attempt starts with a fresh skill set.

In Adventure and Elite the bot checks the lower-left speed control on the board and during combat. It raises ×1, ×2 or ×3 one step at a time toward **×4**. Each tap requires the same visible multiplier on a fresh frame. The bot leaves an unreadable or dimmed control alone.

The [strategy](../src/rogue_bot/domain/strategy.py) defines priorities, sources of missing effects and purchase limits. On an unclear screen, the bot first gets a fresh frame. During map movement, it retries local recognition for up to 4 seconds before allowing a Codex call. If glare obscures a LEVEL UP or POWER UP card, the bot retries locally for 1.5 seconds. On a second frame, the bot can infer one missing POWER UP name from learned skills. It checks for free revives before detecting animations.

The bot waits locally during the **Survive 30 Rolls** intro and while the **Lucky Treasure** reels spin. It looks for **SPIN!** to start a spin. For unusual minigames and pop-ups, Codex can suggest coordinates when enabled. Python checks bounds and captures another frame before tapping. Skill matching is approximate. Both OCR and the model can make mistakes.

For a two-step POWER UP, the bot checks the active step as well as the cards. A forced single Trash requires repeated readings and empty remaining slots. During automatic combat, advancing rounds or waves count as progress even without taps.

## Shop and skill choices

The bot scores skills against the current build. It prioritizes effects with a matching source and looks for missing sources when a bonus needs one. If the best skill scores below 70, it uses an available free reroll. Otherwise it takes the best recognized offer.

In the shop, the bot buys a skill scoring at least 70 first. If none qualifies, it prefers an available HP or ATK upgrade, then a refresh, then the exit. It rereads the stock and checks the balance when available. If a stat purchase or refresh leaves the screen unchanged, the bot checks the exit instead of repeating the spend.

## Route choices

On **Elysium** and **Ancient Waterway**, the bot always chooses the shop if either route card offers it, regardless of chapter, other route or silver balance. It reads the map name from the selected Star Challenge card in Elite and the home screen in Adventure.

On other maps, the bot compares the balance with `SHOP_PATH_TOKENS` in the [strategy](../src/rogue_bot/domain/strategy.py) at a shop/campfire fork. The threshold of 190 tokens buys one legendary skill or two common skills at full price. Below it, the bot chooses the campfire and always selects Train. Against a house or empty tile, the shop wins at any balance. For unclear labels, the bot retries OCR on a smaller copy and may ask Codex if permitted.

## Events

| Event | Decision |
|---|---|
| Kidnapped! | Pay 100 shop tokens to preserve max HP only after checking both options and a sufficient balance. |
| The Magical Book | Read for a recognized skill scoring at least 70 in the current build. Otherwise choose the stat bonus when the offer is confirmed. |
| Captured by Bandits! | Wait up to 8 seconds for the automatic rolls before allowing fallback. A visible Continue prompt takes priority. |
| Another Abandoned Cart | Take 50 tokens without losing attack. |
| Haunting Spirits, A deal you can refuse | Choose Walk Away. |
| A deal you **cannot** refuse | Both options carry penalties. Keep useful tiles at the cost of **all shop tokens for this run**. Tap only after verifying both cards on a fresh frame. |
| Goblin Encampment | Verify the options and conditions, then choose Raid Camp to preserve health. |
| The Magical Shop Taxi | Verify the options and conditions, then choose No Thanks for free healing. |
| The Dark Fissure, Two Fight, the Third Benefits | Take a free common skill to preserve maximum HP. |
| Cursed Vendor | Read both lower penalties. Avoid tripping or giving up initiative. If forced to choose between a 50% trip chance and letting enemies act first, preserve basic attacks. Otherwise prioritize health, then revives. Recheck both cards before tapping Sign. |

See [local recognition and optional Codex fallback](recognition.md#local-recognition) for limits and privacy.

## Reviving and returning to the menu

In Adventure and Elite, the bot checks **Revive Now!** locally. It taps a single Revive button only when **Free Revives left today** is positive. With two buttons, it taps the orange **Free** button on the right with a purple video icon. The game skips ads with an active pass. The bot does not check for a pass, so an ad may play.

Before tapping, the bot rechecks the offer on a fresh frame. It never spends gems on a revive. If it cannot verify a free option, it waits.

The bot waits for the home screen to stay visible for 2 seconds before the first start and 4 seconds after a result, when promotions can appear late. It samples the menu at the normal waiting cadence. A notice resets the timer. The bot dismisses event notices using **Tap anywhere to close** at the bottom. In **Album Ending Soon!**, it waits for this prompt and taps it, skipping **Go Now**.

## Minigames

**Wise Monk.** Use SPIN to learn a skill. Dismiss the repeat offer that costs 25% HP.

**Lucky Treasure.** Wait for SPIN! and then for the verified reward prompt. The reels can take several seconds.

**Dig for Treasure.** Match the counters to the number of open cards before selecting another covered card. Wait during reveals and stop selecting once a row of three indicators is lit.

**Dice Battle.** The bot rolls below 16 points and stands at 16–21. It rereads the hero’s score before tapping and waits for the total to change after each roll. It taps CLAIM on the first win or Leave on a loss.

**Treasure Miner.** The bot reads the 7×7 board, remaining pickaxes and visible crystal edges. On each turn the [solver](../src/rogue_bot/application/miner.py) enumerates compatible placements without overlaps. It assumes nine pickaxes per visit, one crystal per color and equal probability for all valid placements.

| Color | Width × height | Reward | Weight |
|---|---|---|---:|
| Red | 1×1 | Mythic talent | 10 |
| Yellow | 3×1 | Legendary talent | 6 |
| Purple | 1×4 | Common talent | 3 |
| Blue | 2×2 | 100 silver | 2 |
| Green | 3×2 | 50 silver | 0 |

[`VALUES`](../src/rogue_bot/domain/miner.py) defines the weights. The bot scores cells by the probability of a useful find, its weight and the hits needed to uncover it. Crystals that require more pickaxes than remain contribute nothing. Before finding green, the bot discounts likely green cells. After the first green fragment, it excludes every cell that could belong to that crystal. A hidden tile can still yield an accidental first hit.

If revealed cells and spent pickaxes disagree, the bot waits for a screen update. After the last move, it checks for Leave. Rows and columns start at the top left. The dashboard log counts from one and SQLite counts from zero.

## Wukong Time Attack

This experimental tool plays one attempt on the [Android emulator](emulator.md) with gRPC capture, the English interface and a 1272 × 2772 display. In the game open **Wukong → Time Attack → Play**. Release manual control in the dashboard and wait for **Hold and drag below Wukong**. From the project root run

```sh
uv run --locked python tools/wukong_time_attack.py --serial emulator-5554
```

The tool locks the device and verifies the starting prompt twice. It tracks enemies and shots between frames and controls one gRPC touch. It releases the contact if the arena disappears. For **Level Up!** and the free **Take** button on **Battle Supplies**, it checks the offer on a second frame before tapping with ADB. Skill selection uses the [Cloud Flight guide](cloud-flight.md), estimated remaining health and the skills selected in this attempt. Chest upgrades can make the estimated levels incomplete.

Press Ctrl+C to stop input. The game can keep running after input stops. The pilot also stops on loss of focus, after six seconds without recognizing play or a supported choice (twelve seconds following a boss to allow for the reward animation), or after 15 minutes. It leaves the result screen alone. This standalone tool has no dashboard controls, series journal, automatic retry or resume.

On Linux with a systemd user session, use the following launcher to keep one attempt independent of the calling terminal. It accepts the same arguments as the foreground command. Run it from the project root using project-relative or absolute paths. Only run one launcher per attempt.

```sh
bash tools/wukong_time_attack.sh --serial emulator-5554
```

The command returns after systemd starts the process. Check progress with `journalctl --user -u rogue-wukong-time-attack -n 20 -f`. Ctrl+C exits the log viewer. To stop the pilot, run `systemctl --user stop rogue-wukong-time-attack`. The transient unit has no automatic restart and is collected after exit. Its 16-minute runtime limit gives the pilot a minute beyond its own deadline for startup and cleanup.

With recording enabled, check `stop_reason` in the attempt's `summary.json`. Values include `result`, `not_ready`, `screen_timeout`, `deadline`, `SIGTERM` or the exception class. An abrupt kill may leave no summary. The recording duration includes menus and pauses, so it can exceed the in-game time.

The [recording format and local catalog](wukong-experiments.md#шаг-2-каталог-и-запись-попыток) describe optional labels for the game version (`--game-version`), event (`--event-version`), emulator (`--avd-profile`) and known talents (repeat `--talent`). Omit unknown values.

The experimental [Frost Crescent filter](wukong-experiments.md#фильтр-frost-crescent) (`--frost-filter`) suppresses enemy detections on the hero’s own blue arcs. It is off by default. Overlapping enemies may be missed.

### Boss fights and movement

The goal is survival time. The clock keeps running during a boss fight. Ordinary waves last about nine seconds, so the pilot clears nearby threats and caps the incentive to chase enemies or XP. Skill choices favor health, healing, Second Wind and crowd control. Cloud Orbs and Max HP can unlock Nimbus Shield.

The pilot identifies the boss HUD and matches the width of the English title. Each flight sample records the current `tactic`.

| Tactic | When and how the pilot uses it |
|---|---|
| `wave` | On ordinary waves, keep room to dodge and prioritize approaching enemies. |
| `stall` | With more than half health, move off the firing line of Bat Queen, Thunder Owl King or Lantern Demon when safe. Homing weapons still fire. |
| `evade` | Drop the aim preference during a boss warning, when at least ten shots are nearby or when holding still risks even one close pass. Reassess on the next frame. |
| `finish` | Aim at Frost Dragon and unknown bosses when safe. For the first three bosses, stop prolonging the fight after a sustained loss of 10 pixels from the peak HP bar width or a drop to 16 pixels or less out of 33. |

Boss charges still trigger lateral movement. To reduce errors when projectiles cover the HP bar, the pilot uses the second widest reading from the last 18 observations. Thresholds are estimates from local runs. Above half health before the third Battle Supplies chest, the pilot favors upgrades it can aim away from the boss over Peach Missiles and Lightning Chain. After the third chest, these two weapons gain priority.

Two independent [E6 options](wukong-experiments.md#e6-первые-два-босса) default to `current`. With `--tempo first-two`, the pilot keeps aiming away from Bat Queen and Thunder Owl King even at low HP, then aims at Lantern Demon when safe. Dodges and shelter still take priority. With `--skills survival`, the pilot favors Max HP through level 3, then Frost Crescent and Fireworks. At 1–16 pixels of visible health out of 33 it takes Second Wind ahead of weapons, after Max HP. It defers Peach Missiles and Lightning Chain until the second Battle Supplies chest when other recognized options are available.

The pilot estimates the hero’s collision radius at 6 pixels on the 318 × 693 grid from the visible white marker. It adds 5 or 7 pixels for the projectile and a separate tracking margin. These are visual estimates. The game’s exact collision rules are unknown.

The planner compares four successive 135 ms moves. It first minimizes the number of predicted collisions on the immediate move. It then compares danger over the full path, including clearance from moving threats and exposure to red warning lanes. Only equally safe alternatives compete on position, aim, XP and movement costs. The planner keeps up to six distinct destinations per step. Only the first move is sent. The next frame updates the tracks and the plan.

After a flash hides the hero, the pilot waits for two verified gameplay frames before restoring contact. It can start the drag and send the first displacement on the same frame. Both inputs check focus, frame freshness and cancellation.

During Lantern Demon's screen-wide red attack, all controllers use the same shelter rule. The white inner rim has a radius of about 56 pixels. The outer countdown ring shrinks toward it. The pilot moves toward the inner center, keeping the marker within 38 pixels when reachable and dodging projectiles inside that area. It remembers the center for up to 160 ms across a brief occlusion. Losing contact, changing video generation or leaving the boss clears the target. Only verified gameplay frames can produce input.

### Compensating for touch latency

The pilot keeps the last sent destination for up to 95 ms. When a new frame still shows motion in progress, it projects the hero 65% of the remaining distance toward that destination. It ignores discrepancies over 72 pixels and clears the prediction on loss of contact or a new video generation. The pilot forecasts threats 75 ms beyond decision time. These estimates came from local emulator recordings and may vary by device. The first movement is converted back to a displacement from the observed hero so the drag keeps its original anchor.

### Offline dodge training

For continuous waves, HP, boss attack patterns and per-step training data, see the [survival simulator and PPO rollout guide](wukong-rl.md). The commands below run short dodge drills.

For version 5, use the [targeted boss exercises and paired long runs](wukong-rl.md#тренировка-атак-боссов). These compare the unassisted network on five specific attacks and the full movement controller on continuous waves. The weights load with the existing `--neural-boss --dodge-model` options.

From the project root, run the following commands with fresh output directories. These commands use the project's NumPy installation and run locally without connecting to a device.

```sh
uv run --locked python -m tools.train_wukong --updates 180 --seed 42 --trials 24 --out work/dodge
uv run --locked python -m tools.train_wukong --evaluate work/dodge/dodge.npz --tracked --seed 42 --trials 24 --out work/dodge/tracked
uv run --locked python -m tools.train_wukong --evaluate work/dodge/dodge.npz --tracked --seed 731 --trials 12 --seconds 30 --out work/dodge/long
```

Each update collects 15 episodes across three delays, three each for the first three bosses and six for Frost Dragon. The simulator combines three aimed Dragon arcs at about 108, 137 and 167 pixels per second with expanding rings. These estimates come from recorded trajectories. A step lasts 50 ms. Commands enter an absolute target queue with a delay of one, two or three steps before movement starts. Collision checks sweep the full segment. Each training episode lasts up to eight seconds with three hit points and 400 ms of invulnerability after a hit. The `--seconds` option changes only the evaluation horizon. These are training assumptions. The simulator omits weapons, upgrades, healing, boss deaths, regular waves and screen recognition.

The PPO actor ranks 15 movements using projected clearance and crowding at five horizons, distance to the edges and movement length. Version 2 also receives distance to red warning cells, their density, the minimum margin to the edges, the fraction of four neighboring exits that remain open after 240 ms and a separate small-enemy proximity signal. The reward is one point per second, minus 2 per hit and another 3 on death. Training reduces the survival reward within 42 pixels of an edge and penalizes targeting red lanes and losing exits. The model may still retreat to the edge to dodge a hit. Only the actor is saved in `dodge.npz`. Version 3 adds swept clearance during the move and crowding along trajectories passing the destination within 1.05 seconds. Both contribute to the training penalty. Version 1 and 2 models still load with their original feature sets. Keep weights and reports in the ignored `work/` directory.

To mix real volleys with synthetic fights, substitute local attempt directories containing `samples.jsonl` in this example. Reserve an entire separate attempt for evaluation. Use `--initial` to fine-tune a previous actor with zero weights on new inputs and a fresh critic. The optional `--compare` model runs on the same recorded windows with the same delays and current movement rules. Keep the evaluation attempt out of the initial training set too.

```sh
uv run --locked python -m tools.train_wukong --updates 180 --seed 415 --trials 12 --tracked --out work/dodge-v3 --initial work/dodge/dodge.npz --recordings path/to/train-a path/to/train-b --holdout path/to/test --compare work/dodge/dodge.npz
```

With suitable recordings, one third of the episodes for each boss use recorded tracks. The others use synthetic attacks, including noisy tracking. The reader splits clips at menus, boss changes and capture gaps over 240 ms. It keeps recorded frame times, projectile IDs, sizes, enemy tracks and warning cells. Only collision scoring uses the next frame, matching shot IDs across the interval. Each replay starts at the recorded position and then follows the model’s own commands. The attacks stay on their recorded trajectories and warning cells cover only the original detection strip. Missing or misidentified objects can distort results. Test windows contain 20–160 intervals and run with delays of one, two and three frames.

The benchmark runs the same held-out seeds and delays for each controller. Synthetic aimed attacks respond to the hero, so trajectories can differ. The default benchmark supplies projectile velocities. With `--tracked`, the simulator drops 8% of detections at random and perturbs each coordinate by up to one pixel before passing detections to the live tracker. This is a stress test with synthetic noise. The report in `results.json` lists mean hits taken, mean seconds alive, the fraction surviving the full episode and the mean fraction of frames at y ≥ 575. These metrics do not predict a Time Attack record.

| Controller | Live option for the single-attempt tool |
|---|---|
| `baseline` | Offline reference using the earlier timing estimate. |
| `compensated` | Default planner with touch latency compensation. |
| `hybrid` | Add `--dodge-model work/dodge/dodge.npz`. During evasion, network preferences break safety ties. |
| `network` | Add both `--dodge-model work/dodge/dodge.npz` and `--neural-boss`. The network ranks dodges among the moves with the fewest immediate collisions. On the first three bosses the planner handles both stalling and aiming when safe and the boss center is visible. It also handles ordinary waves. Lantern Demon shelter takes priority over both. |

Model loading happens before device access. Add `--boss-model "Thunder Owl King" work/dodge/dodge.npz` to override the default weights for one boss. Repeat with a different name for additional overrides. In neural mode the Dragon uses a 50 ms projection from decision time to keep the nearest row in the collision check. Other bosses retain 75 ms. All modes retain focus, cancellation, frame freshness and reward checks.

### Local training data

Each invocation prints a private attempt directory under the user data directory’s `time-attack/` folder. Use `--no-record` to disable recording. Data stays on the machine. Keep it out of Git and builds.

- `samples.jsonl` contains observations, projected movement commands, contact coordinates, offers and the final time when readable. Time is in seconds relative to the start of recording. Points use the 318 × 693 game grid. Each track stores ID, last x and y, horizontal and vertical speeds in pixels per second and seconds since last seen. Enemy and projectile IDs use separate counters. Pressure 512 starts or moves a contact and 0 releases it. Each flight record also includes the estimated boss name and center, larger projectile positions and the planned sequence of relative movements in `path`. Only its first step is the requested `delta`.
- `hero` is the observed position and `plan_origin` is the projected position. The first displacement in `path` is relative to `hero`. A standalone neural decision has one step. The one-step `shelter` tactic overrides the network. The optional `shelter` field records the detected center. Older logs lack this label, and projectile replay does not score the blast.
- Numbered JPEGs record recognized gameplay at up to five frames per second plus estimated damage events. A flight sample links to its image. Detections are automatic labels and can be wrong, especially during overlapping effects.
- `summary.json` includes the in-game result, wall time, sample and movement counts, skills and approximate damage events from the visible HP bar. Reaction times cover capture to decision including any input RPC, excluding the subsequent game animation.
