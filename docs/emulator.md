# Android Emulator

[Rogue Bot](../README.md) · [Setup and controls](running.md) · [Recordings](recordings.md)

Use an Android 17 Google Play AVD named `RogueLegend37` with the game installed and a **1272×2772** portrait display. Keep the emulator and the dashboard local.

Install Android SDK Emulator and Platform-Tools. Create a Google Play x86_64 device at 480 dpi. Boot it with a window first, sign in, install Rogue Legend and open Adventure in English. Close the AVD before trying a managed launcher. See the [tested device profile (RU)](platforms.md#профиль-avd-для-воспроизведения).

Both launchers serve the [managed dashboard](http://127.0.0.1:8766). Opening it leaves Android off. Port 8766 alone does not enable power controls.

## Headless launcher on Windows

In [Windows Portable](../WINDOWS.md#android-emulator-instead-of-a-phone), use the script next to `RogueBot.exe`. From the source checkout, run [StartEmulator.cmd](../StartEmulator.cmd) or the IDEA configuration [Rogue Panel Emulator Windows](../.run/Rogue%20Panel%20Emulator%20Windows.run.xml). Set `ANDROID_HOME` if the SDK is outside `%LOCALAPPDATA%\Android\Sdk`. The [dashboard](http://127.0.0.1:8766) uses `emulator-5554` and authenticated `grpc` capture. It tries Windows named shared memory (`grpc-mmap`) first and falls back to `grpc-rgb` if necessary.

Windows uses `-gpu host` by default. To switch to software rendering, shut down the AVD, close the dashboard process and set `$env:ROGUE_GPU = 'swiftshader'` before running `.\StartEmulator.cmd`. Use `host` to switch back.

Click **Start emulator** to boot Android and open the game without starting a series. Use **Open game** to return from Android Home. Stop any active series and close the stream. **Restart** and **Power off** appear directly below **Device**. Confirm the action when prompted. On Windows, a new panel can reuse a matching AVD but cannot shut down an instance it did not launch.

## Headless launcher on Linux

The [launcher](../tools/emulator.sh) targets a systemd user session with the Android SDK in `$ANDROID_HOME` or `~/Android/Sdk`. For software rendering without NVIDIA preparation, use `ROGUE_GPU=swiftshader bash tools/emulator.sh` on a cold boot.

The GPU profile was tested on Ubuntu with `libnvidia-compute-595-server:amd64`, Mesa Zink and an RTX 4070 Ti SUPER. Prepare matching NVIDIA graphics and codec libraries once per driver version. This downloads packages into the user cache without installing system packages.

```sh
bash tools/emulator.sh --prepare
bash tools/emulator.sh
```

For subsequent launches use [Rogue Panel Emulator](../.run/Rogue%20Panel%20Emulator.run.xml) in IntelliJ IDEA or the second command. It serves the [emulator dashboard](http://127.0.0.1:8766) with `ANDROID_SERIAL=emulator-5554` and `ROGUE_CAPTURE=grpc`. Opening the dashboard leaves a powered-off AVD off.

For the device alone use `bash tools/emulator.sh --avd-only`. To stop it after closing the panel, run `systemctl --user stop roguelegend37-avd`. For CPU video encoding with GPU rendering, set `ROGUE_NVENC=0` when starting the panel.

## Device controls and recovery

1. Choose **Adventure** or **Elite** and the number of runs. Check the total energy. **Without Codex** is on by default.
2. Optionally select **Shut down the emulator after a successful series** under **Device**. This applies to one launch or resume. It requires a completed journal, including the final return to the menu. Defeats count as finished runs. Errors and manual stops leave the emulator available for inspection. Closing the tab leaves the series and its shutdown setting active.
3. Click **Start series**. The panel starts the headless AVD if needed, opens the game from Android Home and waits for a recognized screen. An existing game stays open. Use **Start emulator** to inspect the device before beginning a series, or **Open game** if another app is in front.
4. Expand **Device** for the renderer, display size, connection recoveries and capture statistics. The rate counts frames received during the last second. Age is measured from the emulator timestamp. The panel shows the active transport (`grpc-mmap` or `grpc-rgb`), buffer resets, overwritten frames and RGB fallbacks since the current stream started. Checking diagnostics alone never starts a stream. Enable browser alerts here or during a run. Keep the tab open to receive them.
5. For manual shutdown or restart, stop the series and close the stream. On Linux, power controls apply only to the matching `roguelegend37-avd` user service. On Windows, only the launching panel can shut down the AVD. Restart can lose unsaved progress.

The managed panel allows two automatic recovery attempts per launch for transient capture or foreground failures during Adventure and Elite. It keeps the worker, journal, run count and original time budget. If the game closes to Android Home it tries to reopen it. The bot must recognize a compatible screen before proceeding. A menu in place of an unfinished run, an unknown input outcome or a changed device requires intervention. Check **Start stream** and the action log. Use **Resume previous series** only after restoring the correct game screen. Fishing gestures require manual recovery.

## Game updates

When opening or restarting the emulator, opening the game or preparing a new Adventure or Elite series, the managed panel handles the English **New Update** prompt. It checks the Rogue Legend listing in Google Play, taps **Update** once, waits up to five minutes for a higher installed version and reopens the game. Android and Google Play must use English. The panel declines Rogue Legend's notification request. Other permission prompts require manual handling.

You can watch the stream during the check. **Stop checking** (or **Stop** during series preparation) stops further automation. Google Play may finish an installation already in progress. Once the check has stopped or failed and no series is active, you can use **Take control** on the verified Rogue Legend listing in Google Play, including its bottom sheet. Tap **Update** and wait for **Play** to reopen the game. Joining, resuming, connection recovery during play and Fishing Journey never initiate an update.

## Manual setup on other Linux configurations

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

For the CLI, use the same environment or pass `--capture grpc` with `ANDROID_SERIAL` set. The bot matches the AVD name and ports against the emulator's local discovery file and reads the token there. ADB checks focus and sends input. The standalone [Time Attack pilot](campaign.md#wukong-time-attack) uses gRPC for continuous touch and ADB for menu taps.

## Manual control in the emulator

1. On **Overview**, click **Start stream**. Viewing alone keeps the bot running. The GPU profile tries NVENC first and falls back to x264 if necessary. Both encoders stop when viewing ends.
2. Click **Take control** and wait for the gold outline. The bot finishes its current action and pauses. Click to tap or drag to swipe. The panel checks the displayed frame and foreground window. Manual taps go directly to the device, including purchase buttons. Manual skill choices are missing from the bot’s log.
3. Click **Continue** to hand control back to the bot. Exiting manual control, losing the stream, closing the tab or switching to analytics leaves a paused series paused. After an error, exit manual control and use **Resume previous series** once the game shows the expected screen. Avoid starting another run manually.

This control is available only in the gRPC viewer. Outside the verified Google Play update flow, bring Rogue Legend to the foreground before taking control.
