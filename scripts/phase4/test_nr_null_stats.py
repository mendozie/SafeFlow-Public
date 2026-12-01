import unittest

import numpy as np

from scripts.phase4.nr_null_stats import PreparedStatistic, run_control


class StatisticTests(unittest.TestCase):
    def test_ks_ties_and_tv_agree_with_hand_calculation(self):
        # Positive values 1,1; negative values 1,2: both distances are 1/2.
        for kind in ("numeric", "categorical"):
            value, issue = PreparedStatistic(np.array([1, 1, 1, 2]), kind).evaluate(np.array([0, 1]))
            self.assertEqual(value, 0.5)
            self.assertIsNone(issue)

    def test_registered_position_leakage_fixture_is_rejected(self):
        n = 800
        public = dict(
            X=np.zeros((n, 27)),
            sequence=np.zeros((n, 32, 4)),
            position=np.tile(np.arange(20), 40),
            time_days=np.tile(np.arange(20), 40),
            funding=np.zeros(n),
            account=np.zeros(n),
            eligible=np.ones(n),
            response=np.zeros(n),
            delay=np.ones(n),
        )
        labels = np.zeros((40, 20), bool)
        labels[:, 10:13] = True
        result = run_control({1: public}, {(1, 0.15): labels}, draws=199, randomization_seed=121001)
        self.assertEqual(result["status"], "invalid")
        self.assertLessEqual(result["p_value"], 0.01)
        self.assertEqual(result["p_value"], 0.005)
        self.assertEqual(result["exceedances"], 0)

    def test_nonfinite_and_non_owner_major_values_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "public_shape_contract_mismatch"):
            run_control(
                {1: {"X": np.zeros((20, 26)), "sequence": np.zeros((20, 32, 4))}},
                {(1, 0.15): np.array([[True] * 3 + [False] * 17])},
                draws=99,
            )

    def test_nonconstant_metric_without_a_class_is_inconclusive_input(self):
        value, issue = PreparedStatistic(np.array([np.nan, np.nan, 0, 1]), "numeric").evaluate(np.array([0, 1]))
        self.assertEqual(value, 0)
        self.assertEqual(issue, "missing_class_in_nonconstant_metric")

    def test_sparse_positive_ks_matches_full_cdf_oracle(self):
        from itertools import combinations

        for values in (np.array([0, 0, 1, 3, 3, 8]), np.array([np.nan, 0, 1, 1, 3, 8])):
            for pair in combinations(range(6), 2):
                labels = np.zeros(6, bool)
                labels[list(pair)] = True
                finite = np.isfinite(values)
                yes, no = values[finite & labels], values[finite & ~labels]
                thresholds = np.unique(values[finite])
                expected = max(abs((yes <= threshold).mean() - (no <= threshold).mean()) for threshold in thresholds)
                expected *= np.sqrt(len(yes) * len(no) / (len(yes) + len(no)))
                actual, issue = PreparedStatistic(values, "numeric").evaluate(np.array(pair))
                self.assertIsNone(issue)
                self.assertAlmostEqual(actual, expected)
