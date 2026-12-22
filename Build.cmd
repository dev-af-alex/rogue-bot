@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run Start.cmd first.
  goto failed
)
"%PY%" -m unittest || goto failed
"%PY%" -m pip install pyinstaller==6.22.3 || goto failed
if not exist "build\ocr\*tesseract*.dll" (
  powershell -NoProfile -File build-ocr.ps1 || goto failed
)
"%PY%" package_windows.py prepare || goto failed
"%PY%" -m PyInstaller --noconfirm --add-data "build/portable:portable" --onedir --console --name RogueBot --add-data "skills.json:." --add-data "index.html:." --collect-all av --add-binary ".venv/Lib/site-packages/av.libs:av.libs" --collect-submodules uvicorn launcher.py || goto failed
"%PY%" package_windows.py release || goto failed
echo Ready: dist\RogueBot\RogueBot.exe
if /i not "%~1"=="--ci" pause
exit /b 0
:failed
echo Build failed.
if /i not "%~1"=="--ci" pause
exit /b 1
