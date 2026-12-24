"""Integrity checks and per-user tool installation for the Windows ZIP."""

import hashlib
import json
import os
import shutil
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

from rogue_bot.bootstrap.config import data_dir, install_dir, is_portable
from rogue_bot.bootstrap.messages import Message

VERSION = version("rogue-bot")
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
            raise RuntimeError(Message("checksum", name=target.name))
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


def tools_dir():
    return data_dir() / "tools" / VERSION


def android_dir():
    return data_dir() / "tools" / "android-37.0.3"


def android_sdk():
    return Path(os.getenv("ANDROID_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk")


def adb_executable():
    bundled = android_dir() / "platform-tools/adb.exe"
    if is_portable() and verified(bundled, ADB_FILES["platform-tools/adb.exe"]):
        return str(bundled)
    local = install_dir() / "platform-tools/adb.exe"
    if os.name == "nt" and local.is_file():
        return str(local)
    if os.name == "nt" and os.getenv("ROGUE_MANAGED_AVD") == "1":
        sdk_adb = android_sdk() / "platform-tools/adb.exe"
        if sdk_adb.is_file():
            return str(sdk_adb)
    return shutil.which("adb")


def prepare_tools(*, codex=False):
    bundle = Path(__file__).with_name("portable")
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    if not codex:
        manifest = {k: v for k, v in manifest.items() if not k.startswith("codex/")}
    restore(bundle / "tools.zip", tools_dir(), manifest)


def prepare_adb(accepted=False):

    dest = android_dir()
    archive = dest / "platform-tools.zip"
    if not accepted and not archive.exists():
        return bool(adb_executable())
    if not accepted and not verified(archive, ADB_SHA):
        return False
    download(ADB_URL, ADB_SHA, archive)
    restore(archive, dest, ADB_FILES)
    return True


def require_one_device(output):
    states = [line.split("\t")[1].strip() for line in output.splitlines() if "\t" in line]
    if not states:
        raise RuntimeError(Message("no_phone"))
    if len(states) != 1:
        raise RuntimeError(Message("multiple_devices"))
    if states[0] == "unauthorized":
        raise RuntimeError(Message("unauthorized"))
    if states[0] != "device":
        raise RuntimeError(Message("offline"))


def check_device():
    executable = adb_executable()
    if not executable:
        raise RuntimeError(Message("adb_missing"))
    result = subprocess.run(
        [executable, "devices"], capture_output=True, timeout=15, check=True
    )
    output = result.stdout.decode(errors="replace")
    if serial := os.environ.get("ANDROID_SERIAL"):
        output = "\n".join(
            line for line in output.splitlines() if line.startswith(serial + "\t")
        )
    require_one_device(output)


def latest_version():
    with urlopen(
        f"https://api.github.com/repos/{REPO}/releases/latest", timeout=10
    ) as response:
        return json.load(response)["tag_name"]
