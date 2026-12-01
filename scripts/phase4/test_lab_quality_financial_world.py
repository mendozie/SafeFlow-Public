"""Contracts for the research-only financial request and ledger world."""

from copy import deepcopy

from scripts.phase4.lab_quality_financial_world import execute_public_ledger, financial_overlay


def _event(event_id, at, source, target, amount):
    return {
        "event_id": event_id, "occurred_at": at, "source_account_id": source,
        "target_account_id": target, "money": {"amount_minor": str(amount), "currency": "RUB"},
    }


def test_ledger_conserves_credits_and_transfers_and_keeps_declines():
    requests = [
        _event("one", "2026-01-02T00:00:00+00:00", "a", "b", 70),
        _event("two", "2026-01-03T00:00:00+00:00", "a", "b", 50),
        _event("three", "2026-01-04T00:00:00+00:00", "a", "b", 50),
    ]
    credits = [{"available_at": "2026-01-03T12:00:00+00:00", "target_account_id": "a", "amount_minor": 30}]
    state = execute_public_ledger(requests, {"a": 100, "b": 0}, credits, sponsor_balance_minor=1000)
    assert [row["prebalance_minor"] for row in state["rows"]] == [100, 30, 60]
    assert [row["funded"] for row in state["rows"]] == [True, False, True]
    assert [row["requested_amount_minor"] for row in state["rows"]] == [70, 50, 50]
    assert state["final_balances_minor"] == {"a": 10, "b": 120}
    assert state["sponsor_final_minor"] == 970
    assert state["initial_total_minor"] == state["final_total_minor"]


def test_public_ledger_ignores_truth_and_future_rows():
    first = _event("one", "2026-01-02T00:00:00+00:00", "a", "b", 40)
    later = _event("two", "2026-01-04T00:00:00+00:00", "a", "b", 50)
    credit = {"available_at": "2026-01-03T00:00:00+00:00", "target_account_id": "a", "amount_minor": 20}
    prefix = execute_public_ledger([first], {"a": 100, "b": 0}, [], sponsor_balance_minor=1000)
    full = execute_public_ledger([first, later], {"a": 100, "b": 0}, [credit], sponsor_balance_minor=1000)
    assert prefix["rows"][0] == full["rows"][0]
    changed = deepcopy(full["rows"])
    changed[0]["private_truth"] = True
    assert full["rows"][0] != changed[0]
    assert "private_truth" not in full["rows"][0]


def test_current_outcome_not_in_public_feature_row():
    event = _event("one", "2026-01-02T00:00:00+00:00", "a", "b", 101)
    row = execute_public_ledger([event], {"a": 100, "b": 0}, [], sponsor_balance_minor=1000)["rows"][0]
    assert row["funded"] is False
    assert row["features"]["fin_amount_to_prebalance"] == 1.01
    assert "funded" not in row["features"]


def test_same_goal_control_does_not_depend_on_current_truth():
    events = [
        _event("one", "2026-01-02T00:00:00+00:00", "a", "b", 10),
        _event("two", "2026-01-03T00:00:00+00:00", "a", "b", 10),
    ]
    world = {
        "start_at": "2026-01-01T00:00:00+00:00",
        "accounts": [{"account_id": "a", "client_id": "c"}, {"account_id": "b", "client_id": "d"}],
        "clients": [{"client_id": "c", "typical_amount_minor": 100},
                    {"client_id": "d", "typical_amount_minor": 100}],
    }
    case_ids = {"one": "case1", "two": "case2"}
    lawful = [{"event_id": "one", "scenario": "legitimate"},
              {"event_id": "two", "scenario": "legitimate"}]
    fraud = [{"event_id": "one", "scenario": "ato"},
             {"event_id": "two", "scenario": "social_engineering"}]
    mix = {key: {"routine": 1.0, "planned_major": 0.0, "liquidity": 0.0, "staged": 0.0}
           for key in ("legitimate", "ato", "social_engineering")}
    a = financial_overlay(events, lawful, case_ids, world, seed=7, goal_mixes=mix)
    b = financial_overlay(events, fraud, case_ids, world, seed=7, goal_mixes=mix)
    assert a["events"] == b["events"]
    assert a["ledger"]["rows"] == b["ledger"]["rows"]
    assert a["ledger"]["initial_total_minor"] == a["ledger"]["final_total_minor"]
