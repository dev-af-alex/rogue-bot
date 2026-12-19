"""External dependency checks for the local launcher."""

import subprocess

import vision
from codex_bridge import codex_environment, codex_executable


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
