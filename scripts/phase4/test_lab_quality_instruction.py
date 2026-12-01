"""Contracts for passive instruction observations and actor-blind verification."""

import hashlib
import hmac
import json
import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import numpy as np

from scripts.phase4 import lab_quality_instruction as instruction
from scripts.phase4.test_lab_quality_payee_world import fixture


def many_cases(count=100, intent="genuine"):
    events, cases, plans = [], {}, []
    world = fixture()[3]
    for index in range(count):
        row_events, _, row_plans, _ = fixture()
        event, plan = row_events[0], row_plans[0]
        eid, case = f"payment-{index}", f"case-{index}"
        at = datetime(2026, 1, 2, 12, tzinfo=UTC) + timedelta(minutes=index)
        event.update(event_id=eid, occurred_at=at.isoformat())
        plan["owner_intent"] = intent
        plan["public"]["case_id"] = case
        plan["public"]["payments"] = [{"event_id": eid, "occurred_at": at.isoformat()}]
        plan["public"]["actions"][0]["occurred_at"] = (at - timedelta(seconds=120)).isoformat()
        events.append(event)
        cases[eid] = case
        plans.append(plan)
    return events, cases, plans, world


def signed_request(sender="supplier", target="target", key="supplier-secret"):
    request = {"sender_id": sender, "target_account_id": target, "nonce": "request-1"}
    payload = json.dumps(request, sort_keys=True, separators=(",", ":")).encode()
    request["signature"] = hmac.new(key.encode(), payload, hashlib.sha256).hexdigest()
    return request


