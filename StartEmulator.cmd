@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "ANDROID_SERIAL=emulator-5554"
set "ROGUE_MANAGED_AVD=1"
set "ROGUE_CAPTURE=grpc-rgb"
if exist "%~dp0RogueBot.exe" (
    "%~dp0RogueBot.exe" --port 8766 %*
) else (
    uv run --locked --no-dev rogue-panel --port 8766 %*
)
if errorlevel 1 (
    if /i not "%~1"=="--self-test" pause
    exit /b 1
)
