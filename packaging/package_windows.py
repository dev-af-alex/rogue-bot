"""Reproducible inputs for the portable build. Only run on the build host."""

import json
import shutil
import sys
import tarfile
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile
from zipfile import Path as ZipPath

from rogue_bot.adapters.device import scrcpy
from rogue_bot.adapters.installer import digest, download
from rogue_bot.bootstrap.portable import VERSION

BUILD = Path("build")
BUNDLE = BUILD / "portable"
DIST = Path("dist/RogueBot")
GRPC_ROOTS_PATH = "_internal/grpc/_cython/_credentials/roots.pem"
# grpcio 1.86.1 ships the same public CA bundle with two line endings.
GRPC_ROOTS_SHA256 = {
    "9bd023da20f08bb2e5def606265e487cd08542837ea29938f1e13c07b6a6b1f4",  # LF
    "d05a298108cd749e707d1f85968909dafd35e3fbf32fd44fcfffabc3e1db6944",  # CRLF
}
CODEX = "rust-v0.179.0"
CODEX_SOURCE = f"https://raw.githubusercontent.com/openai/codex/{CODEX}"
MODEL_SOURCE = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0"
INPUTS = {
    scrcpy.NAME: (scrcpy.URL, scrcpy.SHA256),
    "scrcpy-LICENSE": (
        f"https://raw.githubusercontent.com/Genymobile/scrcpy/v{scrcpy.SERVER}/LICENSE",
        "5e6597827749877cca06765747bf29ed9205ed5021c6aec1ad42373711bcda05",
    ),
    "codex.tar.gz": (
        f"https://github.com/openai/codex/releases/download/{CODEX}/codex-package-x86_64-pc-windows-msvc.tar.gz",
        "8de841b1c6a3615a95f573ea20825d8b1f7f3c545a8dc6ebc5c1e0fcb0c1cf16",
    ),
    "eng.traineddata": (
        f"{MODEL_SOURCE}/eng.traineddata",
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    ),
    "LICENSE": (
        f"{CODEX_SOURCE}/LICENSE",
        "d17f227e4df5da1600391338865ce0f3055211760a36688f816941d58232d8dc",
    ),
    "NOTICE": (
        f"{CODEX_SOURCE}/NOTICE",
        "9d71575ecfd9a843fc1677b0efb08053c6ba9fd686a0de1a6f5382fd3c220915",
    ),
    "ENG-LICENSE": (
        f"{MODEL_SOURCE}/LICENSE",
        "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    ),
    "rg-LICENSE": (
        "https://raw.githubusercontent.com/BurntSushi/ripgrep/15.1.0/LICENSE-MIT",
        "0f96a83840e146e43c0ec96a22ec1f392e0680e6c1226e6f3ba87e0740af850f",
    ),
}


def prepare():
    from tempfile import TemporaryDirectory

    cache = BUILD / "downloads"
    for name, (url, checksum) in INPUTS.items():
        download(url, checksum, cache / name)
    BUNDLE.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=BUILD) as folder:
        root = Path(folder)
        with tarfile.open(cache / "codex.tar.gz") as package:
            expected = {
                (PurePosixPath("codex") / member.name).as_posix()
                for member in package.getmembers()
                if member.isfile()
            }
            if "codex/bin/codex.exe" not in expected:
                raise RuntimeError("Missing portable Codex executable")
            package.extractall(root / "codex", filter="data")
        (root / "ocr/tessdata").mkdir(parents=True)
        ocr = BUILD / "ocr"
        if not any(ocr.glob("*tesseract*.dll")):
            raise RuntimeError("Run build-ocr.ps1 to build the Tesseract DLL")
        for binary in [ocr / "tesseract.exe", *ocr.glob("*.dll")]:
            expected.add(f"ocr/{binary.name}")
            shutil.copyfile(binary, root / "ocr" / binary.name)
        expected.update(("ocr/tessdata/eng.traineddata", scrcpy.NAME))
        shutil.copyfile(cache / "eng.traineddata", root / "ocr/tessdata/eng.traineddata")
        shutil.copyfile(cache / scrcpy.NAME, root / scrcpy.NAME)
        manifest = {}
        with ZipFile(BUNDLE / "tools.zip", "w", ZIP_DEFLATED, compresslevel=5) as archive:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    relative = path.relative_to(root)
                    check_public_file(path, relative)
                    name = relative.as_posix()
                    manifest[name] = digest(path)
                    archive.write(path, name)
        (BUNDLE / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        verify_tools(BUNDLE, expected)


def verify_tools(bundle, expected):
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    if set(manifest) != expected:
        raise RuntimeError("Portable tool manifest differs from the build inputs")
    with ZipFile(bundle / "tools.zip") as archive:
        names = archive.namelist()
        if set(names) != expected or len(names) != len(expected):
            raise RuntimeError("Unexpected, missing or duplicate tool in tools.zip")
        for name in names:
            if digest(ZipPath(archive, name)) != manifest[name]:
                raise RuntimeError(f"Portable tool checksum mismatch: {name}")


def check_public_file(path, name):
    if name.as_posix() == GRPC_ROOTS_PATH:
        if digest(path) not in GRPC_ROOTS_SHA256:
            raise RuntimeError(f"Unexpected gRPC CA bundle: {name}")
        return
    filename = name.name.casefold()
    directories = {part.casefold() for part in name.parts[:-1]}
    if (
        directories & {"series", "runs", ".codex", ".aws", ".ssh", ".agents"}
        or filename in {"auth.json", ".env", "recording.json", "config.toml"}
        or filename.startswith(("adbkey", ".env.", "credentials"))
        or name.suffix.casefold().startswith((".db-", ".sqlite"))
        or name.suffix.casefold()
        in {".db", ".log", ".pem", ".key", ".p12", ".pfx", ".png", ".jpg", ".jpeg"}
    ):
        raise RuntimeError(f"Unexpected private file: {name}")


def license_text(package: str, *paths: str) -> str:
    from importlib.metadata import distribution

    dist = distribution(package)
    for path in paths:
        if text := dist.read_text(path):
            return text
    raise RuntimeError(f"Missing license for {package}")


def release():
    licenses = DIST / "licenses"
    shutil.copytree(BUILD / "ocr/licenses", licenses / "ocr", dirs_exist_ok=True)
    (licenses / "PyAV-LICENSE.txt").write_text(
        license_text("av", "licenses/LICENSE.txt"), encoding="utf-8"
    )
    for package in ("grpcio", "protobuf", "psutil"):
        text = license_text(package, "licenses/LICENSE", "LICENSE")
        (licenses / f"{package}-LICENSE.txt").write_text(text, encoding="utf-8")
    for name in ("LICENSE", "NOTICE", "ENG-LICENSE", "rg-LICENSE", "scrcpy-LICENSE"):
        shutil.copyfile(BUILD / "downloads" / name, licenses / name)
    shutil.copyfile("WINDOWS.md", DIST / "WINDOWS.md")
    shutil.copyfile("StartEmulator.cmd", DIST / "StartEmulator.cmd")
    if not (licenses / "ocr/tesseract.txt").is_file():
        raise RuntimeError("Missing Tesseract license")
    # PyInstaller copies data into _internal. Release only the verified input pair.
    packaged = DIST / "_internal/rogue_bot/bootstrap/portable"
    for filename in ("manifest.json", "tools.zip"):
        if digest(packaged / filename) != digest(BUNDLE / filename):
            raise RuntimeError(f"Modified portable resource: {filename}")
    target = DIST.parent / f"RogueBot-v{VERSION}-windows-x64.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for path in sorted(DIST.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(DIST)
            check_public_file(path, name)
            method = ZIP_STORED if path.name == "tools.zip" else ZIP_DEFLATED
            archive.write(path, name.as_posix(), compress_type=method)
    target.with_suffix(".zip.sha256").write_text(
        f"{digest(target)}  {target.name}\n", encoding="ascii", newline="\n"
    )


if __name__ == "__main__":
    {"prepare": prepare, "release": release}[sys.argv[1]]()
