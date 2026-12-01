"""Causal checks for the isolated quality research feature extension."""

import unittest

import numpy as np

from scripts.phase4.lab_quality_features import FEATURE_NAMES, feature_rows


class LabQualityFeatureTests(unittest.TestCase):
    def test_current_attempt_and_later_events_do_not_enter_recipient_history(self):
        events = [
            {"event_id": "a", "source_account_id": "s1", "target_account_id": "t", "occurred_at": "2026-01-01T00:00:00Z"},
            {"event_id": "b", "source_account_id": "s2", "target_account_id": "t", "occurred_at": "2026-01-01T00:00:00Z"},
            {"event_id": "c", "source_account_id": "s1", "target_account_id": "t", "occurred_at": "2026-01-01T01:00:00Z"},
        ]
        rows = feature_rows(events, [], [])
        i = FEATURE_NAMES.index
        self.assertEqual(rows[0][i("recipient_incoming_7d")], 0)
        self.assertEqual(rows[1][i("recipient_incoming_7d")], 0)
        self.assertEqual(rows[2][i("recipient_incoming_7d")], 2)
        self.assertEqual(rows[2][i("recipient_distinct_senders_7d")], 2)
        self.assertEqual(rows[2][i("recipient_sender_repeat_7d")], 1)
        self.assertEqual(rows[2][i("recipient_observed_age_seconds")], 3600)

    def test_session_fraction_requires_causal_matching_link_and_log(self):
        events = [{"event_id": "a", "source_account_id": "s", "target_account_id": "t", "occurred_at": "2026-01-01T01:00:00Z"}]
        logs = [
            {"kind": "session_created", "source_account_id": "s", "session_id": "x", "device_id": "d", "occurred_at": "2026-01-01T00:00:00Z", "recorded_at": "2026-01-01T00:00:00Z", "session_expires_at": "2026-01-01T02:00:00Z"},
        ]
        links = [{"event_id": "a", "source_account_id": "s", "session_id": "x", "device_id": "d", "authenticated_at": "2026-01-01T00:00:00Z"}]
        rows = feature_rows(events, logs, links)
        i = FEATURE_NAMES.index
        self.assertEqual(rows[0][i("auth_session_age_fraction")], 0.5)
        self.assertEqual(rows[0][i("auth_session_remaining_seconds")], 3600)
        logs[0]["recorded_at"] = "2026-01-01T01:00:00Z"
        self.assertTrue(np.isnan(feature_rows(events, logs, links)[0][i("auth_session_age_fraction")]))


if __name__ == "__main__":
    unittest.main()
