"""Public payee-name assessment and prepayment projection contracts."""

import unittest

import numpy as np

from scripts.phase4.lab_quality_payee_check import (
    PAYEE_CHECK_FEATURE_NAMES,
    assess_payee_name,
    project_payee_checks,
)


def payment(event_id, at, source="payer", target="payee", **private):
    return {
        "event_id": event_id,
        "occurred_at": at,
        "source_account_id": source,
        "target_account_id": target,
        **private,
    }


def check(check_id, checked_at, available_at, status, *, edited=False, source="payer", target="payee"):
    return {
        "check_id": check_id,
        "source_account_id": source,
        "target_account_id": target,
        "checked_at": checked_at,
        "available_at": available_at,
        "status": status,
        "name_edited_since_previous": edited,
    }


class PayeeNameAssessmentTest(unittest.TestCase):
    def test_name_check_uses_only_names_and_service_state(self):
        self.assertEqual(assess_payee_name("  Alice   Smith ", "alice smith"), "match")
        self.assertEqual(assess_payee_name("Smith Alice", "Alice Smith"), "close")
        self.assertEqual(assess_payee_name("Alice Smiht", "Alice Smith"), "close")
        self.assertEqual(assess_payee_name("Alice Smith", "Bob Jones"), "no_match")
        self.assertEqual(assess_payee_name("Alice Smith", "Alice Smith", False), "unavailable")


class PayeeProjectionTest(unittest.TestCase):
    def test_cutoff_latest_status_count_revision_and_label_independence(self):
        events = [
            payment("before", "2026-01-02T10:00:00Z", is_fraud=False),
            payment("between", "2026-01-02T10:30:00Z", is_fraud=True),
            payment("after", "2026-01-02T12:00:00Z", is_fraud=True),
        ]
        checks = [
            check("first", "2026-01-02T09:59:00Z", "2026-01-02T10:00:00Z", "no_match"),
            check("second", "2026-01-02T10:59:00Z", "2026-01-02T11:00:00Z", "match", edited=True),
            check("future", "2026-01-02T11:59:00Z", "2026-01-02T12:00:00Z", "close"),
        ]
        rows = project_payee_checks(events, checks)
        self.assertEqual(rows.shape, (3, len(PAYEE_CHECK_FEATURE_NAMES)))
        self.assertEqual(rows.dtype, np.float64)
        np.testing.assert_array_equal(rows[0], [0, 0, 0, 0, 1, 0, 0, 0])
        np.testing.assert_array_equal(rows[1], [0, 0, 1, 0, 0, 1, 0, 1860])
        np.testing.assert_array_equal(rows[2], [1, 0, 0, 0, 0, 2, 1, 3660])
        flipped = [dict(event, is_fraud=not event["is_fraud"]) for event in events]
        np.testing.assert_array_equal(rows, project_payee_checks(flipped, checks))

    def test_window_boundary_unavailable_and_independent_pairs(self):
        events = [
            payment("one", "2026-01-03T12:00:00Z"),
            payment("other", "2026-01-03T12:00:00Z", source="another"),
        ]
        checks = [
            check("old", "2026-01-02T11:58:00Z", "2026-01-02T11:59:00Z", "match"),
            check("edge", "2026-01-02T11:59:00Z", "2026-01-02T12:00:00Z", "close"),
            check("outage", "2026-01-03T10:59:00Z", "2026-01-03T11:00:00Z", "unavailable"),
        ]
        rows = project_payee_checks(events, checks)
        np.testing.assert_array_equal(rows[0], [0, 0, 0, 1, 0, 1, 0, 3660])
        np.testing.assert_array_equal(rows[1], [0, 0, 0, 0, 1, 0, 0, 0])
        self.assertTrue(np.isfinite(rows).all())

    def test_rejects_duplicates_out_of_order_events_and_invalid_check_times(self):
        first = payment("one", "2026-01-03T12:00:00Z")
        earlier = payment("two", "2026-01-03T11:00:00Z")
        valid = check("a", "2026-01-03T10:00:00Z", "2026-01-03T10:01:00Z", "match")
        with self.assertRaisesRegex(ValueError, "chronological"):
            project_payee_checks([first, earlier], [])
        with self.assertRaisesRegex(ValueError, "payment event identity"):
            project_payee_checks([first, dict(first)], [])
        with self.assertRaisesRegex(ValueError, "payee check identity"):
            project_payee_checks([first], [valid, dict(valid, status="no_match")])
        with self.assertRaisesRegex(ValueError, "before it occurred"):
            project_payee_checks([first], [dict(valid, available_at="2026-01-03T09:59:00Z")])
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            project_payee_checks([first], [dict(valid, checked_at="2026-01-03T10:00:00")])
        with self.assertRaisesRegex(ValueError, "unknown payee check status"):
            project_payee_checks([first], [dict(valid, status="fraud")])

    def test_delayed_no_match_cannot_cause_prior_name_revision(self):
        event = payment("one", "2026-01-03T12:00:00Z")
        checks = [
            check("old", "2026-01-03T09:00:00Z", "2026-01-03T11:00:00Z", "no_match"),
            check("edit", "2026-01-03T10:00:00Z", "2026-01-03T10:01:00Z", "match", edited=True),
        ]
        row = project_payee_checks([event], checks)[0]
        self.assertEqual(row[6], 0)
        self.assertEqual(row[2], 0)
        self.assertEqual(row[0], 1)

    def test_name_check_rejects_missing_names_and_nonboolean_service_state(self):
        with self.assertRaisesRegex(ValueError, "nonempty names"):
            assess_payee_name(" ", "Alice Smith")
        with self.assertRaisesRegex(ValueError, "availability must be boolean"):
            assess_payee_name("Alice Smith", "Alice Smith", service_available=1)
