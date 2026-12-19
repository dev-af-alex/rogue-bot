"""Interactive Windows launcher. No phone input until the user confirms the chapter."""

import os
import subprocess
import sys
import time
from pathlib import Path

import vision
from bot import Run
from codex_bridge import codex_environment, codex_executable
from phone import Phone
from vision import home_title


def configure_windows():
    if os.name != "nt":
        return
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable if frozen else __file__).resolve().parent
    if frozen:
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    platform_tools = root / "platform-tools"
    if (platform_tools / "adb.exe").is_file():
        os.environ["PATH"] = (
            str(platform_tools) + os.pathsep + os.environ.get("PATH", "")
        )
    for parent in (root, Path(os.environ.get("ProgramFiles", r"C:\Program Files"))):
        exe = parent / "Tesseract-OCR" / "tesseract.exe"
        if exe.is_file():
            vision.OCR = str(exe)
            vision.ENV["TESSDATA_PREFIX"] = str(exe.parent / "tessdata")
            break
    data = Path(os.environ["LOCALAPPDATA"]) / "RogueBot"
    data.mkdir(parents=True, exist_ok=True)
    os.chdir(data)


def check_login():
    result = subprocess.run(
        [codex_executable(), "login", "status"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        env=codex_environment(),
    )
    if result.returncode or "chatgpt" not in (result.stdout + result.stderr).lower():
        raise RuntimeError("Выполни codex login и выбери вход через ChatGPT.")


def check_ocr():
    result = subprocess.run(
        [vision.OCR, "--list-langs"],
        env=vision.ENV,
        capture_output=True,
        timeout=10,
        check=True,
    )
    if b"eng" not in (result.stdout + result.stderr).splitlines():
        raise RuntimeError("Установи английский язык eng в Tesseract OCR.")


def check_phone(phone):
    chapter = home_title(phone.frame())
    if not chapter:
        raise RuntimeError("Открой Adventure с кнопкой START в английской версии игры.")
    return chapter


def run_series():
    check_login()
    check_ocr()
    phone = Phone()
    chapter = check_phone(phone)
    print(f"Глава {chapter}. Каждый старт расходует 5 энергии.")
    print("Незнакомые кадры будут отправлены в Codex. Скрой уведомления телефона.")
    value = input("Сколько забегов запустить? Enter для выхода > ").strip()
    if not value:
        return
    if not value.isdecimal() or int(value) < 1:
        raise ValueError("Укажи целое число от 1.")
    if check_phone(phone) != chapter:
        raise RuntimeError("Глава изменилась. Проверь экран.")
    folder = Path("runs") / time.strftime("%Y%m%d-%H%M%S")
    run = Run(folder, True, int(value), phone=phone)
    try:
        run.play()
    finally:
        run.db.close()
        run.lock.close()
    print("Серия завершена.")


def main():
    configure_windows()
    print("Rogue Bot · Журналы", Path.cwd() / "runs")
    choice = input("1 — проверка и запуск, 2 — панель, Enter — выход > ").strip()
    if choice == "1":
        run_series()
    elif choice == "2":
        import uvicorn

        from dashboard import app

        print("Открой http://127.0.0.1:8765 в браузере.")
        uvicorn.run(app, host="127.0.0.1", port=8765)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Остановлено.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("Ошибка", error)
        print("Проверь ADB, Tesseract и Codex по инструкции WINDOWS.md.")
        if getattr(sys, "frozen", False):
            input("Enter для выхода")
        sys.exit(1)
