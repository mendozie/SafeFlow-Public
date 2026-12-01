import unittest

import numpy as np

from scripts.phase4.event_policy_metrics import cluster_intervals, metrics


class MetricTests(unittest.TestCase):
    def test_owner_denom_fixed_timeout_hard_and_invalid_lawful_excluded(self):
        d = dict(
            y=np.array([0, 0, 0, 1, 1]),
            eligible=np.array([1, 1, 0, 1, 1], bool),
            owner=np.array([7, 7, 8, 9, 9]),
            case=np.array([-1, -1, -1, 9, 9]),
            scenario=np.array([0, 0, 0, 1, 2]),
            response=np.array([2, 0, 0, 0, 0]),
            delay=np.array([60] * 5),
        )
        a = np.array([1, 0, 2, 0, 1])
        r = metrics(d, a)
        self.assertEqual((r["tp"], r["fp"], r["fn"], r["tn"]), (1, 1, 1, 1))
        self.assertEqual(r["hard_per1000"], 500)
        self.assertEqual(r["active_lawful_owners"], 1)
        self.assertEqual(r["affected_owners_per1000"], 1000)
        self.assertEqual(r["early_case_recall"], 0)
        self.assertFalse(r["passed"])
        self.assertEqual(cluster_intervals(d, a), cluster_intervals(d, a))


class EligibilityTests(unittest.TestCase):
    def test_unfunded_fraud_cannot_receive_antifraud_true_positive(self):
        from scripts.phase4.event_policy_metrics import actions

        d = {"X": np.zeros((1, 27)), "y": np.array([1]), "eligible": np.array([False])}
        action = actions(d, dict(mode="ml", reaction="hold", threshold=0.5), np.array([0.99]))
        self.assertEqual(action.tolist(), [0])


class IntervalCoverageTests(unittest.TestCase):
    def test_case_and_subtype_intervals_and_early_hold_cancel(self):
        d = dict(
            y=np.array([0, 1, 1]),
            eligible=np.ones(3, bool),
            owner=np.array([0, 1, 1]),
            case=np.array([-1, 1, 1]),
            scenario=np.array([0, 1, 2]),
            response=np.array([1, 0, 0]),
            delay=np.array([60, 100, 100]),
        )
        a = np.array([2, 0, 1])
        self.assertAlmostEqual(metrics(d, a)["mean_added_wait_seconds"], 160 / 3)
        intervals = cluster_intervals(d, a)
        self.assertTrue({"app_recall", "ato_recall", "case_recall", "early_case_recall"} <= intervals.keys())


class CompactStorageTests(unittest.TestCase):
    def test_int16_response_delay_supports_24h_hold_without_overflow(self):
        d = dict(
            y=np.array([0, 1, 1]),
            eligible=np.ones(3, bool),
            owner=np.array([0, 1, 1]),
            case=np.array([-1, 1, 1]),
            scenario=np.array([0, 1, 2]),
            response=np.array([0, 0, 0], dtype=np.int8),
            delay=np.array([60, 100, 100], dtype=np.int16),
        )
        result = metrics(d, np.array([2, 0, 1], dtype=np.int8))
        self.assertAlmostEqual(result["mean_added_wait_seconds"], 86500 / 3)
