"""Compare the built wheel with its source resources before installing it in CI."""

from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from rogue_bot.bootstrap.self_test import REQUIRED_RESOURCES, check_resources


def verify_wheel(wheel, package):
    check_resources(package)
    required = set(REQUIRED_RESOURCES)
    required.update(path.relative_to(package).as_posix() for path in package.rglob("*.pyi"))
    for folder in ("interfaces/static", "locales"):
        required.update(
            path.relative_to(package).as_posix()
            for path in (package / folder).rglob("*")
            if path.suffix in {".js", ".css", ".toml"}
        )
    with ZipFile(wheel) as archive:
        for name, count in Counter(archive.namelist()).items():
            if count > 1:
                raise ValueError(f"Duplicate wheel entry: {name}")
        resources = {
            entry.filename.removeprefix("rogue_bot/")
            for entry in archive.infolist()
            if entry.filename.startswith("rogue_bot/")
            and not entry.is_dir()
            and not entry.filename.endswith((".py", ".proto"))
        }
        if resources != required:
            raise ValueError(f"Unexpected or missing resources: {sorted(resources ^ required)}")
        for name in required:
            content = archive.read(f"rogue_bot/{name}")
            if not content or content != (package / name).read_bytes():
                raise ValueError(f"Empty or changed resource: {name}")


if __name__ == "__main__":
    (wheel,) = Path("dist").glob("*.whl")
    verify_wheel(wheel, Path("src/rogue_bot"))
