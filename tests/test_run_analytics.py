import json
import tempfile
import unittest
from pathlib import Path

from rogue_bot.application.analytics import distribution, summarize


class AnalyticsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root / "night"
        folder.mkdir()
        from rogue_bot.adapters.storage.journal import open_journal

        self.db = open_journal(folder / "run.db")
        self.addCleanup(self.db.close)
        self.db.isolation_level = None
        self.db.execute("INSERT INTO settings VALUES (1,'adventure',82)")

    def event(self, ts, action, number=1, phase="playing", **view):
        self.db.execute(
            "INSERT INTO log VALUES (?,?,?,?,0)", (ts, str(ts), json.dumps(view), action)
        )
        self.db.execute(
            "INSERT INTO timing VALUES (?,?,?,1,0.2,0,0,1.3)", (str(ts), number, phase)
        )

    def test_build_replay_and_denominators(self):
        self.event(1, "home", phase="initial", chapter="A")
        self.event(2, "Corrosion")
        self.event(3, "Corrosion")
        self.event(4, "dismiss", gained="Cleave")
        self.event(5, None, lost="Corrosion")
        self.event(6, "dismiss", lost="Cleave")
        self.event(7, "stat", stat="HP")
        self.event(11, "victory")
        self.event(12, "victory", phase="returning")
        self.event(13, "home", 2, "returning", chapter="B")
        self.event(14, "defeat", 2)
        self.event(15, "home", 3, "returning", chapter="B")
        self.event(16, "Cleave", 3)
        a = summarize(self.root)
        self.assertEqual((a["wins"], a["finished"]), (1, 2))
        self.assertEqual(a["skills"], [{"name": "Corrosion", "count": 1, "wins": 1}])
        latest, second, first = a["attempts"]
        self.assertEqual(first["stats"], {"HP": 1})
        self.assertEqual(first["seconds"], 10)
        self.assertEqual(second["skills"], [])
        self.assertEqual(latest["skills"], ["Cleave"])
        self.assertIsNone(latest["result"])
        self.assertEqual(summarize(self.root, "chapter:Adventure · B")["wins"], 0)
        self.assertEqual(summarize(self.root, "night")["finished"], 2)

    def test_views_match_separate_reports_with_one_journal_scan(self):
        from unittest.mock import patch

        from rogue_bot.application import analytics

        self.event(1, "home", phase="initial", chapter="A")
        self.event(2, "Corrosion")
        self.event(3, "victory")
        self.event(4, "home", 2, "returning", chapter="B")
        self.event(6, "defeat", 2)
        with patch.object(analytics, "read_attempts", wraps=analytics.read_attempts) as read:
            views = analytics.reports(self.root)
        read.assert_called_once()
        self.assertEqual(
            set(views), {"", "night", "chapter:Adventure · A", "chapter:Adventure · B"}
        )
        for key, result in views.items():
            self.assertEqual(result, summarize(self.root, key))

    def test_calls_and_live_snapshot(self):
        self.event(1, "home", phase="initial")
        self.event(2, None, stale={"screen": "skills"})
        self.db.executescript("""
            INSERT INTO calls VALUES ('x',1.1,0.7,'event'),('y',3,NULL,NULL);
            BEGIN;
        """)
        self.event(4, "defeat")
        a = summarize(self.root)
        self.assertEqual(a["finished"], 0)
        self.assertEqual(a["pending"], 1)
        self.assertEqual(a["model"]["event"]["total"], 0.7)
        self.assertEqual(a["screens"]["stale"]["count"], 1)
        self.assertEqual(a["stages"]["capture"]["total"], 2)
        self.assertNotIn("verify", a["stages"])
        self.db.commit()
        self.assertEqual(summarize(self.root)["finished"], 1)

    def test_missing_start_and_bad_journal(self):
        self.event(10, "victory")
        folder = self.root / "broken"
        folder.mkdir()
        (folder / "run.db").write_bytes(b"broken")
        a = summarize(self.root)
        self.assertEqual(a["skipped"], 1)
        self.assertEqual(a["attempts"], [])
        self.assertIsNone(a["duration"])
        self.assertEqual(summarize(self.root, "../other")["attempts"], [])

    def test_percentiles(self):
        self.assertEqual(
            distribution(range(1, 21)),
            {"count": 20, "median": 10.5, "p95": 19, "total": 210},
        )

    def test_benchmark_skips_missing_frames_but_replays_prior_actions(self):
        from rogue_bot.interfaces.benchmark import samples

        self.db.execute("INSERT INTO launches VALUES (0,1,3)")
        self.db.execute("INSERT INTO log VALUES (1,NULL,'{}','join',0)")
        self.db.execute("""INSERT INTO log VALUES (2,'old.png','{}','Corrosion',1)""")
        self.db.execute("INSERT INTO log VALUES (3,NULL,'{}','interrupted',0)")
        self.event(4, "home", 2, "returning")
        self.db.execute("INSERT INTO log VALUES (4,'next.png','{}',NULL,1)")
        self.db.execute("INSERT INTO calls VALUES ('next.png',4,1,'event')")
        self.db.execute("INSERT INTO timing VALUES ('next.png',2,'playing',1,0,0,1,2)")
        (case,) = samples(self.root / "night", {5})
        self.assertEqual(case[1].name, "next.png")
        self.assertEqual(case[4], set())
        self.assertEqual(case[5].interrupted, 1)
        self.assertEqual(case[5].phase, "playing")

    def test_incremental_summary_matches_fresh_snapshot_after_every_change(self):
        from rogue_bot.application.analytics import AnalyticsCache

        cache = AnalyticsCache()

        def verify():
            a = cache.summarize(self.root)
            self.assertEqual(a, summarize(self.root))
            return a

        verify()
        self.event(1, "home", phase="initial", chapter="A")
        verify()
        self.event(2, "Corrosion")
        first = verify()
        self.db.execute("INSERT INTO calls VALUES ('x',2.1,NULL,NULL)")
        self.assertEqual(verify()["pending"], 1)
        self.db.execute("UPDATE calls SET screen='camp',duration=0.25")
        self.assertEqual(verify()["model"]["camp"]["total"], 0.25)
        self.event(3, "stat", stat="HP")
        verify()
        self.event(4, "victory")
        verify()
        self.event(6, "home", 2, "returning", chapter="B")
        verify()
        self.event(5, None, 1, screen="wait")
        verify()
        self.event(7, "defeat", 2)
        verify()
        self.assertEqual(first["attempts"][0]["stats"], {})
        self.assertEqual(first["attempts"][0]["frames"], 2)
        self.assertEqual(
            cache.summarize(self.root, "chapter:Adventure · B"),
            summarize(self.root, "chapter:Adventure · B"),
        )

    def test_filter_reads_only_selected_attempts_and_keeps_other_chapters(self):
        from contextlib import closing
        from unittest.mock import patch

        from rogue_bot.adapters.storage import journal
        from rogue_bot.application import analytics

        self.event(1, "home", phase="initial", chapter="A")
        folder = self.root / "other"
        folder.mkdir()
        with closing(journal.open_journal(folder / "run.db")) as other:
            journal.bind_series(other, "elite", 91, 1)
            journal.launch(other, 1, True)
        with patch.object(analytics, "read_attempts", wraps=analytics.read_attempts) as read:
            result = summarize(self.root, "night")
        self.assertEqual(result["chapters"], ["Adventure · A", "Elite · 91"])
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[1], "night")

    def test_report_splits_calls_restarts_and_diagnostics_at_next_start(self):
        import io
        from contextlib import redirect_stdout

        from rogue_bot.interfaces.report import report

        self.event(1, "home", phase="initial")
        self.event(3, "home", 2, "initial")
        self.event(4, "victory", 2)
        self.db.executescript("""
            INSERT INTO calls VALUES ('a',2,NULL,NULL),('b',3,1,'event');
            INSERT INTO launches VALUES (2,1,2),(3,2,2);
            INSERT INTO ocr_timing VALUES ('1',1,0,0.5);
            INSERT INTO step_details VALUES ('1','{"shop_rejection":"button","capture":[{"transport":"grpc-mmap","focus":0.1,"frame_wait":0.001}],"recording":0.002}');
        """)
        for attempt in (None, 1, 2):
            with redirect_stdout(io.StringIO()) as out:
                report(self.db, attempt)
            text = out.getvalue()
            self.assertIn("local processing", text)
            self.assertIn("OCR (overlapping)", text)
            self.assertEqual("Shop rejection button · 1" in text, attempt != 2)
            self.assertEqual("Transport capture grpc-mmap" in text, attempt != 2)
            self.assertEqual("median 100.000 ms · p95 100.000 ms" in text, attempt != 2)
            self.assertEqual("capture.frame_wait · 1 calls · 0.001 s" in text, attempt != 2)
            self.assertEqual("recording · 1 calls · 0.002 s" in text, attempt != 2)
            self.assertEqual("Restarts 1 · Codex 1 (0.0 s)" in text, attempt != 2)
            self.assertEqual("Restarts 1 · Codex 1 (1.0 s)" in text, attempt != 1)
        self.db.execute("DROP TABLE step_details")
        with redirect_stdout(io.StringIO()):
            report(self.db)

    def test_replay_uses_sparse_rowids_and_a_fixed_upper_bound(self):
        from rogue_bot.application.replay import frame_path, journal_rows

        folder = (self.root / "night").resolve()
        self.db.executemany(
            "INSERT INTO log(rowid,ts,frame,view,image_required) VALUES (?,0,?,'{}',0)",
            ((i * 3, f"{i}.png") for i in range(1, 600)),
        )
        rows = journal_rows(folder, 599 * 3)
        self.assertEqual(next(rows)[0], "1.png")
        self.event(10, "home")
        self.assertEqual([r[0] for r in rows], [f"{i}.png" for i in range(2, 600)])
        for name in ("../bad.png", "bad.txt"):
            with self.assertRaises(ValueError):
                frame_path(folder, name)
        try:
            (folder / "link.png").symlink_to(self.root / "outside.png")
        except OSError:
            return
        with self.assertRaises(ValueError):
            frame_path(folder, "link.png")
