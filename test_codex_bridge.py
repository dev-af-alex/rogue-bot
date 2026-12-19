import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from codex_bridge import codex_environment, inspect_game, parse_view, prepare_image


class CodexBoundaryTest(unittest.TestCase):
    def test_environment_uses_only_required_settings(self):
        names = (
            "OPENAI_API_KEY",
            "CODEX_API_KEY",
            "GH_TOKEN",
            "AWS_SECRET_ACCESS_KEY",
            "CODEX_ACCESS_TOKEN",
        )
        with patch.dict(os.environ, dict.fromkeys(names, "placeholder")):
            child = codex_environment()
        self.assertTrue(set(names).isdisjoint(child))
        self.assertIn("PATH", child)

    def test_upper_strip_removed_only_from_uploaded_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / "original.png"
            copy = Path(folder) / "copy.png"
            frame = np.full((1386, 636, 3), 255, np.uint8)
            cv2.imwrite(str(original), frame)
            prepare_image(original, copy)
            masked = cv2.imread(str(copy))
            self.assertFalse(masked[:144].any())
            self.assertTrue((masked[220:] == 255).all())
            self.assertTrue((cv2.imread(str(original)) == frame).all())

    def test_expected_fields_only(self):
        self.assertEqual(
            parse_view('{"screen":"wait","extra":"data","gained":"Ice Wall"}'),
            {"screen": "wait"},
        )
        for invalid in [
            "{}",
            '{"screen":"bogus"}',
            '{"screen":"dice","points":"16"}',
            '{"screen":"skills","skills":[{}]}',
            '{"screen":"shop","skills":["a"]}',
            '{"screen":"skills","skills":["Ice Wall"],"settled":true}',
            '{"screen":"event","side":"other"}',
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_view(invalid)

    @patch("codex_bridge.prepare_image")
    @patch("codex_bridge.subprocess.run")
    def test_codex_prompt_uses_stdin(self, run, prepare):
        run.return_value = subprocess.CompletedProcess([], 0, '{"screen":"wait"}', "")
        self.assertEqual(
            inspect_game(Path("runs/1.png"), {"Ice Wall"}), {"screen": "wait"}
        )
        self.assertIn("Ice Wall", run.call_args.kwargs["input"])
        self.assertEqual(run.call_args.args[0][-1], "-")
        self.assertNotIn("runs/1.png", run.call_args.args[0])
        self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())

    @patch("codex_bridge.prepare_image")
    @patch("codex_bridge.subprocess.run")
    def test_stderr_is_not_logged(self, run, prepare):
        run.return_value = subprocess.CompletedProcess([], 1, "", "private diagnostics")
        with self.assertRaises(RuntimeError) as caught:
            inspect_game(Path("1.png"), set())
        self.assertNotIn("private diagnostics", str(caught.exception))

    @patch("codex_bridge.prepare_image")
    @patch("codex_bridge.subprocess.run")
    def test_elite_path_reports_shop_even_when_suggested_side_differs(
        self, run, prepare
    ):
        run.return_value = subprocess.CompletedProcess(
            [], 0, '{"screen":"path","side":"left","shop_side":"right"}', ""
        )
        view = inspect_game(Path("1.png"), set(), prefer_shop=True)
        self.assertEqual(view["shop_side"], "right")
        self.assertIn("always take it over a chest", run.call_args.kwargs["input"])
        inspect_game(Path("1.png"), set())
        self.assertNotIn("always take it over a chest", run.call_args.kwargs["input"])
