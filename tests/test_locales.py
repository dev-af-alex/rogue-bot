"""Translation contracts for dashboard resources and the shared error catalog."""

import os
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rogue_bot.bootstrap.config import defaults
from rogue_bot.bootstrap.messages import CATALOGS, Message, panel_error
from rogue_bot.domain.decisions import TAPS

INTERFACES = Path(__file__).resolve().parents[1] / "src/rogue_bot/interfaces"


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.keys = set()
        self.literals = set()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name.startswith("data-i18n"):
                self.keys.add(value)
            if name in {"aria-label", "title", "placeholder"}:
                self.literals.add(value)

    def handle_data(self, data):
        if re.search(r"[^\W\d_]", data):
            self.literals.add(data.strip())


class LocalesTest(unittest.TestCase):
    def test_language_precedence_and_validation(self):
        with (
            TemporaryDirectory() as folder,
            patch("rogue_bot.bootstrap.config.data_dir", return_value=Path(folder)),
            patch.dict(os.environ),
        ):
            os.environ.pop("ROGUE_LANGUAGE", None)
            self.assertEqual(defaults().language, "auto")
            Path(folder, "config.toml").write_text('language = "ru"')
            self.assertEqual(defaults().language, "ru")
            os.environ["ROGUE_LANGUAGE"] = "en"
            self.assertEqual(defaults().language, "en")
            os.environ["ROGUE_LANGUAGE"] = "unsupported"
            with self.assertRaisesRegex(ValueError, "Unsupported dashboard language"):
                defaults()

    def test_nested_errors_keep_keys_and_english_log_text(self):
        size = Message("frame_size", width=720, height=1280)
        error = RuntimeError(Message("scrcpy_error", error=size))
        self.assertIn("received a 720×1280 frame", str(error))
        self.assertEqual(panel_error(error)["params"]["error"], size.payload())

    def test_catalogs_match(self):
        def signature(table):
            keys = {}
            for group, items in table.items():
                for key, text in items.items():
                    path = f"{group}.{key}"
                    forms = text if isinstance(text, dict) else {"other": text}
                    self.assertIn("other", forms, path)
                    for value in forms.values():
                        self.assertTrue(value.strip(), path)
                        fields = {k for _, k, _, _ in Formatter().parse(value) if k}
                        self.assertEqual(keys.setdefault(path, fields), fields, path)
            return keys

        self.assertTrue({"en", "ru"} <= CATALOGS.keys())
        expected = signature(CATALOGS["en"])
        for code, catalog in CATALOGS.items():
            with self.subTest(language=code):
                self.assertEqual(signature(catalog), expected)
                self.assertTrue(TAPS.keys() <= catalog["actions"].keys())
        self.assertTrue(
            {"one", "few", "many", "other"} <= CATALOGS["ru"]["analytics"]["skipped"].keys()
        )

    def test_dynamic_action_and_rejection_keys(self):
        from rogue_bot.application.recognition import safe_model_view
        from rogue_bot.domain.modes import SCROLL

        actions = {
            *SCROLL,
            "cast",
            "reel",
            "quick_ad",
            "quick_energy",
            "patrol_reset",
            "exchange_max",
            "exchange_one",
        }
        reasons = {
            safe_model_view({"screen": screen}, None)["reason"]
            for screen in ("minigame", "event")
        }
        for code, catalog in CATALOGS.items():
            with self.subTest(language=code):
                self.assertFalse(actions - catalog["actions"].keys())
                self.assertFalse(reasons - catalog["reason"].keys())
                self.assertIn("stale_frame", catalog["errors"])

    def test_dashboard_uses_catalog_keys(self):
        page = Markup()
        page.feed((INTERFACES / "index.html").read_text(encoding="utf-8"))
        self.assertLessEqual(page.literals, {"Rogue Bot", "Android Debug Bridge"})
        static = INTERFACES / "static"
        for path in static.iterdir():
            if path.suffix not in {".js", ".css"}:
                continue
            code = path.read_text(encoding="utf-8")
            self.assertNotRegex(code, r"[А-Яа-яЁё]", path.name)
            self.assertNotRegex(
                code,
                r"""(?:content:|\.textContent\s*=)\s*['"](?!Rogue Bot )[A-Za-z]""",
                path.name,
            )
            page.keys.update(re.findall(r"""['"]([a-z_]+\.[a-z0-9_]+)['"]""", code))
        for key in page.keys:
            group, name = key.split(".")
            self.assertIn(name, CATALOGS["en"][group], key)
