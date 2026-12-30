import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.catalog_wukong import attempt
from tools.split_wukong import PARTS, check_sources, scenario, split


class SplitTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = self.record(1)
        self.b = self.record(2)
        self.c = self.record(3, self.a)

    def record(self, number, previous=None):
        directory = self.root / f"attempt-{number}"
        directory.mkdir()
        rows = []
        if previous:
            rows.append(dict(event="continued", elapsed=0, previous=previous["id"]))
        rows.append(
            dict(
                event="flight",
                elapsed=number,
                capture=number,
                hero=[100, 500],
                shots=[[i, 1, 2, 0, 0, 0] for i in range(number)],
                enemies=[],
                boss="owl",
                sent=False,
            )
        )
        (directory / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return attempt(directory)

    def test_siblings_chain_and_refit(self):
        records = [self.a, self.b, self.c, self.record(4, self.a), self.record(5, self.c)]
        report = split(self.root, records, [self.record(6)])
        self.assertEqual(report["boss_runs"], {"owl": 2})
        first, second = report["folds"]
        self.assertEqual(first["train"], ["attempt-2"])
        self.assertEqual(first["validation"], second["train"])
        self.assertEqual(first["final"], ["attempt-6"])
        self.assertEqual(first["profile"]["groups"]["owl"]["shots_per_frame"]["p50"], 2)
        self.assertEqual(second["profile"]["groups"]["owl"]["frames"], 4)
        check_sources(first, validation=["attempt-3"] * 2)
        with self.assertRaises(ValueError):
            check_sources(first, train=["attempt-3"], validation=["attempt-1"])
        with self.assertRaises(ValueError):
            check_sources(first, train=["unknown"])

    def test_refuse_bad_lineage_or_duplicates(self):
        for records, final in [
            ([self.a, self.b], [self.c]),
            ([self.b, self.c], []),
            ([self.a, self.b, self.a], []),
            ([self.a, self.b, dict(self.c, previous=self.c["id"])], []),
        ]:
            with self.assertRaises(ValueError):
                split(self.root, records, final)
        directory = self.root / self.b["id"]
        samples = directory / "samples.jsonl"
        samples.write_bytes(
            samples.read_bytes() + (self.root / self.a["id"] / "samples.jsonl").read_bytes()
        )
        with self.assertRaisesRegex(ValueError, "Copied flight"):
            split(self.root, [self.a, attempt(directory)], [])

    def test_synthetic_partitions(self):
        seeds, triples, families = set(), set(), set()
        for part in PARTS:
            scenes = [scenario(part, i) for i in range(100)]
            self.assertEqual(scenes[0], scenario(part, 0))
            combos = {(s.delay, s.density, s.composition) for s in scenes}
            attacks = {s.family for s in scenes}
            self.assertEqual(len(combos), 9)
            self.assertTrue(triples.isdisjoint(combos))
            self.assertTrue(families.isdisjoint(attacks))
            triples.update(combos)
            families.update(attacks)
            for s in scenes:
                seeds.update((s.world, s.perception, s.upgrades, s.actions))
        self.assertEqual(len(seeds), 1200)
