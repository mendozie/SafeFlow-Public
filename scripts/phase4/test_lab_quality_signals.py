"""Known causal boundaries for hypothetical public prepayment signals."""

import unittest

import numpy as np

from scripts.phase4.lab_quality_signals import SIGNAL_NAMES, signal_rows


class NewSignalTests(unittest.TestCase):
    def test_report_is_unavailable_to_own_case_and_visible_only_after_delay(self):
        events = [
            {"event_id": "a", "target_account_id": "t", "occurred_at": "2026-01-01T00:00:00Z"},
            {"event_id": "b", "target_account_id": "t", "occurred_at": "2026-01-01T00:05:00Z"},
            {"event_id": "c", "target_account_id": "t", "occurred_at": "2026-01-01T12:00:00Z"},
            {"event_id": "d", "target_account_id": "t", "occurred_at": "2026-01-03T00:06:00Z"},
        ]
        truth = [
            {"event_id": "a", "episode_id": "fraud", "is_fraud": True},
            {"event_id": "b", "episode_id": "fraud", "is_fraud": True},
            {"event_id": "c", "episode_id": None, "is_fraud": False},
            {"event_id": "d", "episode_id": None, "is_fraud": False},
        ]
        traces = [
            {"case_id": "fraud", "event_ids": ["a", "b"], "analogous_kind": "attacker"},
            {"case_id": "lawful1", "event_ids": ["c"], "analogous_kind": "merchant"},
            {"case_id": "lawful2", "event_ids": ["d"], "analogous_kind": "merchant"},
        ]
        rows, audit = signal_rows(events, truth, traces, seed=7, report_coverage=1.0,
                                  fraud_report_probability=1.0, lawful_report_probability=0.0,
                                  minimum_report_delay_hours=24, maximum_report_delay_hours=24,
                                  cop_coverage=1.0)
        i = SIGNAL_NAMES.index("recipient_prior_reports")
        self.assertEqual(rows[:3, i].tolist(), [0.0, 0.0, 0.0])
        self.assertEqual(rows[3, i], 1.0)
        self.assertEqual(len(audit["reports"]), 1)
        self.assertEqual(audit["reports"][0]["source_case_id"], "fraud")

    def test_missing_coverage_is_unknown_not_clean(self):
        events = [{"event_id": "a", "target_account_id": "t", "occurred_at": "2026-01-01T00:00:00Z"}]
        truth = [{"event_id": "a", "episode_id": None, "is_fraud": False}]
        traces = [{"case_id": "lawful", "event_ids": ["a"], "analogous_kind": "peer"}]
        rows, _ = signal_rows(events, truth, traces, seed=1, report_coverage=0.0,
                              cop_coverage=0.0)
        self.assertTrue(np.isnan(rows[0, SIGNAL_NAMES.index("recipient_prior_reports")]))
        self.assertEqual(rows[0, SIGNAL_NAMES.index("recipient_reports_unknown")], 1.0)
        self.assertEqual(rows[0, SIGNAL_NAMES.index("cop_unavailable")], 1.0)

    def test_current_and_future_truth_changes_cannot_change_earlier_features(self):
        events = [
            {"event_id": "a", "target_account_id": "t", "occurred_at": "2026-01-01T00:00:00Z"},
            {"event_id": "b", "target_account_id": "t", "occurred_at": "2026-01-04T00:00:00Z"},
        ]
        traces = [
            {"case_id": "first", "event_ids": ["a"], "analogous_kind": "attacker"},
            {"case_id": "second", "event_ids": ["b"], "analogous_kind": "attacker"},
        ]
        truth = [
            {"event_id": "a", "is_fraud": False},
            {"event_id": "b", "is_fraud": False},
        ]
        kwargs = dict(seed=5, cop_coverage=1, report_coverage=1,
                      fraud_report_probability=1, lawful_report_probability=0,
                      minimum_report_delay_hours=24, maximum_report_delay_hours=24)
        baseline, _ = signal_rows(events, truth, traces, **kwargs)
        changed_future, _ = signal_rows(events, [truth[0], {**truth[1], "is_fraud": True}], traces, **kwargs)
        changed_current, _ = signal_rows(events, [{**truth[0], "is_fraud": True}, truth[1]], traces, **kwargs)
        np.testing.assert_array_equal(baseline[0], changed_future[0])
        np.testing.assert_array_equal(baseline[0], changed_current[0])


if __name__ == "__main__":
    unittest.main()
