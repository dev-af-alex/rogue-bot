"""External dependency checks for the local launcher."""

import subprocess

from rogue_bot.adapters.codex import codex_environment, codex_executable
from rogue_bot.adapters.vision import ocr as vision


def check_login():
    result = subprocess.run(
        [codex_executable(), "login", "status"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        env=codex_environment(),
    )
    lines = (result.stdout + "\n" + result.stderr).splitlines()
    if result.returncode or not any(
        line.strip() == "Logged in using ChatGPT" for line in lines
    ):
        raise RuntimeError("Выполни codex login и выбери вход через ChatGPT.")


def check_ocr():
    result = subprocess.run(
        [vision.OCR, "--list-langs"],
        env=vision.ENV,
        cwd=vision.OCR_CWD,
        capture_output=True,
        timeout=10,
        check=True,
    )
    if b"eng" not in (result.stdout + result.stderr).splitlines():
        raise RuntimeError("Установи английский язык eng в Tesseract OCR.")


def check_video():
    import av

    av.CodecContext.create("h264", "r")


def check_profile():
    from contextlib import closing

    from rogue_bot.adapters.device.phone import Phone

    with closing(Phone("adb")) as device:
        device.frame()


def main():
    import argparse

    from rogue_bot.bootstrap.config import data_dir, defaults
    from rogue_bot.bootstrap.portable import check_device

    parser = argparse.ArgumentParser(description="Проверка настройки без нажатий")
    parser.add_argument("--codex", action="store_true")
    parser.add_argument(
        "--offline", action="store_true", help="Без телефона и внешних клиентов"
    )
    args = parser.parse_args()
    print("Каталог данных", data_dir())
    checks = [
        ("Конфигурация", defaults),
        ("Декодер H.264", check_video),
        ("Tesseract eng", check_ocr),
    ]
    if not args.offline:
        checks.extend([("ADB", check_device), ("Фокус и разрешение", check_profile)])
        if args.codex:
            checks.append(("Codex", check_login))
    failed = False
    for name, check in checks:
        try:
            check()
            print(name, "OK")
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(name, error)
            failed = True
            if name == "ADB":
                break
    return int(failed)
