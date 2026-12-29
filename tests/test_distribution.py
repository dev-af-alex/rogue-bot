"""Check installed resources and release bundles without downloading or publishing."""

import json
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from rogue_bot.adapters.device import scrcpy
from rogue_bot.adapters.installer import digest
from rogue_bot.bootstrap import launcher

PROJECT = Path(__file__).resolve().parents[1]
PACKAGE = PROJECT / "src/rogue_bot"


class AssetTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree(PACKAGE / "interfaces/static", self.root / "interfaces/static")
        shutil.copytree(PACKAGE / "locales", self.root / "locales")
        self.index = self.root / "interfaces/index.html"
        shutil.copyfile(PACKAGE / "interfaces/index.html", self.index)
        (self.root / "domain").mkdir()
        shutil.copyfile(PACKAGE / "domain/skills.json", self.root / "domain/skills.json")
        shutil.copyfile(PACKAGE / "domain/build.json", self.root / "domain/build.json")

    def test_self_test_rejects_missing_events_script(self):
        (self.root / "interfaces/static/events.js").unlink()
        with (
            patch("sys.argv", ["rogue-panel", "--self-test"]),
            patch("rogue_bot.interfaces.dashboard.create_app"),
            patch("rogue_bot.interfaces.dashboard.index") as index,
            self.assertRaisesRegex(FileNotFoundError, "events.js"),
        ):
            index.return_value.path = self.index
            launcher.launch()

    def build_wheel(self):
        wheel = self.root / "sample.whl"
        with ZipFile(wheel, "w") as archive:
            for path in self.root.rglob("*"):
                if path.is_file() and path != wheel:
                    archive.write(path, "rogue_bot/" + path.relative_to(self.root).as_posix())
        return wheel

    def test_wheel_checks_protocol_stubs_against_the_source(self):
        stub = self.root / "example.pyi"
        stub.write_text("class Image: ...", encoding="utf-8")
        check = runpy.run_path(str(PROJECT / "packaging/verify_wheel.py"))["verify_wheel"]
        wheel = self.build_wheel()
        check(wheel, self.root)
        stub.write_text("class Other: ...", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "example.pyi"):
            check(wheel, self.root)

    def test_wheel_rejects_duplicate_entries_even_with_correct_content(self):
        check = runpy.run_path(str(PROJECT / "packaging/verify_wheel.py"))["verify_wheel"]
        wheel = self.build_wheel()
        with ZipFile(wheel, "a") as archive, self.assertWarns(UserWarning):
            archive.write(self.index, "rogue_bot/interfaces/index.html")
        with self.assertRaisesRegex(ValueError, "Duplicate.*index.html"):
            check(wheel, self.root)

    def test_wheel_matches_source_and_rejects_missing_or_empty_resources(self):
        check = runpy.run_path(str(PROJECT / "packaging/verify_wheel.py"))["verify_wheel"]
        wheel = self.build_wheel()
        check(wheel, self.root)
        (self.root / "interfaces/static/extra.js").write_text("export const ready = true")
        with self.assertRaisesRegex(ValueError, "extra.js"):
            check(wheel, self.root)
        with ZipFile(wheel, "a") as archive:
            archive.writestr("rogue_bot/interfaces/static/extra.js", b"")
        with self.assertRaisesRegex(ValueError, "extra.js"):
            check(wheel, self.root)


class PortableReleaseTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.packaging = runpy.run_path(str(PROJECT / "packaging/package_windows.py"))

    def test_no_private_files_in_release_tree(self):
        for name in (
            "series/step.png",
            "frame.png",
            "series/last.txt",
            "run.db-wal",
            "logs/errors.log",
            "recording.json",
            "config.toml",
            ".codex/history.jsonl",
            "credentials-old.json",
            ".env.local",
            "adbkey.pub",
            "personal.pfx",
        ):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"private")
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                self.packaging["check_public_file"](path, Path(name))

    def test_nested_tools_match_expected_components_and_file_hashes(self):
        check = self.packaging["verify_tools"]
        expected = {
            "codex/bin/codex.exe",
            "ocr/tesseract.exe",
            "ocr/libtesseract.dll",
            "ocr/tessdata/eng.traineddata",
            scrcpy.NAME,
        }
        source = self.root / "source"
        source.write_bytes(b"verified")
        checksum = digest(source)

        def bundle(names, *, bad_hash=False):
            with ZipFile(self.root / "tools.zip", "w") as archive:
                for name in names:
                    archive.write(source, name)
            manifest = dict.fromkeys(names, checksum)
            if bad_hash:
                manifest[scrcpy.NAME] = "0" * 64
            (self.root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        bundle(expected)
        check(self.root, expected)
        for names in (expected - {scrcpy.NAME}, expected | {"codex/secret.txt"}):
            bundle(names)
            with self.assertRaises(RuntimeError):
                check(self.root, expected)
        bundle(expected, bad_hash=True)
        with self.assertRaises(RuntimeError):
            check(self.root, expected)
        bundle(expected)
        with ZipFile(self.root / "tools.zip", "a") as archive:
            archive.writestr("config.toml", b"private")
        with self.assertRaises(RuntimeError):
            check(self.root, expected)
