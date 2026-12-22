@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "UV_PROJECT_ENVIRONMENT=build\windows-env"
set "PY=build\windows-env\Scripts\python.exe"
uv sync --locked --group windows || goto failed
"%PY%" -m unittest discover -s tests || goto failed
if not exist "build\ocr\*tesseract*.dll" (
  powershell -NoProfile -File packaging\build-ocr.ps1 || goto failed
)
"%PY%" packaging\package_windows.py prepare || goto failed
"%PY%" -m PyInstaller --clean --noconfirm packaging\RogueBot.spec || goto failed
"%PY%" packaging\package_windows.py release || goto failed
echo Ready: dist\RogueBot\RogueBot.exe
if /i not "%~1"=="--ci" pause
exit /b 0
:failed
echo Build failed. See WINDOWS.md.
if /i not "%~1"=="--ci" pause
exit /b 1
