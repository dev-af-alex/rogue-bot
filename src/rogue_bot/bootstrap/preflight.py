"""External dependency checks for the local launcher."""

import subprocess

from rogue_bot.adapters.codex import codex_environment, codex_executable
from rogue_bot.adapters.vision import ocr
from rogue_bot.bootstrap.messages import Message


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
        raise RuntimeError(Message("codex_login"))


def check_ocr():
    result = subprocess.run(
        [ocr.OCR, "--list-langs"],
        env=ocr.ENV,
        cwd=ocr.OCR_CWD,
        capture_output=True,
        timeout=10,
        check=True,
    )
    if b"eng" not in (result.stdout + result.stderr).splitlines():
        raise RuntimeError(Message("ocr_language"))


def check_video():
    import av

    av.CodecContext.create("h264", "r")


def check_profile():
    from contextlib import closing

    from rogue_bot.adapters.device.phone import Phone
    from rogue_bot.bootstrap.config import defaults

    mode = defaults().capture
    with closing(Phone(mode if mode.startswith("grpc") else "adb")) as device:
        device.frame()


def main():
    import argparse

    from rogue_bot.bootstrap.config import data_dir, defaults
    from rogue_bot.bootstrap.portable import check_device

    parser = argparse.ArgumentParser(
        description="Check setup without sending taps to the phone"
    )
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--offline", action="store_true", help="Skip phone and Codex checks")
    args = parser.parse_args()
    print("Data directory", data_dir())
    checks = [
        ("Configuration", defaults),
        ("H.264 decoder", check_video),
        ("Tesseract eng", check_ocr),
    ]
    if not args.offline:
        checks.extend([("ADB", check_device), ("Game focus and resolution", check_profile)])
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
