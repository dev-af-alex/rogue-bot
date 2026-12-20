import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from run_analytics import distribution, summarize


class AnalyticsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root / "night"
        folder.mkdir()
        self.db = sqlite3.connect(folder / "run.db", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE settings(mode,level);
            INSERT INTO settings VALUES ('adventure',82);
            CREATE TABLE log(ts,frame,view,action);
            CREATE TABLE timing(frame,attempt,phase,capture,local,codex,verify,total);
            CREATE TABLE calls(frame,started,duration,screen);
        """)

    def event(self, ts, action, number=1, phase="playing", **view):
        self.db.execute(
            "INSERT INTO log VALUES (?,?,?,?)", (ts, str(ts), json.dumps(view), action)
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

    def test_missing_start_bad_journal_and_duplicate(self):
        self.event(10, "victory")
        extra = self.root / "other"
        for name in ("broken", "night"):
            folder = extra / name
            folder.mkdir(parents=True)
            (folder / "run.db").write_bytes(b"broken")
        a = summarize(self.root, extra=extra)
        self.assertEqual(a["skipped"], 1)
        self.assertEqual(a["attempts"], [])
        self.assertIsNone(a["duration"])
        self.assertEqual(summarize(self.root, "../other")["attempts"], [])

    def test_percentiles(self):
        self.assertEqual(
            distribution(range(1, 21)),
            {"count": 20, "median": 10.5, "p95": 19, "total": 210},
        )
