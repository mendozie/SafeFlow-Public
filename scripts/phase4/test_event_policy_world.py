import unittest

from scripts.phase4.event_policy_world import execute_plan


class PublicExecutorTests(unittest.TestCase):
    def test_credit_draw_is_income_only_after_settlement_and_truth_ignored(self):
        i = dict(
            instruction_id="i",
            at="2026-01-02T12:00:00+03:00",
            amount_minor=50000,
            operation_kind="transfer",
            account_id="cash",
            recipient_id="r",
            recipient_new=True,
            device_changed=None,
            response="confirm",
            response_delay=40,
            funding=dict(inflow_type="bank_credit", amount_minor=100000),
        )
        p = dict(owner_id="o", initial_cash_minor=100000, instructions=[i])
        result = execute_plan(p, retain_trace=True)
        self.assertEqual(result["cash_final_minor"], 200000)
        self.assertEqual(result["credit"]["principal_minor"], 100000)
        self.assertEqual(result["credit"]["fees_minor"], 33000)
        self.assertEqual(result["rows"][0]["features"]["bank_credit_inflow_24h"], 0)
        self.assertEqual(result["rows"][0]["features"]["amount_minor"], 100000)
        self.assertEqual(result["cash_final_minor"], 200000)
        p["truth"] = "fraud"
        i["scenario"] = "ato"
        other = execute_plan(p, retain_trace=True)
        self.assertEqual(result["history"], other["history"])
        self.assertEqual(result["rows"][0]["features"], other["rows"][0]["features"])

    def test_denied_attempt_never_becomes_spend(self):
        i = dict(
            instruction_id="i",
            at="2026-01-02T12:00:00+03:00",
            amount_minor=50000,
            operation_kind="transfer",
            account_id="cash",
            recipient_id="r",
            recipient_new=True,
            device_changed=None,
            response="timeout",
            response_delay=40,
        )
        result = execute_plan(dict(owner_id="o", initial_cash_minor=100, instructions=[i]), retain_trace=True)
        self.assertFalse(result["rows"][0]["eligible"])
        self.assertEqual(result["cash_final_minor"], 100)
        self.assertEqual([e["kind"] for e in result["history"]][-2:], ["attempt", "decline"])
