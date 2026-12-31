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

    def test_fishing_casts_and_bait_survive_incremental_reads(self):
        from rogue_bot.application.analytics import AnalyticsCache

        self.db.execute("UPDATE settings SET mode='fishing'")
        self.event(1, "open_lake", phase="initial", bait=2)
        self.event(2, "aim", phase="initial", bait=2, cost=1)
        self.event(3, "cast", phase="aiming")
        self.event(4, None, grade="Good")
        self.event(5, None, grade="Good")
        self.event(6, None, rarity="Rare", reason="release_rare")
        self.event(7, None, rarity="Rare", reason="release_rare")
        cache = AnalyticsCache()
        before = cache.summarize(self.root)
        self.assertEqual(before["fishing"]["released"], 0)
        self.event(8, "escaped")
        self.event(9, "cast", 2, "aiming")
        self.event(10, None, 2, grade="Perfect")
        self.event(11, "reel", 2, rarity="Epic")
        self.event(12, "caught", 2, fish="Pike", weight="4kg")
        self.event(13, "exchange_max", 2, "returning", quantity=2)
        self.assertEqual(cache.summarize(self.root)["fishing"]["exchanged"], 0)
        self.event(14, "claim_bait", 2, "returning", quantity=2)
        self.event(15, "done", 2, "returning", bait=5)
        reports = cache.reports(self.root)
        for key in ("", "night", "chapter:Fishing Journey"):
            self.assertEqual(reports[key], summarize(self.root, key))
        report = reports["night"]
        fish = report["fishing"]
        self.assertEqual((fish["caught"], fish["released"], fish["lost"]), (1, 1, 0))
        self.assertEqual((fish["perfect"], fish["good"], fish["kg"]), (1, 1, 4))
        self.assertEqual((fish["start"], fish["end"], fish["exchanged"]), (2, 5, 2))
        self.assertEqual(fish["rewards"], 3)
        last, first = report["attempts"]
        self.assertEqual(last["fishing"]["fish"], "Pike")
        self.assertEqual(last["fishing"]["rarity"], "Epic")
        self.assertTrue(first["fishing"]["released"])
        self.assertFalse(before["attempts"][0]["fishing"]["released"])

    def test_fishing_unknown_grades_weights_and_unplanned_escapes(self):
        self.db.execute("UPDATE settings SET mode='fishing'")
        self.event(1, "cast", phase="aiming")
        self.event(2, None, reason="release", rarity="Rare")
        self.event(3, "escaped")
        self.event(4, "cast", 2, "aiming")
        self.event(5, "caught", 2, fish="Bluegill", weight="?")
        self.event(6, "cast", 3, "aiming")
        report = summarize(self.root)
        fish = report["fishing"]
        self.assertEqual((fish["caught"], fish["released"], fish["lost"]), (1, 0, 1))
        self.assertEqual((fish["perfect"], fish["good"], fish["weighed"]), (0, 0, 0))
        self.assertIsNone(fish["rewards"])
        self.assertIsNone(report["attempts"][0]["result"])

    def test_final_bait_claim_refreshes_panel_after_last_catch(self):
        from rogue_bot.adapters.storage.history import analytics_revision

        self.db.execute("UPDATE settings SET mode='fishing'")
        self.event(1, "aim", phase="initial", bait=1)
        self.event(2, "cast", phase="aiming")
        self.event(3, "caught")
        folder = self.root / "night"
        playing = analytics_revision(folder, "running")
        self.event(4, "claim_bait", phase="returning", quantity=1)
        self.event(5, "done", phase="returning", bait=1)
        self.assertNotEqual(playing, analytics_revision(folder, "done"))
        fish = summarize(self.root)["fishing"]
        self.assertEqual((fish["end"], fish["exchanged"], fish["rewards"]), (1, 1, 0))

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

    def test_return_menu_call_is_not_attributed_to_finished_attempt(self):
        self.event(1, "home", phase="initial")
        self.event(2, "victory")
        self.event(3, None, phase="returning")
        self.db.execute("INSERT INTO calls VALUES ('3',2.5,0.2,'popup')")
        self.assertEqual(summarize(self.root)["attempts"][0]["calls"], 0)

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

    def test_clock_rollback_keeps_restored_replayed_and_benchmarked_skills_in_sync(self):
        from rogue_bot.application.context import GameContext
        from rogue_bot.application.replay import replay
        from rogue_bot.application.session_journal import SessionJournal
        from rogue_bot.domain.series import CampaignActivity, create_activity
        from rogue_bot.interfaces.benchmark import samples

        folder = self.root / "night"
        self.db.execute("INSERT INTO launches VALUES (0,1,1)")
        self.db.execute("INSERT INTO log VALUES (10,NULL,'{}','join',0)")
        self.logged_offer(11, "first.png", ["Corrosion", "Cleave", "Fire Weapon"], "Corrosion")
        restored = GameContext(activity=create_activity(1))
        SessionJournal(self.db).restore(restored)
        if not isinstance(restored.activity, CampaignActivity):
            self.fail("Expected a restored campaign")
        self.assertEqual(restored.activity.owned_skills, {"Corrosion"})

        # Without Corrosion the second offer would select Critical Throw.
        self.logged_offer(
            9, "later.png", ["Critical Throw", "Poison Strike", "Cleave"], "Poison Strike"
        )
        self.assertEqual(replay(folder)["matched"], 2)
        (case,) = samples(folder, {3})
        self.assertEqual(case[4], restored.activity.owned_skills)
        self.assertEqual(case[5].phase, restored.activity.phase)

    def logged_offer(self, ts, frame, skills, action):
        view = json.dumps({"screen": "skills", "skills": skills})
        self.db.execute("INSERT INTO log VALUES (?,?,?,?,1)", (ts, frame, view, action))
        self.db.execute("INSERT INTO calls VALUES (?,?,1,'skills')", (frame, ts))
        self.db.execute("INSERT INTO timing VALUES (?,1,'playing',1,0,0,1,2)", (frame,))

    def test_benchmark_reports_missing_damaged_and_mixed_samples_without_uploads(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        import cv2
        import numpy as np

        from rogue_bot.interfaces.benchmark import benchmark

        folder = self.root / "night"
        self.db.execute("INSERT INTO launches VALUES (0,1,1)")
        self.db.execute("INSERT INTO log VALUES (0,NULL,'{}','join',0)")
        skills = ["Corrosion", "Cleave", "Fire Weapon"]
        for ts, filename in enumerate(("missing.png", "damaged.png", "good.png"), 1):
            self.logged_offer(ts, filename, skills, "Corrosion")
        (folder / "damaged.png").write_bytes(b"damaged")
        cv2.imwrite(str(folder / "good.png"), np.zeros((8, 8, 3), np.uint8))
        with patch(
            "rogue_bot.interfaces.benchmark.local",
            return_value={"screen": "skills", "skills": skills},
        ):
            for selection in ({2}, {3}, {2, 3}):
                with self.subTest(selection=selection), redirect_stdout(io.StringIO()) as out:
                    benchmark(folder, selection, [], 1)
                    self.assertIn("median no measurements", out.getvalue())
                    self.assertIn(
                        f"selected {len(selection)} processed 0 skipped {len(selection)}",
                        out.getvalue(),
                    )
            with redirect_stdout(io.StringIO()) as out:
                benchmark(folder, set(), [], 1)
            self.assertIn("matched 1 / 1", out.getvalue())
            self.assertIn("selected 3 processed 1 skipped 2", out.getvalue())

    def test_opencv_errors_do_not_prevent_comparing_later_frames(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        import cv2
        import numpy as np

        from rogue_bot.application.replay import replay
        from rogue_bot.interfaces.benchmark import benchmark

        folder = self.root / "night"
        self.db.execute("INSERT INTO launches VALUES (0,1,1)")
        self.db.execute("INSERT INTO log VALUES (0,NULL,'{}','join',0)")
        skills = ["Corrosion", "Cleave", "Fire Weapon"]
        image = np.zeros((8, 8, 3), np.uint8)
        for ts, filename in enumerate(("damaged.png", "good.png"), 1):
            self.logged_offer(ts, filename, skills, "Corrosion")
            cv2.imwrite(str(folder / filename), image)
        view = {"screen": "skills", "skills": skills}
        for operation in ("imread", "resize"):
            with (
                self.subTest(operation=operation, tool="replay"),
                patch.object(cv2, operation, side_effect=[cv2.error("bad PNG"), image]),
                patch("rogue_bot.application.replay.recognize_frame", return_value=view),
            ):
                counts = replay(folder, check_ocr=True)
                self.assertEqual(counts["damaged"], 1)
                self.assertEqual(counts["ocr_matched"], 1)
                self.assertEqual(counts["matched"], 2)
            with (
                self.subTest(operation=operation, tool="benchmark"),
                patch.object(cv2, operation, side_effect=[cv2.error("bad PNG"), image]),
                patch("rogue_bot.interfaces.benchmark.local", return_value=view),
                redirect_stdout(io.StringIO()) as out,
            ):
                benchmark(folder, set(), [], 1)
                self.assertIn("selected 2 processed 1 skipped 1 matched 1 / 1", out.getvalue())

    def test_benchmark_uses_raw_model_screen_but_only_locally_verified_targets(self):
        from unittest.mock import patch

        from rogue_bot.adapters.codex import Settings
        from rogue_bot.domain.series import create_activity
        from rogue_bot.interfaces.benchmark import Sample, recognize

        series = create_activity(1, phase="playing")
        sample = Sample(1, self.root / "test.png", "miner", "dig", set(), series)
        frame = object()
        board = {"screen": "miner", "cell": [1, 2], "picks": 1}
        with (
            patch("rogue_bot.interfaces.benchmark.inspect_game") as model,
            patch(
                "rogue_bot.application.recognition.treasure_miner", return_value=board
            ) as scan,
        ):
            model.return_value = {"screen": "minigame", "x": 180, "y": 350}
            with self.subTest(screen="minigame"):
                self.assertEqual(recognize(sample, frame, Settings(), {}), ("minigame", None))
            model.return_value = {"screen": "event", "side": "right"}
            with self.subTest(screen="event"):
                self.assertEqual(recognize(sample, frame, Settings(), {}), ("event", None))
            model.return_value = {"screen": "miner"}
            with self.subTest(screen="miner"):
                self.assertEqual(recognize(sample, frame, Settings(), {}), ("miner", "dig"))
                scan.assert_called_once_with(frame)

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

    def test_clock_rollback_keeps_result_and_linked_calls_but_omits_uncertain_duration(self):
        import io
        from contextlib import redirect_stdout

        from rogue_bot.application.analytics import AnalyticsCache
        from rogue_bot.interfaces.report import report

        cache = AnalyticsCache()
        self.event(10, "home", phase="initial")
        self.event(11, "Corrosion")
        cache.summarize(self.root)
        self.event(9, "victory")
        self.db.execute("INSERT INTO calls VALUES ('9',8.5,0.25,'victory')")
        first = cache.summarize(self.root)
        self.assertEqual(first, summarize(self.root))
        self.assertEqual((first["wins"], first["finished"]), (1, 1))
        self.assertIsNone(first["duration"])
        self.assertEqual(first["model"]["victory"]["count"], 1)
        self.event(12, "home", 2, "returning")
        self.event(13, "defeat", 2)
        both = cache.summarize(self.root)
        self.assertEqual(both, summarize(self.root))
        self.assertEqual(both["duration"]["count"], 1)
        self.assertEqual(both["duration"]["median"], 1)
        self.assertEqual(both["finished"], 2)
        with redirect_stdout(io.StringIO()) as out:
            report(self.db)
        self.assertIn("Run 1 · victory · —", out.getvalue())

    def test_cache_forgets_replaced_journal_with_reused_row_numbers_and_timestamps(self):
        from contextlib import closing

        from rogue_bot.adapters.storage import journal
        from rogue_bot.application.analytics import AnalyticsCache

        cache = AnalyticsCache()
        self.event(1, "home", phase="initial")
        self.event(2, "victory")
        self.assertEqual(cache.summarize(self.root)["wins"], 1)
        self.db.close()
        replacement = self.root / "replacement.db"
        with closing(journal.open_journal(replacement)) as db:
            db.executescript("""
                INSERT INTO settings VALUES (1,'adventure',82);
                INSERT INTO log VALUES (1,'1','{}','home',0),(2,'2','{}','defeat',0);
                INSERT INTO timing VALUES ('1',1,'initial',1,0,0,1,2),('2',1,'playing',1,0,0,1,2);
            """)
        replacement.replace(self.root / "night" / "run.db")
        updated = cache.summarize(self.root)
        self.assertEqual(updated, summarize(self.root))
        self.assertEqual((updated["wins"], updated["finished"]), (0, 1))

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
