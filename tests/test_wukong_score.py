import unittest

from tools.score_wukong import Outcome, summarize


class ScoreTest(unittest.TestCase):
    def test_exact_display_thresholds_and_capped_progress(self):
        results = ("6:06.1", "6:06.2", "7:59,9", "8:00.0", "9:10.0")
        scores = summarize(Outcome.game(t, started=True) for t in results)
        self.assertEqual(scores["observed_median"], 479.9)
        self.assertEqual(scores["observed_q1"], 366.2)
        self.assertEqual(scores["observed_max"], 550)
        self.assertEqual(scores["capped_mean"], 434.44)
        self.assertEqual(
            [m["reached"] for m in scores["milestones"].values()], [5, 5, 5, 4, 3, 2]
        )

    def test_loss_counts_as_failure_and_launch_error_does_not(self):
        scores = summarize(
            [
                Outcome.game(None, started=False),
                Outcome.game(None, started=True),
                Outcome.game("8:00.0", started=True),
            ]
        )
        self.assertEqual(scores["starts"], 2)
        self.assertEqual(scores["launch_errors"], 1)
        self.assertEqual(scores["missing"], 1)
        self.assertEqual(scores["milestones"]["480"]["rate"], 0.5)
        self.assertEqual(scores["observed_q1"], 480)
        self.assertEqual(scores["capped_count"], 1)
        self.assertEqual(scores["capped_mean"], 480)

    def test_cutoffs_are_only_evaluable_through_the_observed_horizon(self):
        scores = summarize(
            [
                Outcome(300, truncated=True),
                Outcome(479.95),
                Outcome(480, truncated=True),
                Outcome(600, truncated=True),
            ]
        )
        self.assertEqual(scores["cutoffs"], 3)
        self.assertEqual(scores["early_cutoffs"], 1)
        self.assertEqual(scores["milestones"]["300"]["rate"], 1)
        self.assertEqual(scores["milestones"]["480"], dict(reached=2, eligible=3, rate=2 / 3))
        self.assertEqual(scores["capped_count"], 3)
        self.assertAlmostEqual(scores["capped_mean"], (479.95 + 960) / 3)
        self.assertEqual(scores["observed_mean"], (300 + 479.95 + 480 + 600) / 4)

    def test_no_evidence_is_not_zero_survival_time(self):
        self.assertIsNone(summarize([])["observed_max"])
        self.assertIsNone(summarize([Outcome(None)])["capped_mean"])
        self.assertIsNone(summarize([Outcome(15, truncated=True)])["milestones"]["480"]["rate"])
        with self.assertRaises(ValueError):
            Outcome.game("7:60.0", started=True)
        with self.assertRaises(ValueError):
            Outcome(None, truncated=True)
