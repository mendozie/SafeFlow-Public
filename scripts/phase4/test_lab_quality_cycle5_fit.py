"""Global candidate ranking obeys the registered development-only order."""

import unittest

from scripts.phase4.lab_quality_cycle5_fit import rank_eligible


class CandidateRankingTest(unittest.TestCase):
    def test_required_stress_eligibility_precedes_nominal_rank(self):
        cases = [
            {"candidate_id": "baseline_61_xgb", "globally_eligible": False,
             "selection": {"min_recall": 1.0, "max_fpr": 0.0, "threshold": 0.9}},
            {"candidate_id": "receiver_67_xgb", "globally_eligible": True,
             "selection": {"min_recall": 0.6, "max_fpr": 0.004, "threshold": 0.7}},
        ]
        self.assertEqual(rank_eligible(cases)["candidate_id"], "receiver_67_xgb")

    def test_registered_order_breaks_ties_across_model_families(self):
        cases = [
            {"candidate_id": "baseline_61_xgb", "globally_eligible": True,
             "selection": {"min_recall": 0.7, "max_fpr": 0.003, "threshold": 0.4}},
            {"candidate_id": "receiver_67_xgb", "globally_eligible": True,
             "selection": {"min_recall": 0.7, "max_fpr": 0.003, "threshold": 0.6}},
            {"candidate_id": "combined_71_xgb", "globally_eligible": True,
             "selection": {"min_recall": 0.7, "max_fpr": 0.003, "threshold": 0.6}},
        ]
        self.assertEqual(rank_eligible(cases)["candidate_id"], "baseline_61_xgb")


if __name__ == "__main__":
    unittest.main()
