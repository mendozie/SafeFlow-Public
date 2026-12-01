"""Receiver links use only public access and available complaint history."""

import unittest

from scripts.phase4.lab_quality_receiver_graph import (
    RECEIVER_FEATURE_NAMES,
    make_receiver_observations,
    project_receiver_graph,
    registered_receiver_credential,
    verify_receiver_logins,
)


class ReceiverGraphTest(unittest.TestCase):
    def test_common_receiver_login_verifier_checks_account_credential(self):
        secret = registered_receiver_credential(3, "account-A")
        attempt = {"account_id": "account-A", "device_id": "device-1",
                   "credential": secret, "logged_at": "2026-01-02T12:00:00Z",
                   "available_at": "2026-01-02T12:00:01Z"}
        valid, invalid = verify_receiver_logins(
            [attempt, {**attempt, "credential": "incorrect"}], {"account-A": secret},
        )
        self.assertTrue(valid["success"])
        self.assertFalse(invalid["success"])
        self.assertNotIn("credential", valid)
        self.assertEqual(set(valid), {"account_id", "device_id", "logged_at",
                                      "available_at", "success"})

    def test_first_use_account_inherits_only_prior_direct_device_reports(self):
        event = {"event_id": "pay-A", "target_account_id": "A",
                 "occurred_at": "2026-01-03T12:00:00Z"}
        logins = [
            {"account_id": "A", "device_id": "device-1", "logged_at": "2026-01-03T11:00:00Z",
             "available_at": "2026-01-03T11:00:00Z", "success": True},
            {"account_id": "B", "device_id": "device-1", "logged_at": "2026-01-02T10:00:00Z",
             "available_at": "2026-01-02T10:00:00Z", "success": True},
            {"account_id": "B", "device_id": "device-2", "logged_at": "2026-01-02T11:00:00Z",
             "available_at": "2026-01-02T11:00:00Z", "success": True},
            {"account_id": "A", "device_id": "device-2", "logged_at": "2026-01-03T11:00:00Z",
             "available_at": "2026-01-03T11:00:00Z", "success": True},
            {"account_id": "C", "device_id": "device-1", "logged_at": "2026-01-03T12:00:00Z",
             "available_at": "2026-01-03T12:00:00Z", "success": True},
        ]
        reports = [
            {"report_id": "report-B", "recipient": "B",
             "source_case_last_at": "2026-01-01T12:00:00Z",
             "available_at": "2026-01-03T10:00:00Z"},
            {"report_id": "late-report", "recipient": "C",
             "source_case_last_at": "2026-01-01T12:00:00Z",
             "available_at": "2026-01-03T13:00:00Z"},
        ]
        current = project_receiver_graph([event], logins, reports)
        self.assertEqual(current.shape, (1, len(RECEIVER_FEATURE_NAMES)))
        observed = dict(zip(RECEIVER_FEATURE_NAMES, current[0], strict=True))
        self.assertEqual(observed["receiver_direct_reports"], 0)
        self.assertEqual(observed["receiver_linked_reports"], 1)
        self.assertEqual(observed["receiver_linked_reported_accounts"], 1)
        self.assertEqual(observed["receiver_linked_accounts"], 1)
        self.assertEqual(observed["receiver_max_device_degree"], 2)
        later = [*logins, {"account_id": "D", "device_id": "device-1",
                            "logged_at": "2026-01-04T00:00:00Z",
                            "available_at": "2026-01-04T00:00:00Z", "success": True}]
        self.assertEqual(current.tolist(), project_receiver_graph([event], later, reports).tolist())

    def test_genuine_logins_and_delayed_reports_link_first_use_receiver(self):
        events = [
            {"event_id": "first", "target_account_id": "B",
             "occurred_at": "2026-01-02T12:00:00Z"},
            {"event_id": "second", "target_account_id": "A",
             "occurred_at": "2026-01-05T12:00:00Z"},
        ]
        truth = [{"event_id": "first", "is_fraud": True, "scenario": "ato"},
                 {"event_id": "second", "is_fraud": True, "scenario": "ato"}]
        traces = [{"case_id": eid, "event_ids": [eid], "operator_id": "operator-1",
                   "analogous_kind": "attacker", "target_account_id": target,
                   "allocation": None}
                  for eid, target in (("first", "B"), ("second", "A"))]
        logins, reports, audit = make_receiver_observations(
            events, truth, traces, seed=7, login_coverage=1.0,
            report_coverage=1.0, fraud_report_probability=1.0,
            lawful_report_probability=0.0, min_report_delay_hours=24,
            max_report_delay_hours=24,
            client_by_account={"A": "client-1", "B": "client-2"},
        )
        self.assertEqual(len(reports), 2)
        self.assertEqual(audit["by_scenario"]["ato"]["reports"], 2)
        self.assertTrue(all(set(log) == {"account_id", "device_id", "logged_at",
                                              "available_at", "success"}
                            for log in logins))
        projected = project_receiver_graph(events, logins, reports)
        linked_column = RECEIVER_FEATURE_NAMES.index("receiver_linked_reports")
        self.assertEqual(projected[:, linked_column].tolist(), [0.0, 1.0])

    def test_peer_accounts_of_one_client_share_real_login_device(self):
        events = [{"event_id": eid, "target_account_id": target,
                   "occurred_at": f"2026-01-0{day}T12:00:00Z"}
                  for eid, target, day in (("first", "A", 2), ("second", "B", 3))]
        truth = [{"event_id": eid, "is_fraud": False, "scenario": "legitimate"}
                 for eid in ("first", "second")]
        traces = [{"case_id": eid, "event_ids": [eid], "operator_id": None,
                   "analogous_kind": "peer", "target_account_id": target,
                   "allocation": None}
                  for eid, target in (("first", "A"), ("second", "B"))]
        logins, _, _ = make_receiver_observations(
            events, truth, traces, seed=11, login_coverage=1.0,
            report_coverage=0.0, fraud_report_probability=0.0,
            lawful_report_probability=0.0, min_report_delay_hours=24,
            max_report_delay_hours=24,
            client_by_account={"A": "client-1", "B": "client-1"},
        )
        self.assertEqual({row["device_id"] for row in logins}, {logins[0]["device_id"]})
        rotated, _, _ = make_receiver_observations(
            events, truth, traces, seed=11, login_coverage=1.0,
            report_coverage=0.0, fraud_report_probability=0.0,
            lawful_report_probability=0.0, min_report_delay_hours=24,
            max_report_delay_hours=24,
            client_by_account={"A": "client-1", "B": "client-1"},
            manager_rotation_fraction=1.0, manager_rotation_seed=7111,
        )
        self.assertEqual(len({row["device_id"] for row in rotated}), 2)

    def test_report_stress_seed_preserves_verified_login_stream(self):
        event = {"event_id": "first", "target_account_id": "A",
                 "occurred_at": "2026-01-02T12:00:00Z"}
        truth = [{"event_id": "first", "is_fraud": True, "scenario": "ato"}]
        trace = {"case_id": "first", "event_ids": ["first"],
                 "operator_id": "operator-1", "analogous_kind": "attacker",
                 "target_account_id": "A", "allocation": None}
        args = dict(seed=7, login_coverage=1.0, report_coverage=1.0,
                    fraud_report_probability=1.0, lawful_report_probability=0.0,
                    min_report_delay_hours=24, max_report_delay_hours=24,
                    client_by_account={"A": "client-1"})
        base_logins, base_reports, _ = make_receiver_observations(
            [event], truth, [trace], **args,
        )
        stress_logins, stress_reports, _ = make_receiver_observations(
            [event], truth, [trace], **args, report_seed=7112,
        )
        self.assertEqual(base_logins, stress_logins)
        self.assertNotEqual(base_reports[0]["report_id"], stress_reports[0]["report_id"])


if __name__ == "__main__":
    unittest.main()
