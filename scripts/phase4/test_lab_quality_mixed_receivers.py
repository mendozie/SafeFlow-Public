"""Mixed-use targets must be chosen from earlier, real recipient accounts."""

import unittest

from scripts.phase4.lab_quality_mixed_receivers import plan_mixed_receivers


def case(name, day, target, actor, intent):
    return {"actor_control": actor, "owner_intent": intent,
            "public": {"case_id": name, "source_account_id": f"source-{name}",
                       "target_account_id": target,
                       "payments": [{"event_id": f"payment-{name}",
                                     "occurred_at": f"2026-01-0{day}T12:00:00Z"}],
                       "actions": [{"kind": "beneficiary_registration",
                                    "observation_id": f"registration-{name}",
                                    "occurred_at": f"2026-01-0{day}T11:58:00Z",
                                    "subject_id": target}]}}


class MixedReceiverTest(unittest.TestCase):
    def test_prior_payment_after_planning_time_cannot_supply_a_target(self):
        plans = [case("early-lawful", 1, "merchant-target", "owner", "genuine"),
                 case("early-fraud", 2, "attacker-target", "attacker", "genuine"),
                 case("close-lawful", 2, "merchant-target", "owner", "genuine")]
        plans[2]["public"]["payments"][0]["occurred_at"] = "2026-01-02T12:08:00Z"
        traces = [{"case_id": p["public"]["case_id"],
                   "target_account_id": p["public"]["target_account_id"],
                   "operator_id": "bad" if i == 1 else "shop",
                   "analogous_kind": "attacker" if i == 1 else "merchant",
                   "allocation": None, "event_ids": [p["public"]["payments"][0]["event_id"]]}
                  for i, p in enumerate(plans)]
        clients = {"attacker-target": "bad", "merchant-target": "shop",
                   **{p["public"]["source_account_id"]: f"payer-{i}"
                      for i, p in enumerate(plans)}}
        revised, _, audit = plan_mixed_receivers(
            plans, traces, clients, seed=3, lawful_fraction=1.0, fraud_fraction=0.0,
        )
        self.assertEqual(revised[2]["public"]["target_account_id"], "merchant-target")
        self.assertEqual(audit["no_prior_target_lawful_cases"], 1)

    def test_both_classes_can_use_previously_seen_other_kind_account(self):
        plans = [case("early-fraud", 2, "attacker-target", "attacker", "genuine"),
                 case("early-lawful", 3, "merchant-target", "owner", "genuine"),
                 case("later-lawful", 4, "merchant-target", "owner", "genuine"),
                 case("later-fraud", 5, "attacker-target", "owner", "manipulated")]
        for plan, hour in zip(plans, ("12:00:00", "12:30:00", "13:00:00", "14:00:00"), strict=True):
            plan["public"]["payments"][0]["occurred_at"] = f"2026-01-02T{hour}Z"
            plan["public"]["actions"][0]["occurred_at"] = (
                f"2026-01-02T{int(hour[:2]):02}:{int(hour[3:5])-2:02}:00Z"
                if hour[3:5] != "00" else f"2026-01-02T{int(hour[:2])-1:02}:58:00Z"
            )
        traces = [{"case_id": p["public"]["case_id"],
                   "target_account_id": p["public"]["target_account_id"],
                   "operator_id": ("bad-manager" if "fraud" in p["public"]["case_id"]
                                   else "shop-manager"),
                   "analogous_kind": ("attacker" if "fraud" in p["public"]["case_id"]
                                       else "merchant"), "allocation": None,
                   "event_ids": [p["public"]["payments"][0]["event_id"]]}
                  for p in plans]
        clients = {"attacker-target": "client-bad", "merchant-target": "client-shop",
                   **{f"source-{p['public']['case_id']}": f"client-source-{i}"
                      for i, p in enumerate(plans)}}
        revised, receiver_traces, audit = plan_mixed_receivers(
            plans, traces, clients, seed=3, lawful_fraction=1.0,
            fraud_fraction=1.0,
        )
        targets = [p["public"]["target_account_id"] for p in revised]
        self.assertEqual(targets, ["attacker-target", "merchant-target",
                                   "attacker-target", "merchant-target"])
        self.assertEqual(revised[2]["public"]["actions"][0]["subject_id"],
                         "attacker-target")
        self.assertEqual(receiver_traces[2]["operator_id"], "bad-manager")
        self.assertEqual(receiver_traces[3]["operator_id"], "shop-manager")
        self.assertEqual(audit["changed_lawful_cases"], 1)
        self.assertEqual(audit["changed_fraud_cases"], 1)
        self.assertGreaterEqual(audit["accounts_with_both_intents_within_1d"], 1)

    def test_future_receipt_cannot_hide_older_visible_receipt(self):
        plans = [case("old-lawful", 1, "merchant-target", "owner", "genuine"),
                 case("old-fraud", 1, "attacker-target", "attacker", "genuine"),
                 case("future-fraud", 2, "attacker-target", "attacker", "genuine"),
                 case("current-lawful", 2, "merchant-target", "owner", "genuine")]
        times = ("2026-01-01T12:01:00Z", "2026-01-01T12:02:00Z",
                 "2026-01-02T12:00:00Z", "2026-01-02T12:08:00Z")
        for plan, timestamp in zip(plans, times, strict=True):
            plan["public"]["payments"][0]["occurred_at"] = timestamp
        traces = [{"case_id": p["public"]["case_id"],
                   "target_account_id": p["public"]["target_account_id"],
                   "operator_id": "bad" if "fraud" in p["public"]["case_id"] else "shop",
                   "analogous_kind": "attacker" if "fraud" in p["public"]["case_id"]
                                      else "merchant", "allocation": None,
                   "event_ids": [p["public"]["payments"][0]["event_id"]]} for p in plans]
        clients = {"attacker-target": "bad", "merchant-target": "shop",
                   **{p["public"]["source_account_id"]: f"payer-{i}"
                      for i, p in enumerate(plans)}}
        revised, _, audit = plan_mixed_receivers(
            plans, traces, clients, seed=3, lawful_fraction=1.0, fraud_fraction=0.0,
        )
        self.assertEqual(revised[-1]["public"]["target_account_id"], "attacker-target")
        self.assertGreaterEqual(audit["changed_lawful_cases"], 1)
        truncated, _, _ = plan_mixed_receivers(
            plans[:2] + plans[3:], traces[:2] + traces[3:], clients,
            seed=3, lawful_fraction=1.0, fraud_fraction=0.0,
        )
        self.assertEqual(truncated[-1]["public"], revised[-1]["public"])


if __name__ == "__main__":
    unittest.main()
