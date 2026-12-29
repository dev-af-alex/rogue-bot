"""Offline checks for the catalogue importer."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import import_skills

SOURCE = """const SKILLS_VERSION = "test1"
{ name: "Fragile Cold", category: "Ice", rarity: "Rare", code: "a1", lv1: "A"
}
"""
EFFECTS = "".join(
    f"""<div class='se' data-s="{name} a status effect">From: Fragile Cold, other</div>"""
    for name in ("burn", "poison", "chill", "wound")
)


class ImportSkillsTest(unittest.TestCase):
    def test_local_catalog_and_effects(self):
        catalog = import_skills.parse(SOURCE)
        self.assertEqual(catalog["version"], "test1")
        self.assertEqual(catalog["skills"]["Fragile Cold"]["levels"], ["lv1"])
        effects = import_skills.effect_sources(EFFECTS, catalog["skills"])
        self.assertEqual(effects["chill"], ["Fragile Cold"])
        self.assertEqual(len(effects), 4)

    def test_bad_sources_are_rejected_with_context(self):
        with self.assertRaisesRegex(ValueError, "duplicate skill"):
            import_skills.parse(SOURCE + SOURCE.replace("Fragile Cold", "fragile cold"))
        with self.assertRaisesRegex(ValueError, "version"):
            import_skills.parse("")
        with self.assertRaisesRegex(ValueError, "category"):
            import_skills.parse(SOURCE.replace("category", "changed"))
        with self.assertRaisesRegex(ValueError, "burn"):
            import_skills.effect_sources(EFFECTS.replace("From:", "Changed:"), {})

    def test_failed_replace_preserves_catalog_and_removes_temporary_file(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = root / "skills.json"
        target.write_bytes(b"old")
        catalog = import_skills.parse(SOURCE)
        with patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            import_skills.write_catalog(target, catalog)
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(list(root.iterdir()), [target])
        import_skills.write_catalog(target, catalog)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), catalog)
