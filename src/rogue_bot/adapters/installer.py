"""Verified downloads and atomic installation of files from a trusted manifest."""

import hashlib
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

from rogue_bot.bootstrap.messages import Message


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
