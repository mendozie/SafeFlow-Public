"""Transaction confirmation is a prepayment observation, not a fraud label."""

import unittest

from scripts.phase4.lab_quality_confirmation import (
    CONFIRMATION_FEATURE_NAMES,
    confirm_payment,
    issue_request,
    make_confirmation_overlay,
    project_confirmation,
    registered_key,
)


class ConfirmationTest(unittest.TestCase):
    def setUp(self):
        self.event = {
            "event_id": "event-1", "source_account_id": "source-1",
            "target_account_id": "target-1", "money": {"amount_minor": "12345", "currency": "RUB"},
            "occurred_at": "2026-01-02T12:00:00Z",
        }
        self.key = registered_key(123, "source-1")
        self.request = issue_request(self.event, 123)

    def test_verifier_binds_proof_to_full_payment_and_exposes_status_only(self):
        valid = confirm_payment(self.event, self.key, self.request)
        rows, logs = project_confirmation([self.event], {"source-1": self.key},
                                          {"event-1": self.request}, [valid],
                                          {"event-1": True})
        self.assertEqual(rows.tolist(), [[1.0, 0.0, 0.0, 0.0]])
        self.assertEqual(list(CONFIRMATION_FEATURE_NAMES), [
            "confirmation_verified", "confirmation_invalid",
            "confirmation_missing", "confirmation_unavailable",
        ])
        self.assertEqual(set(logs[0]), {"event_id", "status", "logged_at"})
        self.assertEqual(logs[0]["status"], "verified")
        for field, value in (("target_account_id", "other-target"),
                             ("source_account_id", "other-source")):
            altered = {**self.event, field: value}
            if field == "source_account_id":
                registry = {"other-source": registered_key(123, "other-source")}
            else:
                registry = {"source-1": self.key}
            changed, _ = project_confirmation([altered], registry,
                                              {"event-1": self.request}, [valid],
                                              {"event-1": True})
            self.assertEqual(changed.tolist(), [[0.0, 1.0, 0.0, 0.0]])
        altered = {**self.event, "money": {"amount_minor": "12346", "currency": "RUB"}}
        changed, _ = project_confirmation([altered], {"source-1": self.key},
                                          {"event-1": self.request}, [valid],
                                          {"event-1": True})
        self.assertEqual(changed.tolist(), [[0.0, 1.0, 0.0, 0.0]])

    def test_bank_nonce_and_request_window_are_checked(self):
        valid = confirm_payment(self.event, self.key, self.request)
        other_request = {**self.request, "nonce": "client-chosen-nonce"}
        wrong_nonce = confirm_payment(self.event, self.key, other_request)
        for submission in (
            wrong_nonce,
            {**valid, "submitted_at": "2026-01-02T11:59:57Z"},
            {**valid, "submitted_at": "2026-01-02T11:59:59.900000Z"},
            {**valid, "event_id": "different-event"},
        ):
            rows, _ = project_confirmation([self.event], {"source-1": self.key},
                                           {"event-1": self.request}, [submission],
                                           {"event-1": True})
            self.assertEqual(rows.tolist(), [[0.0, 1.0, 0.0, 0.0]])

    def test_owner_and_manipulated_owner_share_proof_behavior(self):
        events = [{**self.event, "event_id": f"event-{i}"} for i in range(1, 4)]
        truth = [{"event_id": e["event_id"], "scenario": scenario}
                 for e, scenario in zip(events,
                                        ("legitimate", "social_engineering", "ato"),
                                        strict=True)]
        cases = {e["event_id"]: f"case-{i}" for i, e in enumerate(events)}
        rows, public, private = make_confirmation_overlay(
            events, truth, cases, seed=42, service_coverage=1.0,
            owner_key_available=1.0, attacker_key_possession=0.0,
        )
        self.assertEqual(rows[0].tolist(), rows[1].tolist())
        self.assertEqual(rows[0].tolist(), [1.0, 0.0, 0.0, 0.0])
        self.assertIn(public[2]["status"], ("missing", "invalid"))
        self.assertTrue(all(set(row) == {"event_id", "status", "logged_at"}
                            for row in public))
        self.assertEqual(private["by_scenario"]["ato"]["events"], 1)

    def test_attacker_stress_seed_keeps_owner_exchange_identical(self):
        events = [{**self.event, "event_id": f"event-{i}"} for i in range(1, 4)]
        truth = [{"event_id": e["event_id"], "scenario": scenario}
                 for e, scenario in zip(events,
                                        ("legitimate", "social_engineering", "ato"),
                                        strict=True)]
        cases = {e["event_id"]: f"case-{i}" for i, e in enumerate(events)}
        args = dict(seed=42, service_coverage=0.9, owner_key_available=0.5,
                    attacker_key_possession=0.2)
        nominal, public_nominal, _ = make_confirmation_overlay(events, truth, cases, **args)
        stressed, public_stressed, _ = make_confirmation_overlay(
            events, truth, cases, **{**args, "attacker_key_possession": 0.6},
            attacker_seed=7113,
        )
        self.assertEqual(nominal[:2].tolist(), stressed[:2].tolist())
        self.assertEqual(public_nominal[:2], public_stressed[:2])


if __name__ == "__main__":
    unittest.main()
