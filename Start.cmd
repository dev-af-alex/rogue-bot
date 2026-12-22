@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  py -3.14 -m venv .venv || goto failed
)
if not exist ".venv\rogue-installed-av19" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
  ".venv\Scripts\python.exe" -m unittest || goto failed
  echo ok> ".venv\rogue-installed-av19"
)
".venv\Scripts\python.exe" launcher.py || goto failed
pause
exit /b 0
:failed
echo See WINDOWS.md for setup and troubleshooting.
pause
exit /b 1
