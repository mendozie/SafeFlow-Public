"""Behavioral checks for causal, actor-blind recipient flow projection."""

from datetime import datetime, timedelta, timezone

import pytest

from scripts.phase4.lab_quality_recipient_flow import (
    FLOW_FEATURE_NAMES,
    plan_recipient_outflows,
    project_public_recipient_flow,
)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def payment(name, minute, source, target, amount):
    return {
        "event_id": name,
        "occurred_at": (T0 + timedelta(minutes=minute)).isoformat(),
        "source_account_id": source,
        "target_account_id": target,
        "money": {"currency": "RUB", "amount_minor": str(amount)},
    }


def outflow(name, minute, source_event, source, target, amount):
    return {
        "outflow_id": name,
        "due_at": (T0 + timedelta(minutes=minute)).isoformat(),
        "origin_event_id": source_event,
        "source_account_id": source,
        "target_account_id": target,
        "amount_minor": amount,
    }


def test_prior_settled_recipient_flow_excludes_current_and_future_postings():
    events = [
        payment("first", 0, "A", "B", 50),
        payment("second", 0, "A", "B", 20),
        payment("third", 30, "A", "B", 10),
        payment("fourth", 120, "A", "B", 10),
    ]
    scheduled = [outflow("cashout", 60, "first", "B", "sink", 40)]
    result = project_public_recipient_flow(
        events, {"A": 100, "B": 0}, [], scheduled, sponsor_balance_minor=0
    )
    assert len(FLOW_FEATURE_NAMES) == 9
    first, second, third, fourth = result["rows"]
    assert first["features"]["recipient_settled_in_count_30d"] == 0
    assert second["features"]["recipient_settled_in_count_30d"] == 0
    assert third["features"]["recipient_settled_in_count_30d"] == 2
    assert third["features"]["recipient_settled_out_count_30d"] == 0
    assert fourth["features"]["recipient_settled_in_sum_30d_minor"] == 80
    assert fourth["features"]["recipient_settled_out_sum_30d_minor"] == 40
    assert fourth["features"]["recipient_out_to_in_ratio_30d"] == 0.5
    assert result["final_balances_minor"] == {"A": 10, "B": 50, "sink": 40}
    assert result["initial_total_minor"] == result["final_total_minor"] == 100
    assert result["outflows"][0]["status"] == "settled"


def test_declined_receipt_cannot_trigger_cashout_or_negative_balance():
    events = [payment("declined", 0, "A", "B", 10), payment("later", 120, "C", "B", 5)]
    scheduled = [outflow("phantom", 60, "declined", "B", "sink", 8)]
    result = project_public_recipient_flow(
        events, {"A": 0, "B": 0, "C": 5}, [], scheduled, sponsor_balance_minor=0
    )
    assert result["rows"][0]["funded"] is False
    assert result["rows"][1]["features"]["recipient_settled_in_count_30d"] == 0
    assert result["outflows"][0]["status"] == "origin_declined"
    assert result["final_balances_minor"] == {"A": 0, "B": 5, "C": 0, "sink": 0}


def test_later_credit_cannot_retroactively_fund_earlier_outflow():
    events = [payment("first", 0, "A", "B", 10), payment("ordinary_spend", 30, "B", "C", 8),
              payment("later", 120, "A", "B", 1)]
    scheduled = [outflow("too_large", 60, "first", "B", "sink", 8)]
    # The later credit is a public incoming posting, but it arrives after the
    # scheduled outward instruction and cannot rescue that instruction.
    credits = [{"available_at": (T0 + timedelta(minutes=90)).isoformat(),
                "target_account_id": "B", "amount_minor": 10}]
    result = project_public_recipient_flow(events, {"A": 20, "B": 0, "C": 0}, credits, scheduled,
                                           sponsor_balance_minor=10)
    assert result["outflows"][0]["status"] == "insufficient_funds"
    assert result["final_balances_minor"]["sink"] == 0


def test_equal_time_payment_cannot_retroactively_fund_due_outflow():
    events = [payment("first", 0, "A", "B", 10), payment("ordinary_spend", 30, "B", "C", 8),
              payment("same_time_receipt", 60, "A", "B", 10),
              payment("later", 120, "A", "B", 1)]
    scheduled = [outflow("due_now", 60, "first", "B", "sink", 8)]
    result = project_public_recipient_flow(
        events, {"A": 30, "B": 0, "C": 0}, [], scheduled, sponsor_balance_minor=0,
    )
    assert result["outflows"][0]["status"] == "insufficient_funds"
    assert result["rows"][2]["features"]["recipient_settled_out_count_30d"] == 1
    assert result["final_balances_minor"]["sink"] == 0


def test_future_append_cannot_change_public_prefix():
    prefix = [payment("first", 0, "A", "B", 50), payment("second", 20, "A", "B", 5)]
    cashouts = [outflow("cashout", 60, "first", "B", "sink", 40)]
    before = project_public_recipient_flow(prefix, {"A": 100, "B": 0}, [], cashouts, sponsor_balance_minor=0)
    after = project_public_recipient_flow(
        [*prefix, payment("future", 120, "A", "B", 5)],
        {"A": 100, "B": 0}, [], cashouts, sponsor_balance_minor=0,
    )
    assert before["rows"] == after["rows"][:2]


def test_matched_policy_is_invariant_to_private_recipient_kind():
    events = [payment("first", 0, "A", "B", 50)]
    policy = {"fast_probability": 1.0, "fast_delay_hours": [0.5, 4],
              "slow_delay_hours": [8, 72], "outflow_fraction": [0.45, 0.90]}
    traces = [{"event_ids": ["first"], "analogous_kind": "attacker",
               "operator_id": "operator", "target_account_id": "B"}]
    original = plan_recipient_outflows(events, traces, {"attacker": policy, "merchant": policy},
                                        seed=4007, sink_count_per_operator=3)
    changed = plan_recipient_outflows(
        events, [{**traces[0], "analogous_kind": "merchant"}],
        {"attacker": policy, "merchant": policy}, seed=4007, sink_count_per_operator=3,
    )
    assert original == changed
    assert datetime.fromisoformat(original[0]["due_at"]) >= T0 + timedelta(minutes=30)


def test_public_executor_rejects_future_or_unrelated_outflow_source():
    event = payment("first", 0, "A", "B", 50)
    with pytest.raises(ValueError):
        project_public_recipient_flow([event], {"A": 100, "B": 0}, [],
                                      [outflow("bad", 0, "first", "B", "sink", 40)],
                                      sponsor_balance_minor=0)
    with pytest.raises(ValueError):
        project_public_recipient_flow([event], {"A": 100, "B": 0}, [],
                                      [outflow("bad", 60, "first", "A", "sink", 40)],
                                      sponsor_balance_minor=0)
