import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from rogue_bot.adapters import codex as bridge
from rogue_bot.adapters.codex import codex_environment, inspect_game, parse_view, prepare_image


class CodexBoundaryTest(unittest.TestCase):
    def test_journal_links_cli_diagnostics_to_frame(self):
        from unittest.mock import Mock

        from rogue_bot.application.session import Run

        def respond(command, prompt, folder, timeout, stats):
            stats.update({"turn.started": 0.1, "answer": 2.5})
            return '{"screen":"wait"}'

        with (
            tempfile.TemporaryDirectory() as folder,
            patch("rogue_bot.application.session.lock_phone"),
            patch("rogue_bot.application.recognition.local", return_value=None),
            patch("rogue_bot.adapters.codex.run_cli", side_effect=respond),
        ):
            phone = Mock()
            phone.frame.return_value = np.zeros((2772, 1272, 3), dtype=np.uint8)
            run = Run(Path(folder), True, 1, phone=phone)
            try:
                run.series.phase = "playing"
                run.clock = Mock(return_value=0)
                run.step()
                run.clock.return_value = 1
                run.step()
                rows = run.db.execute(
                    "SELECT screen,metrics FROM calls JOIN call_details USING(frame)"
                ).fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][0], "wait")
                self.assertEqual(json.loads(rows[0][1])["answer"], 2.5)
                phone.tap.assert_not_called()
            finally:
                run.close()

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
            if masked is None:
                self.fail("Cannot read the masked image")
            self.assertFalse(masked[:144].any())
            self.assertTrue((masked[220:] == 255).all())
            np.testing.assert_array_equal(cv2.imread(str(original)), frame)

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

    @patch("rogue_bot.adapters.codex.prepare_image")
    @patch("rogue_bot.adapters.codex.run_cli")
    def test_codex_prompt_uses_stdin(self, run, prepare):
        run.return_value = '{"screen":"wait"}'
        image = Path("series/test/1.png")
        self.assertEqual(inspect_game(image, {"Ice Wall"}), {"screen": "wait"})
        self.assertIn("Ice Wall", run.call_args.args[1])
        self.assertEqual(run.call_args.args[0][-1], "-")
        self.assertNotIn(str(image), run.call_args.args[0])
        self.assertFalse(Path(run.call_args.args[2]).exists())

    def test_stderr_is_not_logged(self):
        with self.assertRaises(RuntimeError) as caught:
            bridge.run_cli(
                [
                    sys.executable,
                    "-c",
                    "import sys; sys.stdin.read(); sys.exit('private diagnostics')",
                ],
                "prompt",
                Path.cwd(),
                10,
                {},
            )
        self.assertNotIn("private diagnostics", str(caught.exception))

    def test_stream_requires_complete_turn_and_records_only_timings(self):
        events = [
            {"type": "thread.started", "thread_id": "private"},
            {"type": "turn.started"},
            {"type": "error", "message": "private"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "OK"}},
            {"type": "turn.completed"},
        ]
        command = [sys.executable, "-c", "import sys; print(sys.stdin.read())"]
        stats = {}
        payload = "\n".join(map(json.dumps, events))
        self.assertEqual(bridge.run_cli(command, payload, Path.cwd(), 10, stats), "OK")
        self.assertLessEqual(stats["turn.started"], stats["answer"])
        self.assertEqual(stats["errors"], 1)
        self.assertNotIn("private", str(stats))
        with self.assertRaises(RuntimeError):
            bridge.run_cli(command, payload.rsplit("\n", 1)[0], Path.cwd(), 10, {})

    def test_timeout_stops_cli(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            bridge.run_cli(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                "prompt",
                Path.cwd(),
                1,
                {},
            )

    @patch("rogue_bot.adapters.codex.prepare_image")
    @patch("rogue_bot.adapters.codex.run_cli", return_value='{"screen":"wait"}')
    def test_model_and_timeout(self, run, prepare):
        with patch.dict(
            os.environ,
            ROGUE_CODEX_MODEL="example",
            ROGUE_CODEX_TIMEOUT="25",
            ROGUE_CODEX_EFFORT="medium",
        ):
            inspect_game(Path("frame.png"), set())
        args = run.call_args.args
        self.assertEqual(args[0][args[0].index("--model") + 1], "example")
        self.assertIn('model_reasoning_effort="medium"', args[0])
        self.assertIn("--json", args[0])
        self.assertEqual(args[3], 25)
        with self.assertRaises(ValueError):
            bridge.Settings(timeout=0)

    @patch("rogue_bot.adapters.codex.prepare_image")
    @patch("rogue_bot.adapters.codex.run_cli")
    def test_elite_path_reports_shop_even_when_suggested_side_differs(self, run, prepare):
        run.return_value = '{"screen":"path","side":"left","shop_side":"right"}'
        view = inspect_game(Path("1.png"), set(), prefer_shop=True)
        self.assertEqual(view["shop_side"], "right")
        self.assertIn("always take it over a chest", run.call_args.args[1])
        inspect_game(Path("1.png"), set())
        self.assertNotIn("always take it over a chest", run.call_args.args[1])
