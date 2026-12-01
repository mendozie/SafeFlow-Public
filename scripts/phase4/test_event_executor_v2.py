import unittest
from copy import deepcopy
from datetime import datetime

import numpy as np

from bank.credit_engine import execute, new_facility, view
from scripts.phase4.event_executor_v2 import execute_timeline


def plan(events, cash=100000, limit=1000000):
    return dict(
        owner_id="owner",
        cash_account_id="cash",
        credit_account_id="card",
        start_at="2026-01-01T00:00:00+03:00",
        initial_cash_minor=cash,
        credit_limit_minor=limit,
        initial_known_recipients=[],
        events=events,
    )


def attempt(iid, at, amount, *, delay=0, terminal="settle", account="cash"):
    return dict(
        kind="attempt",
        instruction_id=iid,
        at=at,
        amount_minor=amount,
        account_id=account,
        operation_kind="transfer" if account == "cash" else "purchase",
        recipient_id="recipient",
        device_changed=False,
        response="confirm",
        response_delay=40,
        completion_delay_seconds=delay,
        terminal=terminal,
        assessed=True,
    )


class CashTimelineTests(unittest.TestCase):
    def test_pending_reserve_decline_release_and_settle_preserve_cash(self):
        events = [
            attempt("first", "2026-01-02T12:00:00+03:00", 60000, delay=120, terminal="release"),
            attempt("declined", "2026-01-02T12:01:00+03:00", 50000),
            attempt("third", "2026-01-02T12:03:00+03:00", 50000),
        ]
        result = execute_timeline(plan(events), include_prefix=False, retain_trace=True)
        self.assertEqual([row["eligible"] for row in result["rows"]], [True, False, True])
        self.assertEqual(result["rows"][1]["features"]["available_minor"], 40000)
        self.assertEqual(result["rows"][1]["features"]["outstanding_reserved_minor"], 60000)
        self.assertEqual(result["rows"][2]["features"]["available_minor"], 100000)
        self.assertEqual(result["rows"][2]["features"]["recipient_new"], 1)
        self.assertEqual(result["cash_final_minor"], 50000)
        self.assertEqual(result["cash_reserved_minor"], 0)
        self.assertEqual(sum(e["amount_minor"] for e in result["history"] if e["kind"] == "cash_outflow"), 50000)

    def test_credit_draw_adds_cash_only_at_successful_settlement(self):
        funding = dict(
            kind="funding",
            instruction_id="draw",
            at="2026-01-02T12:00:00+03:00",
            inflow_type="bank_credit",
            amount_minor=100000,
            completion_delay_seconds=120,
        )
        events = [
            funding,
            attempt("before", "2026-01-02T12:01:00+03:00", 100),
            attempt("after", "2026-01-02T12:03:00+03:00", 100),
        ]
        result = execute_timeline(plan(events), include_prefix=False, retain_trace=True)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(result["rows"][0]["features"]["bank_credit_inflow_24h"], 0)
        self.assertEqual(result["rows"][1]["features"]["bank_credit_inflow_24h"], 100000)
        self.assertEqual(result["cash_final_minor"], 199800)
        self.assertEqual(result["credit"]["principal_minor"], 100000)
        self.assertEqual(result["credit"]["fees_minor"], 33000)
        denied = execute_timeline(plan(events, limit=50000), include_prefix=False, retain_trace=True)
        self.assertEqual(denied["cash_final_minor"], 99800)
        self.assertEqual(denied["credit"]["principal_minor"], 0)
        self.assertFalse(any(e["kind"] == "cash_inflow" for e in denied["history"]))

    def test_repeated_credit_completion_matches_core_without_duplicate_income(self):
        at = "2026-01-02T12:00:00+03:00"
        later = "2026-01-02T12:01:00+03:00"
        funding = dict(kind="funding", instruction_id="draw", at=at, inflow_type="bank_credit", amount_minor=100000)
        repeated = dict(kind="complete", instruction_id="draw", at=later, terminal="settle")
        result = execute_timeline(plan([funding, repeated]), include_prefix=False, retain_trace=True)
        state = execute(
            new_facility(1000000, datetime.fromisoformat(plan([])["start_at"])),
            dict(type="accept"),
            datetime.fromisoformat(plan([])["start_at"]),
        )
        state = execute(
            state,
            dict(type="reserve", operation_id="draw", amount_minor=100000, operation_kind="transfer"),
            datetime.fromisoformat(at),
        )
        state = execute(state, dict(type="settle", operation_id="draw"), datetime.fromisoformat(at))
        state = execute(state, dict(type="settle", operation_id="draw"), datetime.fromisoformat(later))
        self.assertEqual(result["credit"], view(state))
        self.assertEqual(result["cash_final_minor"], 200000)
        self.assertEqual(sum(e["kind"] == "cash_inflow" for e in result["history"]), 1)

    def test_future_response_terminal_and_amount_do_not_change_earlier_prefix(self):
        events = [
            attempt("first", "2026-01-02T12:00:00+03:00", 1000, delay=120),
            attempt("second", "2026-01-02T12:01:00+03:00", 100),
        ]
        before = execute_timeline(plan(events), include_prefix=True, retain_trace=True)
        changed = deepcopy(events)
        changed[0].update(response="timeout", response_delay=500, terminal="release")
        changed[1]["response"] = "cancel"
        after = execute_timeline(plan(changed), include_prefix=True, retain_trace=True)
        for left, right in zip(before["rows"], after["rows"]):
            np.testing.assert_equal(left["X"], right["X"])
            np.testing.assert_equal(left["X_prefix"], right["X_prefix"])
        future = deepcopy(events)
        future[1]["amount_minor"] = 10000000
        changed_amount = execute_timeline(plan(future), include_prefix=True)
        np.testing.assert_equal(before["rows"][0]["X_prefix"], changed_amount["rows"][0]["X_prefix"])

    def test_limit_release_is_journaled_at_core_boundary_before_future_candidate(self):
        events = [
            dict(kind="limit_increase", at="2026-01-02T12:00:00+03:00", limit_minor=10000000),
            attempt("check", "2026-01-02T17:00:00+03:00", 100, account="card"),
        ]
        result = execute_timeline(plan(events), include_prefix=False, retain_trace=True)
        releases = [e for e in result["history"] if e["kind"] == "credit_limit_released"]
        self.assertEqual(releases[-1]["at"], "2026-01-02T16:00:00+03:00")
        self.assertEqual(result["rows"][0]["features"]["credit_released_24h"], 9000000)

    def test_full_opaque_id_bijection_preserves_features_and_money(self):
        events = [
            dict(
                kind="funding",
                instruction_id="draw",
                at="2026-01-02T12:00:00+03:00",
                inflow_type="bank_credit",
                amount_minor=100000,
            ),
            attempt("first", "2026-01-02T12:01:00+03:00", 1000, delay=120),
            attempt("second", "2026-01-02T12:02:00+03:00", 100),
        ]
        original_plan = plan(events)
        original_plan["initial_known_recipients"] = ["previous-recipient"]
        before = execute_timeline(original_plan, retain_trace=True)
        mapping = {
            "owner": "opaque-owner",
            "cash": "opaque-owner-wallet",
            "card": "opaque-owner-facility",
            "draw": "opaque-a",
            "first": "opaque-b",
            "second": "opaque-c",
            "recipient": "opaque-r",
            "previous-recipient": "opaque-known",
        }
        mapping.update({event["event_id"]: f"opaque-owner-e{i}" for i, event in enumerate(before["history"])})

        def rename(value):
            if isinstance(value, dict):
                return {rename(key): rename(item) for key, item in value.items()}
            if isinstance(value, list):
                return [rename(item) for item in value]
            return mapping.get(value, value) if isinstance(value, str) else value

        after = execute_timeline(rename(original_plan), retain_trace=True)
        self.assertEqual(rename(before["history"]), after["history"])
        self.assertEqual(rename(before["credit"]), after["credit"])
        self.assertEqual(before["money"], after["money"])
        for left, right in zip(before["rows"], after["rows"]):
            np.testing.assert_equal(left["X"], right["X"])
            np.testing.assert_equal(left["X_prefix"], right["X_prefix"])
            self.assertEqual(left["eligible"], right["eligible"])

    def test_missing_external_source_is_observed_missing_and_credit_origin_known(self):
        events = [
            dict(
                kind="funding",
                instruction_id="external",
                at="2026-01-02T12:00:00+03:00",
                inflow_type="salary",
                amount_minor=1000,
                source_missing=True,
            ),
            attempt("after", "2026-01-02T12:01:00+03:00", 100),
        ]
        result = execute_timeline(plan(events), retain_trace=True)
        inflow = next(event for event in result["history"] if event["kind"] == "cash_inflow")
        self.assertNotIn("inflow_type", inflow["payload"])
        self.assertEqual(result["rows"][0]["features"]["unknown_inflow_24h"], 1000)
        self.assertEqual(result["rows"][0]["features"]["salary_inflow_24h"], 0)
        events[0].update(inflow_type="bank_credit", source_missing=True)
        bank = execute_timeline(plan(events), retain_trace=True)
        observed = next(event for event in bank["history"] if event["kind"] == "cash_inflow")
        self.assertEqual(observed["payload"]["inflow_type"], "bank_credit")

    def test_declined_fraud_attempts_remain_detector_false_negatives(self):
        from scripts.phase4.event_policy_metrics import metrics

        events = [attempt(f"fraud-{i}", f"2026-01-02T12:0{i}:00+03:00", 100) for i in range(3)]
        result = execute_timeline(plan(events, cash=0), include_prefix=False)
        data = dict(
            y=np.ones(3, bool),
            eligible=np.asarray([row["eligible"] for row in result["rows"]]),
            owner=np.zeros(3, int),
            case=np.zeros(3, int),
            scenario=np.ones(3, int),
            response=np.zeros(3, int),
            delay=np.full(3, 40),
        )
        report = metrics(data, np.zeros(3, int), require_quality=False)
        self.assertEqual(report["fn"], 3)
        self.assertEqual(report["tp"], 0)
        self.assertEqual(report["recall"], 0)
