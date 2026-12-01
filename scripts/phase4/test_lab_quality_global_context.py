"""Global context uses public, lag-matched counts and existing local density."""

import math
import unittest

import numpy as np

from scripts.phase4.lab_quality_global_context import GLOBAL_CONTEXT_FEATURE_NAMES, project_global_report_context
from scripts.phase4.lab_quality_report_density import project_report_density


def payment(event_id, recipient, at, amount_minor="100000000"):
    return {
        "event_id": event_id,
        "target_account_id": recipient,
        "occurred_at": at,
        "money": {"amount_minor": amount_minor, "currency": "RUB"},
    }


def report(report_id, recipient, source_at, available_at):
    return {
        "report_id": report_id,
        "recipient": recipient,
        "source_case_last_at": source_at,
        "available_at": available_at,
    }


def login(account, device, at):
    return {"account_id": account, "device_id": device, "logged_at": at, "available_at": at, "success": True}


class GlobalContextTest(unittest.TestCase):
    def test_hand_calculated_global_and_local_context(self):
        events = [
            payment("a", "A", "2026-01-05T12:00:00Z", "100000000"),
            payment("b", "B", "2026-01-06T12:00:00Z", "200000000"),
            payment("c", "C", "2026-01-07T12:00:00Z", "300000000"),
            payment("d", "D", "2026-01-08T12:00:00Z", "400000000"),
            payment("decision", "A", "2026-01-10T12:00:00Z"),
        ]
        reports = [
            report("ra", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z"),
            report("rc", "C", "2026-01-07T12:00:00Z", "2026-01-09T12:00:00Z"),
        ]
        local = project_report_density(events, [], reports)
        rows = project_global_report_context(events, reports, local)
        observed = dict(zip(GLOBAL_CONTEXT_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(rows.shape, (5, 11))
        self.assertEqual(observed["global_report_count_30d_lag"], 2)
        self.assertEqual(observed["global_incoming_attempt_count_30d_lag"], 4)
        self.assertEqual(observed["global_incoming_attempt_amount_minor_30d_lag"], 1_000_000_000)
        self.assertEqual(observed["global_reports_per_incoming_attempt_30d_lag"], 0.5)
        self.assertEqual(observed["global_reports_per_million_rub_attempted_30d_lag"], 0.2)
        self.assertEqual(observed["global_empty_exposure_30d_lag"], 0)
        self.assertEqual(observed["global_zero_report_rate_30d_lag"], 0)
        self.assertEqual(observed["receiver_direct_density_relative_to_global_30d_lag"], 2)
        self.assertEqual(observed["receiver_linked_density_relative_to_global_30d_lag"], 0)
        self.assertAlmostEqual(observed["receiver_direct_report_excess_vs_global_30d_lag"], 0.5 / math.sqrt(1.5))
        self.assertEqual(observed["receiver_linked_report_excess_vs_global_30d_lag"], 0)

    def test_linked_relative_and_excess_use_existing_local_columns(self):
        events = [
            payment("a", "A", "2026-01-05T12:00:00Z"),
            payment("b", "B", "2026-01-06T12:00:00Z"),
            payment("c", "C", "2026-01-07T12:00:00Z"),
            payment("d", "D", "2026-01-08T12:00:00Z"),
            payment("decision", "A", "2026-01-10T12:00:00Z"),
        ]
        reports = [
            report("ra", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z"),
            report("rb", "B", "2026-01-06T12:00:00Z", "2026-01-08T12:00:00Z"),
        ]
        logins = [login("A", "shared", "2026-01-09T12:00:00Z"), login("B", "shared", "2026-01-09T12:00:00Z")]
        local = project_report_density(events, logins, reports)
        row = project_global_report_context(events, reports, local)[-1]
        self.assertEqual(row[3], 0.5)
        self.assertEqual(row[7:9].tolist(), [2, 2])
        self.assertAlmostEqual(row[9], 0.5 / math.sqrt(1.5))
        self.assertAlmostEqual(row[10], 0.5 / math.sqrt(1.5))

    def test_window_boundaries_unavailable_reports_and_future_prefix(self):
        events = [
            payment("too-old", "A", "2026-01-01T11:59:59Z"),
            payment("lower-edge", "B", "2026-01-01T12:00:00Z"),
            payment("upper-edge", "C", "2026-01-30T12:00:00Z"),
            payment("decision", "A", "2026-01-31T12:00:00Z"),
        ]
        reports = [
            report("lower", "B", "2026-01-01T12:00:00Z", "2026-01-03T00:00:00Z"),
            report("too-old", "A", "2026-01-01T11:59:59Z", "2026-01-03T00:00:00Z"),
            report("upper", "C", "2026-01-30T12:00:00Z", "2026-01-31T12:00:00Z"),
            report("not-yet", "B", "2026-01-02T12:00:00Z", "2026-01-31T12:00:00Z"),
        ]
        base_local = project_report_density(events, [], reports)
        base = project_global_report_context(events, reports, base_local)
        observed = dict(zip(GLOBAL_CONTEXT_FEATURE_NAMES, base[-1], strict=True))
        self.assertEqual(observed["global_report_count_30d_lag"], 1)
        self.assertEqual(observed["global_incoming_attempt_count_30d_lag"], 1)
        self.assertEqual(observed["global_incoming_attempt_amount_minor_30d_lag"], 100_000_000)
        self.assertEqual(observed["global_reports_per_incoming_attempt_30d_lag"], 1)

        extended_events = [*events, payment("future", "D", "2026-02-01T12:00:00Z")]
        extended_reports = [
            *reports,
            report("future-report", "B", "2026-01-02T12:00:00Z", "2026-02-01T12:00:00Z"),
        ]
        extended_local = project_report_density(extended_events, [], extended_reports)
        extended = project_global_report_context(extended_events, extended_reports, extended_local)
        np.testing.assert_array_equal(base, extended[:-1])

    def test_zero_report_rate_and_empty_exposure_are_distinct(self):
        with_exposure = [
            payment("prior", "A", "2026-01-05T12:00:00Z"),
            payment("decision", "A", "2026-01-10T12:00:00Z"),
        ]
        local = project_report_density(with_exposure, [], [])
        row = project_global_report_context(with_exposure, [], local)[-1]
        self.assertEqual(
            row[[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]].tolist(),
            [
                0,
                1,
                100_000_000,
                0,
                0,
                0,
                1,
                0,
                0,
                0,
                0,
            ],
        )

        without_exposure = [payment("decision", "A", "2026-01-10T12:00:00Z")]
        complaints = [report("r", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")]
        local = project_report_density(without_exposure, [], complaints)
        row = project_global_report_context(without_exposure, complaints, local)[0]
        self.assertEqual(row.tolist(), [1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 0])

    def test_repeated_ids_deduplicate_and_conflicting_id_is_rejected(self):
        prior = payment("prior", "A", "2026-01-05T12:00:00Z")
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        complaint = report("r", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")
        events = [prior, dict(prior), decision]
        complaints = [complaint, dict(complaint)]
        local = project_report_density(events, [], complaints)
        row = project_global_report_context(events, complaints, local)[-1]
        self.assertEqual(row[[0, 1, 2, 3, 4]].tolist(), [1, 1, 100_000_000, 1, 1])
        with self.assertRaisesRegex(ValueError, "conflicting payment event identity"):
            project_global_report_context([prior, {**prior, "target_account_id": "B"}, decision], [], np.zeros((3, 14)))
        with self.assertRaisesRegex(ValueError, "conflicting receiver report identity"):
            project_global_report_context([decision], [complaint, {**complaint, "recipient": "B"}], np.zeros((1, 14)))

    def test_aware_instants_not_iso_text_order_determine_availability(self):
        events = [
            payment("prior", "A", "2026-01-01T10:00:00+02:00"),
            payment("decision", "A", "2026-01-03T08:30:00Z"),
        ]
        reports = [
            report("later", "A", "2026-01-01T08:00:00Z", "2026-01-03T09:00:00Z"),
            report("earlier", "A", "2026-01-01T08:00:00Z", "2026-01-03T10:00:00+02:00"),
        ]
        local = project_report_density(events, [], reports)
        row = project_global_report_context(events, reports, local)[-1]
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], 1)

    def test_invalid_inputs_and_nonfinite_local_density_fail(self):
        earlier = payment("earlier", "A", "2026-01-05T12:00:00Z")
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        with self.assertRaisesRegex(ValueError, "14-column density rows"):
            project_global_report_context([decision], [], np.zeros((1, 13)))
        with self.assertRaisesRegex(ValueError, "finite 14-column density rows"):
            project_global_report_context([decision], [], np.full((1, 14), np.nan))
        with self.assertRaisesRegex(ValueError, "nonnegative local density"):
            project_global_report_context([decision], [], np.full((1, 14), -1))
        with self.assertRaisesRegex(ValueError, "chronological"):
            project_global_report_context([decision, earlier], [], np.zeros((2, 14)))
        with self.assertRaisesRegex(ValueError, "24h"):
            project_global_report_context(
                [decision], [report("r", "A", "2026-01-05T12:00:00Z", "2026-01-06T11:59:59Z")], np.zeros((1, 14))
            )
        for money in (
            {"amount_minor": "0", "currency": "RUB"},
            {"amount_minor": "01", "currency": "RUB"},
            {"amount_minor": 100, "currency": "RUB"},
            {"amount_minor": "100", "currency": "USD"},
        ):
            with self.subTest(money=money), self.assertRaisesRegex(ValueError, "RUB money"):
                project_global_report_context([{**decision, "money": money}], [], np.zeros((1, 14)))


if __name__ == "__main__":
    unittest.main()
