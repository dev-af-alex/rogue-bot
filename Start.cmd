@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
where uv >nul 2>nul || goto missing
uv run --locked --no-dev rogue-panel || goto failed
exit /b 0
:missing
echo Install uv or use the Portable ZIP. See WINDOWS.md.
:failed
pause
exit /b 1
