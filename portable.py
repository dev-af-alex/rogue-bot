"""Integrity checks and per-user tool installation for the Windows ZIP."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

VERSION = "1.0.0"
REPO = "dev-af-alex/rogue-bot"
ADB_URL = "https://dl.google.com/android/repository/platform-tools_r37.0.3-win.zip"
ADB_SHA = "89d108360a3bf2924d3bea837239edaccc22fd6ff5befd3787c4348a9fe4f09d"
ADB_FILES = {
    "platform-tools/adb.exe": "bae5ce98846b19caa74a34900850caa8b21d01976932b2ad83baeb5de5651aee",
    "platform-tools/AdbWinApi.dll": "ed20abfb8b423029a2278d3947c1a1235774afd1b0e0e08405591e6f1d237a49",
    "platform-tools/AdbWinUsbApi.dll": "ac658211ac7991ce581f4f2efff86358abdca8eb1bc0f38d7686cbf4215f7c1f",
    "platform-tools/NOTICE.txt": "50ba5419a9e1f9e1236dec2aabb18c0a179d225e29155567c9b0baf2fc94a302",
}


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verified(path, expected):
    return path.is_file() and digest(path) == expected


def install_stream(source, target, expected):
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with pending.open("wb") as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        if digest(pending) != expected:
            raise RuntimeError(f"Ошибка проверки SHA-256 для {target.name}.")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def download(url, expected, target):
    if not verified(target, expected):
        with urlopen(url, timeout=45) as source:
            install_stream(source, target, expected)


def restore(archive, dest, files):
    # Only filenames from our build manifest are eligible for extraction.
    with ZipFile(archive) as package:
        for name, checksum in files.items():
            target = dest / name
            if not target.resolve().is_relative_to(dest.resolve()):
                raise ValueError("Invalid tool path")
            if not verified(target, checksum):
                with package.open(name) as source:
                    install_stream(source, target, checksum)


def is_portable():
    return os.name == "nt" and getattr(sys, "frozen", False)


def prepare_tools():
    import codex_bridge
    import vision

    bundle = Path(__file__).with_name("portable")
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    dest = Path.cwd() / "tools" / VERSION
    restore(bundle / "tools.zip", dest, manifest)
    codex_bridge.PORTABLE_CLI = str(dest / "codex/bin/codex.exe")
    vision.OCR = str(dest / "ocr/tesseract.exe")
    # Tesseract reads narrow environment strings on Windows. Keep user names out.
    vision.OCR_CWD = dest / "ocr"
    vision.ENV["TESSDATA_PREFIX"] = "tessdata"


def prepare_adb(accepted=False):
    import phone

    dest = Path.cwd() / "tools" / "android-37.0.3"
    archive = dest / "platform-tools.zip"
    if not accepted and not archive.exists():
        return bool(shutil.which("adb"))
    if not accepted and not verified(archive, ADB_SHA):
        return False
    download(ADB_URL, ADB_SHA, archive)
    restore(archive, dest, ADB_FILES)
    phone.PORTABLE_ADB = str(dest / "platform-tools/adb.exe")
    return True


def require_one_device(output):
    states = [
        line.split("\t")[1].strip() for line in output.splitlines() if "\t" in line
    ]
    if not states:
        raise RuntimeError("Подключи телефон по USB, включи отладку и проверь драйвер.")
    if len(states) != 1:
        raise RuntimeError(
            "Оставь подключённым только один телефон и закрой эмуляторы."
        )
    if states[0] == "unauthorized":
        raise RuntimeError("Разблокируй телефон и подтверди отладку по USB.")
    if states[0] != "device":
        raise RuntimeError("Переподключи телефон и проверь USB-кабель.")


def check_device():
    from phone import adb_executable

    result = subprocess.run(
        [adb_executable(), "devices"], capture_output=True, timeout=15, check=True
    )
    require_one_device(result.stdout.decode(errors="replace"))


def latest_version():
    with urlopen(
        f"https://api.github.com/repos/{REPO}/releases/latest", timeout=10
    ) as response:
        return json.load(response)["tag_name"]
