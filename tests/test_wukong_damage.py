import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.damage_wukong import attempt, audit, summarize


def samples():
    return [
        dict(
            capture=i / 20,
            image=f"{i}.jpg",
            damage=i in (79, 150),
            boss="Thunder Owl King" if i < 100 else None,
            hero=[100, 580 if i == 60 else 400],
            shots=[[]] * 10,
        )
        for i in range(300)
    ]


def reading(i, hp, maximum=120, **kwargs):
    return dict(image=f"{i}.jpg", hp=hp, maximum=maximum, **kwargs)


class DamageTest(unittest.TestCase):
    def test_loss_signals_and_controls(self):
        rows = samples()
        labels = [
            reading(0, 120),
            reading(60, 108),
            reading(180, 180, 180),
            reading(230, 162, 180),
        ]
        run = attempt(rows, labels)
        self.assertEqual(run, attempt(rows, labels))
        hit, second, false, *controls = run["windows"]
        self.assertEqual(
            (hit["start"], hit["frame"], hit["end"], hit["signal"]), (21, 61, 81, 80)
        )
        self.assertEqual(hit["fraction"], 0.1)
        self.assertEqual(second["scene"], "13–17")
        self.assertNotIn("signal", second)
        self.assertEqual(false["label"], "false_signal")
        self.assertEqual(run["changes"][0]["gain"], 72)
        self.assertEqual({w["label"] for w in controls}, {"matched", "random"})
        for control in controls:
            self.assertFalse(control["incomplete"])
            self.assertFalse(
                any(control["start"] <= i <= control["end"] for i in [61, 80, 151, 181, 231])
            )

    def test_unmeasured_and_ambiguous(self):
        run = attempt(
            samples(),
            [
                reading(0, 120, None),
                reading(60, 108, None),
                reading(145, 100),
                reading(299, 90, uncertain=True),
            ],
        )
        for w in run["windows"]:
            w["attempt"] = "a"
        first, changed, last, signal = run["windows"][:4]
        self.assertIsNone(first["fraction"])
        self.assertEqual(changed["label"], "uncertain")
        self.assertTrue(last["incomplete"])
        self.assertEqual(signal["label"], "unresolved_signal")
        scene = summarize({"a": run})["Thunder Owl King"]
        self.assertIsNone(scene["per_minute"])
        self.assertIsNone(scene["per_attack"])

    def test_release_splits_maneuver_without_losing_hp_or_delayed_signal(self):
        rows = []
        for i, row in enumerate(samples()):
            rows.append(dict(event="flight", **row))
            rows.append(dict(event="contact", pressure=0 if i % 20 == 10 else 512))
        data = "\n".join(map(json.dumps, rows)).encode()
        name = "attempt-up"
        split = dict(
            folds=[dict(validation=[name])],
            development=[name],
            final=[],
            samples_sha256={name: hashlib.sha256(data).hexdigest()},
            split_id="synthetic",
        )
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / name
            directory.mkdir()
            (directory / "samples.jsonl").write_bytes(data)
            result = audit(Path(tmp), split, {name: [reading(0, 120), reading(60, 108)]})
        windows = result["runs"][name]["windows"]
        self.assertFalse(any(w["label"] in ("matched", "random") for w in windows))
        hit = windows[0]
        self.assertEqual((hit["label"], hit["signal"]), ("loss", 80))
        self.assertFalse(hit["continuous"])
        self.assertEqual(hit["reset_after"], [31, 51, 71])
        self.assertEqual(hit["segments"], [[21, 31], [32, 51], [52, 71], [72, 81]])

    def test_uncertain_reading_affects_both_adjacent_drops(self):
        windows = attempt(
            samples(),
            [
                reading(0, 120),
                reading(60, 69, uncertain=True),
                reading(70, 56),
                reading(120, 43),
            ],
        )["windows"]
        self.assertEqual([w["label"] for w in windows[:3]], ["uncertain", "uncertain", "loss"])
        self.assertIsNone(windows[1]["fraction"])
        self.assertAlmostEqual(windows[2]["fraction"], 13 / 120)

    def test_refuse_reserved_or_malformed(self):
        with self.assertRaises(ValueError):
            attempt(samples(), [reading(10, 110), reading(0, 120)])
        with self.assertRaises(ValueError):
            attempt(samples(), [reading(0, 130)])

        name = "attempt-x"
        with self.assertRaises(ValueError):
            audit(
                Path("."),
                dict(folds=[dict(validation=[name])], development=[name], final=[name]),
                {name: []},
            )
