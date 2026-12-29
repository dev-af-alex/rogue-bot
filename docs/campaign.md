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
