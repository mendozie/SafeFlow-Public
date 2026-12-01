import unittest
from copy import deepcopy

import numpy as np

from scripts.phase4.event_policy_world import execute_plan
from scripts.phase4.nr_null_control import assign_labels, generate_public, public_plan, validate_protocol


class PrivateAssignmentTests(unittest.TestCase):
    def test_exact_counts_and_three_positions_with_full_support(self):
        labels = assign_labels(20, 0.03, 201001)
        self.assertEqual(labels.shape, (20, 20))
        self.assertEqual(int(labels.sum()), 12)
        self.assertEqual(sorted(np.unique(labels.sum(axis=1)).tolist()), [0, 3])
        self.assertTrue(np.array_equal(labels, assign_labels(20, 0.03, 201001)))
        support = set()
        for seed in range(40):
            support.update(np.flatnonzero(assign_labels(2, 0.15, seed).any(axis=0)).tolist())
        self.assertEqual(support, set(range(20)))


class PublicWorldTests(unittest.TestCase):
    def test_private_assignments_cannot_change_public_world(self):
        public, meta = generate_public(101001, owners=3)
        before = {key: value.copy() for key, value in public.items()}
        assign_labels(3, 0.05, 201001)
        assign_labels(3, 0.10, 201002)
        after, again = generate_public(101001, owners=3)
        self.assertEqual(public["X"].shape, (60, 27))
        self.assertEqual(public["sequence"].shape, (60, 32, 4))
        self.assertEqual(set(public) & {"y", "scenario", "case", "truth", "observed"}, set())
        for key in before:
            np.testing.assert_equal(before[key], after[key])
        self.assertEqual(meta["public_hashes"], again["public_hashes"])

    def test_id_rename_and_future_mutation_preserve_prefix(self):
        plan = public_plan(101001, 0)
        base = execute_plan(plan, retain_trace=True)
        owner = plan["owner_id"]
        mapping = {owner: "opaque-owner", owner + "-cash": "opaque-owner-cash"}
        mapping.update({row["instruction_id"]: f"opaque-instruction-{i}" for i, row in enumerate(plan["instructions"])})
        recipients = set(plan["initial_known_recipients"]) | {row["recipient_id"] for row in plan["instructions"]}
        mapping.update({recipient: f"opaque-recipient-{i}" for i, recipient in enumerate(sorted(recipients))})
        mapping.update({event["event_id"]: f"opaque-owner-e{i}" for i, event in enumerate(base["history"])})
        self.assertEqual(len(set(mapping.values())), len(mapping))
        self.assertTrue(all(original != renamed for original, renamed in mapping.items()))
        self.assertTrue({"reserve", "settle"}.issubset({event["kind"] for event in base["history"]}))

        def rename(value):
            if isinstance(value, dict):
                return {rename(key): rename(item) for key, item in value.items()}
            if isinstance(value, list):
                return [rename(item) for item in value]
            return mapping.get(value, value) if isinstance(value, str) else value

        other = execute_plan(rename(plan), retain_trace=True)
        for left, right in zip(base["rows"], other["rows"]):
            self.assertEqual(left["features"], right["features"])
            np.testing.assert_equal(left["sequence"], right["sequence"])
            self.assertEqual(left["eligible"], right["eligible"])
        self.assertEqual(base["cash_final_minor"], other["cash_final_minor"])
        self.assertEqual(rename(base["credit"]), other["credit"])
        self.assertEqual(rename(base["history"]), other["history"])
        mutated = deepcopy(plan)
        mutated["instructions"][-1]["amount_minor"] = 100_000_000
        later = execute_plan(mutated, retain_trace=True)
        for left, right in zip(base["rows"][:-1], later["rows"][:-1]):
            self.assertEqual(left["features"], right["features"])
            np.testing.assert_equal(left["sequence"], right["sequence"])

    def test_recipient_becomes_known_only_after_accepted_attempt(self):
        plan = public_plan(101001, 0)
        plan["instructions"] = plan["instructions"][:2]
        plan["initial_known_recipients"] = []
        for row, amount in zip(plan["instructions"], (1000, 100)):
            row.update(
                account_id="cash", operation_kind="transfer", recipient_id="unseen-recipient", amount_minor=amount
            )
        plan["initial_cash_minor"] = 500
        declined = execute_plan(plan, retain_trace=True)
        self.assertFalse(declined["rows"][0]["eligible"])
        self.assertTrue(declined["rows"][1]["eligible"])
        self.assertEqual(declined["rows"][1]["features"]["recipient_new"], 1)
        plan["initial_cash_minor"] = 5000
        accepted = execute_plan(plan, retain_trace=True)
        self.assertTrue(accepted["rows"][0]["eligible"])
        self.assertEqual(accepted["rows"][0]["features"]["recipient_new"], 1)
        self.assertEqual(accepted["rows"][1]["features"]["recipient_new"], 0)


class RegistrationTests(unittest.TestCase):
    def test_unregistered_panel_is_rejected_before_generation(self):
        with self.assertRaisesRegex(ValueError, "registered_panel_contract_required"):
            validate_protocol({"null_control": {"panel_contract": {}}})

    def test_declined_credit_funding_does_not_create_cash_or_fraud_success(self):
        plan = public_plan(101001, 0)
        funding = deepcopy(plan["instructions"][9])
        funding["funding"] = dict(inflow_type="bank_credit", amount_minor=100_000_000)
        plan["instructions"] = [funding]
        result = execute_plan(plan, retain_trace=True)
        self.assertFalse(result["rows"][0]["eligible"])
        self.assertEqual(result["cash_final_minor"], plan["initial_cash_minor"])
        self.assertEqual(result["credit"]["principal_minor"], 0)
        self.assertEqual(result["rows"][0]["features"]["bank_credit_inflow_24h"], 0)
        self.assertNotIn("cash_inflow", [row["kind"] for row in result["history"]])

    def test_private_fields_do_not_change_public_execution(self):
        plan = public_plan(101002, 1)
        original = execute_plan(plan, retain_trace=True)
        plan["truth"] = "fraud"
        for row in plan["instructions"]:
            row["private_intent"] = "ato"
        renamed = execute_plan(plan, retain_trace=True)
        self.assertEqual(original["history"], renamed["history"])
        self.assertEqual(original["cash_final_minor"], renamed["cash_final_minor"])
        for left, right in zip(original["rows"], renamed["rows"]):
            self.assertEqual(left["features"], right["features"])
            np.testing.assert_equal(left["sequence"], right["sequence"])