class InstructionTest(unittest.TestCase):
    def test_private_truth_does_not_change_world_and_no_signal_erases_intent(self):
        data = many_cases()
        journal, _ = instruction.make_instruction_world(*data, seed=91)
        changed = deepcopy(data)
        for event in changed[0]:
            event.update(is_fraud=True, scenario="any", fraud_type="APP")
        for plan in changed[2]:
            plan.update(actor_control="attacker", is_fraud=True, scenario="any")
        self.assertEqual(instruction.make_instruction_world(*changed, seed=91)[0], journal)
        neutral, _ = instruction.make_instruction_world(*data, seed=91, no_signal=True)
        for plan in changed[2]:
            plan["owner_intent"] = "manipulated"
        self.assertEqual(instruction.make_instruction_world(*changed, seed=91, no_signal=True)[0], neutral)

    def test_valid_scams_and_adverse_lawful_cases_exist(self):
        data = many_cases(intent="manipulated")
        journal, audit = instruction.make_instruction_world(
            *data,
            seed=7,
            service_coverage=1,
            verification_error=0,
            lawful_unverifiable=0,
            impersonation_fraction=0,
        )
        self.assertEqual(audit["counts"]["verified"], 100)
        self.assertTrue(any(row["response"]["confident"] for row in journal))
        self.assertTrue(any(row["source_concealed"] for row in audit["private_cases"]))
        lawful = many_cases(intent="genuine")
        _, adverse = instruction.make_instruction_world(
            *lawful,
            seed=7,
            service_coverage=1,
            verification_error=1,
            lawful_unverifiable=0,
        )
        self.assertEqual(adverse["counts"]["signature_invalid"], 100)

    def test_stolen_credential_does_not_bypass_beneficiary_binding(self):
        data = many_cases(intent="manipulated")
        _, audit = instruction.make_instruction_world(
            *data,
            seed=7,
            service_coverage=1,
            verification_error=0,
            lawful_unverifiable=0,
            impersonation_fraction=1,
            credential_compromise=1,
        )
        self.assertGreater(audit["counts"]["verified"], 0)
        self.assertGreater(audit["counts"]["beneficiary_mismatch"], 0)
        self.assertNotIn("signature_invalid", audit["counts"])

    def test_coverage_zero_hides_verification_but_preserves_response(self):
        data = many_cases()
        journal, _ = instruction.make_instruction_world(*data, seed=7, service_coverage=0)
        self.assertTrue(all(row["request"] is None and row["registry"] is None for row in journal))
        features = instruction.project_instruction_observations(data[0], journal)
        np.testing.assert_array_equal(features[:, :4], 0)
        np.testing.assert_array_equal(features[:, 4], 1)
        self.assertGreater(np.count_nonzero(features[:, 6]), 0)

    def test_future_extension_does_not_change_past_features(self):
        small = many_cases(3)
        large = many_cases(8)
        original, _ = instruction.make_instruction_world(*small, seed=7)
        extended, _ = instruction.make_instruction_world(*large, seed=7)
        np.testing.assert_array_equal(
            instruction.project_instruction_observations(small[0], original),
            instruction.project_instruction_observations(large[0], extended)[:3],
        )
        late, _ = instruction.make_instruction_world(*small, seed=7, response_delay_seconds=120)
        np.testing.assert_array_equal(
            instruction.project_instruction_observations(small[0], late),
            np.tile([0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0], (3, 1)),
        )

    def test_invalid_parameters_and_frozen_plan_mismatch_are_rejected(self):
        for settings in (
            {"service_coverage": float("nan")},
            {"concealment": -1},
            {"response_delay_seconds": -1},
            {"seed": True},
            {"no_signal": 1},
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                instruction.make_instruction_world(*fixture(), **({"seed": 1} | settings))
        data = fixture()
        data[2][0]["public"]["payments"][0]["occurred_at"] = "2026-01-02T13:00:00Z"
        with self.assertRaisesRegex(ValueError, "frozen payment"):
            instruction.make_instruction_world(*data, seed=1)

    def test_invalid_public_journal_records_are_rejected(self):
        data = fixture()
        journal, _ = instruction.make_instruction_world(*data, seed=1, service_coverage=1)
        changes = [
            {"source_account_id": "other"},
            {"target_account_id": "other"},
            {"available_at": "2026-01-02T11:57:00Z"},
            {"service_available": 1},
        ]
        for change in changes:
            altered = deepcopy(journal)
            altered[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                instruction.project_instruction_observations(data[0], altered)
        with self.assertRaisesRegex(ValueError, "duplicate instruction observation"):
            instruction.project_instruction_observations(data[0], journal + journal)
        altered = deepcopy(journal)
        altered[0]["response"]["latency_seconds"] = float("nan")
        with self.assertRaises(ValueError):
            instruction.project_instruction_observations(data[0], altered)
        with self.assertRaisesRegex(ValueError, "unique and chronological"):
            instruction.project_instruction_observations(data[0] + data[0], journal)

    def test_projection_uses_evidence_not_private_fields_and_honors_availability(self):
        events, cases, plans, world = fixture()
        journal, _ = instruction.make_instruction_world(
            events,
            cases,
            plans,
            world,
            seed=42,
            service_coverage=1,
            verification_error=0,
            lawful_unverifiable=0,
        )
        journal[0]["response"] = {
            "missing": False,
            "external_contact": True,
            "unfamiliar_source": True,
            "confident": True,
            "latency_seconds": 1.0,
        }
        expected = np.array([[1, 0, 0, 0, 0, 0, 1, 1, 0, 1, 120, 1]])
        np.testing.assert_array_equal(instruction.project_instruction_observations(events, journal), expected)
        altered = deepcopy(journal)
        altered[0].update(is_fraud=True, owner_intent="manipulated", scenario="APP", status="signature_invalid")
        np.testing.assert_array_equal(instruction.project_instruction_observations(events, altered), expected)
        altered[0]["available_at"] = events[0]["occurred_at"]
        np.testing.assert_array_equal(
            instruction.project_instruction_observations(events, altered),
            [[0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0]],
        )

    def test_passive_world_has_common_evidence_and_preserves_inputs(self):
        events, cases, plans, world = fixture()
        original = deepcopy((events, cases, plans, world))
        journal, audit = instruction.make_instruction_world(
            events,
            cases,
            plans,
            world,
            seed=42,
            service_coverage=1,
            verification_error=0,
            lawful_unverifiable=0,
        )
        self.assertEqual(len(journal), 1)
        row = journal[0]
        self.assertEqual(row["event_ids"], ["payment"])
        self.assertEqual(row["source_account_id"], "source")
        self.assertEqual(row["target_account_id"], "target")
        self.assertEqual(instruction.verify_instruction(row["request"], row["registry"]), "verified")
        self.assertEqual((events, cases, plans, world), original)
        self.assertTrue(audit["hypothetical"])
        self.assertNotIn("owner_intent", row)

    def test_common_verifier_checks_credential_and_binding(self):
        registry = {"supplier": {"key": "supplier-secret", "beneficiaries": ["target"]}}
        request = signed_request()
        self.assertEqual(instruction.verify_instruction(request, registry), "verified")
        forged = signed_request(key="another-secret")
        self.assertEqual(instruction.verify_instruction(forged, registry), "signature_invalid")
        redirected = signed_request(target="other-account")
        self.assertEqual(instruction.verify_instruction(redirected, registry), "beneficiary_mismatch")
        self.assertEqual(instruction.verify_instruction(request, {}), "unknown_source")


if __name__ == "__main__":
    unittest.main()
