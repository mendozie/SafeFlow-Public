"""Regression checks for bounded cycle-8 model selection and construction."""

import unittest

from scripts.phase4.lab_quality_confirmation_heads import ConfirmationHeadsClassifier
from scripts.phase4.lab_quality_cycle8_fit import build_model, choose_candidate


class Cycle8SelectionTest(unittest.TestCase):
    def test_operationally_incomplete_candidate_cannot_win(self):
        manifests = {
            "capacity_85_xgb": {"globally_eligible": True,
                                "selection": {"min_recall": 0.95, "max_fpr": 0.001}},
            "heads_85_xgb": {"globally_eligible": True,
                             "selection": {"min_recall": 0.68, "max_fpr": 0.002}},
        }
        resources = {"capacity_85_xgb": {"status": "incomplete"},
                     "heads_85_xgb": {"status": "succeeded"}}
        self.assertEqual(choose_candidate(manifests, resources,
                                          ("capacity_85_xgb", "heads_85_xgb")),
                         "heads_85_xgb")

    def test_schedule_breaks_tie_after_recall_and_false_positive_rate(self):
        manifests = {
            "a": {"globally_eligible": True,
                  "selection": {"min_recall": 0.6, "max_fpr": 0.002, "threshold": 0.9}},
            "b": {"globally_eligible": True,
                  "selection": {"min_recall": 0.6, "max_fpr": 0.001, "threshold": 0.1}},
            "c": {"globally_eligible": True,
                  "selection": {"min_recall": 0.6, "max_fpr": 0.001, "threshold": 0.8}},
        }
        resources = {name: {"status": "succeeded"} for name in manifests}
        self.assertEqual(choose_candidate(manifests, resources, ("a", "b", "c")), "b")
        self.assertIsNone(choose_candidate(
            {"a": {"globally_eligible": False,
                   "selection": {"min_recall": 0.9, "max_fpr": 0.0}}},
            {"a": {"status": "succeeded"}}, ("a",)))

    def test_heads_use_public_status_router_and_exact_frozen_parameters(self):
        head = build_model("heads_85_xgb")
        capacity = build_model("capacity_85_xgb")
        self.assertIsInstance(head, ConfirmationHeadsClassifier)
        self.assertEqual(head.base_estimator.get_params()["n_estimators"], 250)
        self.assertEqual(capacity.named_steps["classifier"].get_params()["n_estimators"], 600)
        self.assertEqual(capacity.named_steps["classifier"].get_params()["max_depth"], 6)


if __name__ == "__main__":
    unittest.main()
