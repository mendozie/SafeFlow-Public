"""Report density uses lag-matched public attempts and available reports."""

import unittest

from scripts.phase4.lab_quality_report_density import (
    REPORT_DENSITY_FEATURE_NAMES,
    project_report_density,
)


def payment(event_id, recipient, at, amount_minor="10000"):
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


def login(account, device, at, *, success=True):
    return {"account_id": account, "device_id": device, "logged_at": at, "available_at": at, "success": success}


class ReportDensityTest(unittest.TestCase):
    def test_direct_lag_matched_attempts_and_report_density(self):
        events = [
            payment("prior-1", "A", "2026-01-05T12:00:00Z", "100000000"),
            payment("prior-2", "A", "2026-01-06T12:00:00Z", "300000000"),
            payment("decision", "A", "2026-01-10T12:00:00Z"),
        ]
        reports = [report("r-1", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")]
        rows = project_report_density(events, [], reports)
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(rows.shape, (3, len(REPORT_DENSITY_FEATURE_NAMES)))
        self.assertEqual(observed["receiver_direct_report_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_30d_lag"], 2)
        self.assertEqual(observed["receiver_direct_incoming_attempt_amount_minor_30d_lag"], 400000000)
        self.assertEqual(observed["receiver_direct_reports_per_incoming_attempt_30d_lag"], 0.5)
        self.assertEqual(observed["receiver_direct_reports_per_million_rub_attempted_30d_lag"], 0.25)
        self.assertEqual(observed["receiver_direct_empty_exposure_30d_lag"], 0)
        self.assertEqual(observed["receiver_linked_empty_exposure_30d_lag"], 1)

    def test_linked_accounts_are_deduplicated_across_devices_and_kept_separate(self):
        events = [
            payment("direct-old", "A", "2026-01-01T12:00:00Z", "100000000"),
            payment("linked-b", "B", "2026-01-05T12:00:00Z", "100000000"),
            payment("linked-c", "C", "2026-01-06T12:00:00Z", "200000000"),
            payment("direct-recent", "A", "2026-01-31T11:00:00Z"),
            payment("decision", "A", "2026-01-31T12:00:00Z"),
        ]
        logins = [
            login("A", "device-1", "2026-01-01T00:00:00Z"),
            login("A", "device-2", "2026-01-01T00:00:00Z"),
            login("B", "device-1", "2026-01-01T00:00:00Z"),
            login("B", "device-2", "2026-01-01T00:00:00Z"),
            login("C", "device-2", "2026-01-01T00:00:00Z"),
        ]
        reports = [report("B-complaint", "B", "2026-01-05T12:00:00Z", "2026-01-08T12:00:00Z")]
        rows = project_report_density(events, logins, [*reports, *reports])
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_1d"], 1)
        self.assertEqual(observed["receiver_linked_incoming_attempt_count_30d_lag"], 2)
        self.assertEqual(observed["receiver_linked_incoming_attempt_amount_minor_30d_lag"], 300000000)
        self.assertEqual(observed["receiver_linked_report_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_linked_reports_per_incoming_attempt_30d_lag"], 0.5)
        self.assertAlmostEqual(observed["receiver_linked_reports_per_million_rub_attempted_30d_lag"], 1 / 3)

    def test_lag_window_edges_and_future_public_rows_do_not_change_decision(self):
        events = [
            payment("too-old", "A", "2026-01-01T11:59:59Z"),
            payment("lower-edge", "A", "2026-01-01T12:00:00Z"),
            payment("upper-edge", "A", "2026-01-30T12:00:00Z"),
            payment("decision", "A", "2026-01-31T12:00:00Z"),
        ]
        reports = [
            report("lower", "A", "2026-01-01T12:00:00Z", "2026-01-03T00:00:00Z"),
            report("upper", "A", "2026-01-30T12:00:00Z", "2026-01-31T12:00:00Z"),
            report("not-yet", "A", "2026-01-01T12:00:00Z", "2026-01-31T12:00:00Z"),
        ]
        base = project_report_density(events, [], reports)[-1]
        later = project_report_density(
            [*events, payment("future", "A", "2026-02-01T12:00:00Z")],
            [login("A", "device", "2026-01-31T12:00:00Z"), login("B", "device", "2026-01-31T12:00:00Z")],
            [*reports, report("future", "A", "2026-01-01T12:00:00Z", "2026-02-01T12:00:00Z")],
        )[-2]
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, base, strict=True))
        self.assertEqual(observed["receiver_direct_report_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_1d"], 1)
        self.assertEqual(base.tolist(), later.tolist())

    def test_repeated_event_identity_does_not_inflate_exposure(self):
        prior = payment("prior", "A", "2026-01-05T12:00:00Z")
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        rows = project_report_density([prior, dict(prior), decision], [], [])
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_30d_lag"], 1)
        with self.assertRaisesRegex(ValueError, "conflicting.*event"):
            project_report_density([prior, {**prior, "target_account_id": "B"}, decision], [], [])

    def test_attempted_amount_uses_positive_canonical_rub_minor_units(self):
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        for money in (
            {"amount_minor": "0", "currency": "RUB"},
            {"amount_minor": "01", "currency": "RUB"},
            {"amount_minor": 100, "currency": "RUB"},
            {"amount_minor": "100", "currency": "USD"},
        ):
            with self.subTest(money=money), self.assertRaisesRegex(ValueError, "RUB money"):
                project_report_density([{**decision, "money": money}], [], [])

    def test_availability_is_sorted_by_instant_across_utc_offsets(self):
        events = [payment("prior", "A", "2026-01-01T08:00:00Z"), payment("decision", "A", "2026-01-03T08:30:00Z")]
        reports = [
            report("future", "A", "2026-01-01T08:00:00Z", "2026-01-03T09:00:00Z"),
            report("available", "A", "2026-01-01T08:00:00Z", "2026-01-03T10:00:00+02:00"),
        ]
        rows = project_report_density(events, [], reports)
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(observed["receiver_direct_report_count_30d_lag"], 1)

    def test_requires_chronological_decisions(self):
        first = payment("first", "A", "2026-01-05T12:00:00Z")
        second = payment("second", "A", "2026-01-06T12:00:00Z")
        with self.assertRaisesRegex(ValueError, "chronological"):
            project_report_density([second, first], [], [])

    def test_unavailable_and_failed_access_cannot_expose_linked_history(self):
        events = [payment("peer", "B", "2026-01-05T12:00:00Z"), payment("decision", "A", "2026-01-10T12:00:00Z")]
        reports = [report("peer-report", "B", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")]
        accesses = [
            login("A", "shared", "2026-01-09T12:00:00Z"),
            login("B", "shared", "2026-01-09T12:00:00Z", success=False),
            login("B", "shared", "2026-01-10T12:00:00Z"),
        ]
        rows = project_report_density(events, accesses, reports)
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[-1], strict=True))
        self.assertEqual(observed["receiver_linked_report_count_30d_lag"], 0)
        self.assertEqual(observed["receiver_linked_incoming_attempt_count_30d_lag"], 0)

    def test_report_without_public_exposure_has_explicit_empty_rates(self):
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        earlier_report = report("old-case", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")
        rows = project_report_density([decision], [], [earlier_report])
        observed = dict(zip(REPORT_DENSITY_FEATURE_NAMES, rows[0], strict=True))
        self.assertEqual(observed["receiver_direct_report_count_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_incoming_attempt_count_30d_lag"], 0)
        self.assertEqual(observed["receiver_direct_empty_exposure_30d_lag"], 1)
        self.assertEqual(observed["receiver_direct_reports_per_incoming_attempt_30d_lag"], 0)
        self.assertEqual(observed["receiver_direct_reports_per_million_rub_attempted_30d_lag"], 0)

    def test_rejects_conflicting_report_and_short_delay(self):
        decision = payment("decision", "A", "2026-01-10T12:00:00Z")
        one = report("r", "A", "2026-01-05T12:00:00Z", "2026-01-07T12:00:00Z")
        with self.assertRaisesRegex(ValueError, "conflicting.*report"):
            project_report_density([decision], [], [one, {**one, "recipient": "B"}])
        with self.assertRaisesRegex(ValueError, "24h"):
            project_report_density(
                [decision], [], [report("early", "A", "2026-01-05T12:00:00Z", "2026-01-06T11:59:59Z")]
            )


if __name__ == "__main__":
    unittest.main()
