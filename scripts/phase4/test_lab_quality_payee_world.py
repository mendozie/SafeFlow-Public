"""Passive synthetic payee-check world contracts."""

import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from scripts.phase4.lab_quality_payee_check import project_payee_checks
from scripts.phase4.lab_quality_payee_world import make_payee_world


def fixture():
    world = {
        "accounts": [
            {"account_id": "source", "client_id": "payer"},
            {"account_id": "target", "client_id": "receiver"},
        ]
    }
    events = [
        {
            "event_id": "payment",
            "source_account_id": "source",
            "target_account_id": "target",
            "occurred_at": "2026-01-02T12:00:00Z",
        }
    ]
    case_ids = {"payment": "case"}
    case_plans = [
        {
            "owner_intent": "genuine",
            "actor_control": "owner",
            "public": {
                "case_id": "case",
                "source_account_id": "source",
                "target_account_id": "target",
                "payments": [{"event_id": "payment", "occurred_at": "2026-01-02T12:00:00Z"}],
                "actions": [
                    {"kind": "beneficiary_registration", "subject_id": "target", "occurred_at": "2026-01-02T11:58:00Z"}
                ],
            },
        }
    ]
    return events, case_ids, case_plans, world


class PayeeWorldTest(unittest.TestCase):
    def test_passive_check_precedes_existing_payment(self):
        events, case_ids, plans, world = fixture()
        original_events = [dict(event) for event in events]
        checks, audit = make_payee_world(
            events,
            case_ids,
            plans,
            world,
            seed=12,
            ordinary_no_match=0.25,
            manipulated_no_match=0.75,
            close_probability=0.1,
            service_coverage=1.0,
            response_delay_seconds=2,
        )
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["source_account_id"], "source")
        self.assertEqual(checks[0]["target_account_id"], "target")
        self.assertEqual(checks[0]["name_edited_since_previous"], False)
        self.assertLess(
            datetime.fromisoformat(checks[0]["available_at"]),
            datetime.fromisoformat(events[0]["occurred_at"].replace("Z", "+00:00")),
        )
        self.assertEqual(events, original_events)
        self.assertTrue(audit["hypothetical"])

    def test_truth_and_actor_control_cannot_change_public_checks(self):
        events, case_ids, plans, world = fixture()
        settings = dict(
            seed=42,
            ordinary_no_match=0.25,
            manipulated_no_match=0.75,
            close_probability=0.1,
            service_coverage=1.0,
            response_delay_seconds=2,
        )
        original = make_payee_world(events, case_ids, plans, world, **settings)
        changed_events, changed_plans = deepcopy(events), deepcopy(plans)
        changed_events[0]["is_fraud"] = True
        changed_events[0]["scenario"] = "social_engineering"
        changed_plans[0]["actor_control"] = "attacker"
        changed_plans[0]["truth"] = {"is_fraud": True}
        altered = make_payee_world(changed_events, case_ids, changed_plans, world, **settings)
        self.assertEqual(original, altered)

    def test_both_intents_can_produce_matching_and_nonmatching_checks(self):
        start = datetime(2026, 1, 2, 12, tzinfo=UTC)
        events, case_ids, plans = [], {}, []
        world = {
            "accounts": [
                {"account_id": "source", "client_id": "payer"},
                {"account_id": "target", "client_id": "receiver"},
            ]
        }
        for index in range(120):
            case, event_id = f"case-{index}", f"event-{index}"
            at = start + timedelta(minutes=index)
            first = at.isoformat()
            beneficiary = (at - timedelta(seconds=120)).isoformat()
            events.append(
                {
                    "event_id": event_id,
                    "source_account_id": "source",
                    "target_account_id": "target",
                    "occurred_at": first,
                }
            )
            case_ids[event_id] = case
            plans.append(
                {
                    "owner_intent": "genuine" if index < 60 else "manipulated",
                    "actor_control": "owner",
                    "public": {
                        "case_id": case,
                        "source_account_id": "source",
                        "target_account_id": "target",
                        "payments": [{"event_id": event_id, "occurred_at": first}],
                        "actions": [
                            {"kind": "beneficiary_registration", "subject_id": "target", "occurred_at": beneficiary}
                        ],
                    },
                }
            )
        checks, audit = make_payee_world(
            events,
            case_ids,
            plans,
            world,
            seed=45,
            ordinary_no_match=0.3,
            manipulated_no_match=0.7,
            close_probability=0.1,
            service_coverage=1.0,
            response_delay_seconds=1,
        )
        self.assertEqual(len(checks), 120)
        for intent in ("genuine", "manipulated"):
            self.assertGreater(audit["by_owner_intent"][intent].get("match", 0), 0)
            self.assertGreater(audit["by_owner_intent"][intent].get("no_match", 0), 0)
        self.assertTrue(all(check["name_edited_since_previous"] is False for check in checks))
        self.assertTrue(
            all(
                set(check)
                == {
                    "check_id",
                    "source_account_id",
                    "target_account_id",
                    "checked_at",
                    "available_at",
                    "status",
                    "name_edited_since_previous",
                }
                for check in checks
            )
        )
        self.assertEqual(project_payee_checks(events, checks).shape, (120, 8))

    def test_unavailable_result_and_invalid_timing_are_explicit(self):
        events, case_ids, plans, world = fixture()
        settings = dict(
            seed=42,
            ordinary_no_match=0.25,
            manipulated_no_match=0.75,
            close_probability=0.1,
            service_coverage=0.0,
            response_delay_seconds=2,
        )
        checks, _ = make_payee_world(events, case_ids, plans, world, **settings)
        self.assertEqual(checks[0]["status"], "unavailable")
        with self.assertRaisesRegex(ValueError, "before the first payment"):
            make_payee_world(events, case_ids, plans, world, **dict(settings, response_delay_seconds=120))
        bad_plans = deepcopy(plans)
        bad_plans[0]["public"]["actions"] = []
        with self.assertRaisesRegex(ValueError, "beneficiary action"):
            make_payee_world(events, case_ids, bad_plans, world, **settings)
