# Rogue Bot Portable for Windows x64

## First launch

1. Download **RogueBot-v…-windows-x64.zip** from **Assets** in the [latest release](https://github.com/dev-af-alex/rogue-bot/releases/latest). The source archives contain only code. To verify the ZIP, download its `.sha256` file too. In PowerShell, open the download directory and compare `Get-FileHash .\RogueBot-v*-windows-x64.zip` with the hash in that file.
2. Extract the entire ZIP. Keep `_internal` next to **RogueBot.exe** and run the executable. If the browser stays closed, open the [local dashboard](http://127.0.0.1:8765). Keep the console open. The language selector in the header offers **Auto**, **English** and **Русский** during setup and play. Auto follows your browser preferences and falls back to English.
3. Wait for setup to verify and unpack scrcpy, Tesseract and the English OCR model. You can run Portable without installing Python, Node.js or Docker.
4. Skip sign-in for local recognition. To enable Codex fallback, click **Sign in** and finish signing in through ChatGPT. You can do this later.
5. If ADB is missing, read [Google’s terms](https://developer.android.com/studio/terms) and click **Accept and download**. Setup downloads Platform-Tools from Google and checks SHA-256. You can also use ADB from `PATH` or place the extracted `platform-tools` folder next to the executable.
6. Enable USB debugging, connect the phone with a data cable, unlock it and authorize the PC. Click **Check again**. If the phone is missing, check the cable and [manufacturer’s USB driver](https://developer.android.com/studio/run/oem-usb). Disconnect other devices and close emulators.
7. Click **Go to game**. Open Rogue Legend in English at 1272×2772 in portrait mode. Setup checks the ADB connection. The bot checks the game screen when you start a series.

Once connected, subsequent launches open the dashboard. Use **Setup** to repeat checks or check GitHub Releases for updates. To update, close the program and extract the new ZIP to a separate folder.

### Android Emulator instead of a phone

The Windows dashboard starts Android with 8 GiB of RAM and host GPU rendering. If your graphics driver is unstable, shut down the AVD, close the panel, set `$env:ROGUE_GPU = 'swiftshader'` in PowerShell and run `.\StartEmulator.cmd` from that shell. Set `$env:ROGUE_GPU = 'host'` before the next panel launch to restore hardware rendering. Keep enough memory free for Windows and the dashboard as well. SwiftShader avoids the host OpenGL driver and can increase CPU usage. These settings apply at launch and leave the saved AVD profile unchanged.

On Windows the dashboard requests HighQoS for itself at startup and for the QEMU process it launches. This may increase power use. The system power plan and CPU affinity stay unchanged. If Windows declines the request, the dashboard logs a warning and continues. **Capture** shows the incoming gRPC frame rate. The Windows video stream can display up to 30 fps.

Install the Android SDK with Emulator and Platform-Tools. Create a Google Play x86_64 AVD named `RogueLegend37` at 1272×2772, 480 dpi. Use a visible window to install Rogue Legend and complete sign-in, then close the emulator. Set `ANDROID_HOME` if your SDK is outside `%LOCALAPPDATA%\Android\Sdk`.

Run **StartEmulator.cmd** next to **RogueBot.exe**. The [emulator dashboard](http://127.0.0.1:8766) checks the tools and the installed profile while Android is off. Click **Go to game**, then **Start emulator**. The panel opens the game without starting a series. Use **Start stream** to check the screen. Stop any active series and close the stream to see **Restart** and **Power off** below **Device**. Only the panel process that launched the AVD can power it off. Setup for a phone and for an AVD is confirmed separately.

### Capture and OCR diagnostics

Recognition and live view share a scrcpy stream. Recognition works with live view off. Portable includes scrcpy-server and the PyAV decoder. For ADB screenshots, set `$env:ROGUE_CAPTURE="adb"` in PowerShell before launch. To switch back, run `Remove-Item Env:ROGUE_CAPTURE` and restart.

Portable includes the Tesseract CLI, DLLs and English model. Its self-test checks native OCR even with Cyrillic paths. To test CLI recognition, set `$env:ROGUE_OCR="cli"` in PowerShell before launch.

## Files and settings

Copy the [example](docs/config.example.toml) to `%LOCALAPPDATA%\RogueBot\config.toml`. Restart after editing it.

Setup extracts verified tools to `%LOCALAPPDATA%\RogueBot\tools`. Each check restores missing or damaged files from the bundle. If `_internal` itself is damaged, extract the original ZIP again. Codex CLI manages sign-in under your Windows profile. Deleting the program folder leaves you signed in to ChatGPT.

## Start a series

1. Open Adventure on the phone and hide notifications. Run `RogueBot.exe` or `Start.cmd`. If needed, open the [local dashboard](http://127.0.0.1:8765). Keep the program window open.
2. Choose **Elite** for chapter 82 by default or **Adventure** for the current normal chapter. You can change the Elite chapter number. The bot switches modes, opens Star Challenge and taps READY on the selected chapter. Each Elite start requires a verified 3× Reward for 15 energy. Adventure costs 5 energy per start.
3. Enter the run count, review the total cost and click **Start series**. The bot keeps the multiplier even if energy is low. For live view, click **Start stream** in Chrome or Edge. The entire phone screen is visible, including notifications.
4. Click **Pause** to suspend commands or **Stop** to end the series. Automatic rolls already in progress continue. Closing the tab leaves the bot running.

Screenshots and logs stay in `%LOCALAPPDATA%\RogueBot\series`. Keep recordings private. Only with your explicit permission can the bot send Codex a smaller copy of an unfamiliar screen with the top strip masked. Notifications below the mask may remain visible. Codex uses subscription quota.

In **Revive Now!**, the bot may tap the right-hand **Free** button with the video icon. The game skips the ad if you have a pass. Otherwise, an ad may play. The bot never chooses the gem option.

## Troubleshoot an interrupted series

Open the latest series folder in `%LOCALAPPDATA%\RogueBot\series`. Its `errors.log` records the time, stage and cause, even when startup checks fail before the first screenshot. For dashboard launch errors, check `series\errors.log`.

On an unchanged screen, the bot calls Codex at most twice before the next action. In **Kidnapped!**, it preserves health by paying 100 shop tokens only after verifying both options, the price and sufficient funds.

## Development

For Android Emulator development, follow the [Windows setup and gRPC checks (in Russian)](docs/windows-avd.md).

To run from source, install uv, 64-bit Python 3.14, ADB and Tesseract with English language data. Run `Start.cmd`. Codex fallback also requires Codex CLI on `PATH` and ChatGPT sign-in.

To build locally, install uv, 64-bit Python 3.14, Git, CMake and Visual Studio with C++ build tools. Run `Build.cmd` from the repository root. It creates an isolated environment, builds OCR if needed and writes the ZIP and SHA-256 checksum to `dist`. When changing the vcpkg version, rebuild OCR with `./packaging/build-ocr.ps1`. Set the app version in `pyproject.toml`.
