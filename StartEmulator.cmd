@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "ANDROID_SERIAL=emulator-5554"
set "ROGUE_MANAGED_AVD=1"
set "ROGUE_CAPTURE=grpc-rgb"
uv run --locked --no-dev rogue-panel --port 8766 %*
if errorlevel 1 (
    pause
    exit /b 1
)
