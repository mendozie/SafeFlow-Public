"""Research-only causal ledger for attempted payments in a hypothetical world.

The executor receives public requests and dated credits. It never receives
private actor, intent, or fraud truth. Declined attempts remain in the stream.
"""

import hashlib
import random
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

FINANCIAL_FEATURE_NAMES = (
    "fin_requested_amount_minor",
    "fin_prebalance_minor",
    "fin_amount_to_prebalance",
    "fin_prebalance_zero",
    "fin_prior_attempt_count_30d",
    "fin_prior_funded_spend_median_30d",
    "fin_amount_to_prior_spend_median_30d",
    "fin_prior_decline_count_30d",
    "fin_prior_credit_count_30d",
)


def _at(value):
    at = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return at


def execute_public_ledger(requests, initial_balances_minor, credits, *, sponsor_balance_minor):
    """Project only prepayment features, then settle or decline each attempt."""
    if not initial_balances_minor or any(type(v) is not int or v < 0 for v in initial_balances_minor.values()):
        raise ValueError("nonnegative integer initial balances required")
    if type(sponsor_balance_minor) is not int or sponsor_balance_minor < 0:
        raise ValueError("nonnegative integer sponsor balance required")
    balances = dict(initial_balances_minor)
    initial_total = sum(balances.values()) + sponsor_balance_minor
    pending = sorted(credits, key=lambda row: (_at(row["available_at"]), row["target_account_id"]))
    if any(c["target_account_id"] not in balances or type(c["amount_minor"]) is not int
           or c["amount_minor"] <= 0 for c in pending):
        raise ValueError("invalid dated credit")
    credit_cursor = 0
    history = defaultdict(list)
    credited = defaultdict(list)
    rows = []
    seen = set()
    prior_key = None
    for request in requests:
        at = _at(request["occurred_at"])
        event_id = request["event_id"]
        source, target = request["source_account_id"], request["target_account_id"]
        amount = int(request["money"]["amount_minor"])
        key = (at, str(event_id))
        if event_id in seen or (prior_key is not None and key <= prior_key):
            raise ValueError("requests must be uniquely ordered")
        if source == target or source not in balances or target not in balances or amount <= 0:
            raise ValueError("invalid public payment request")
        while credit_cursor < len(pending) and _at(pending[credit_cursor]["available_at"]) < at:
            credit = pending[credit_cursor]
            value = credit["amount_minor"]
            if sponsor_balance_minor < value:
                raise ValueError("sponsor cannot fund scheduled credit")
            sponsor_balance_minor -= value
            balances[credit["target_account_id"]] += value
            credited[credit["target_account_id"]].append((_at(credit["available_at"]), value))
            credit_cursor += 1
        prebalance = balances[source]
        cutoff = at - timedelta(days=30)
        past = [row for row in history[source] if cutoff <= row["at"] < at]
        past_funded = [row["amount"] for row in past if row["funded"]]
        spend_median = float(median(past_funded)) if past_funded else None
        features = {
            "fin_requested_amount_minor": float(amount),
            "fin_prebalance_minor": float(prebalance),
            "fin_amount_to_prebalance": amount / prebalance if prebalance else None,
            "fin_prebalance_zero": float(prebalance == 0),
            "fin_prior_attempt_count_30d": float(len(past)),
            "fin_prior_funded_spend_median_30d": spend_median,
            "fin_amount_to_prior_spend_median_30d": amount / spend_median if spend_median else None,
            "fin_prior_decline_count_30d": float(sum(not row["funded"] for row in past)),
            "fin_prior_credit_count_30d": float(sum(cutoff <= t < at for t, _ in credited[source])),
        }
        funded = amount <= prebalance
        rows.append({"event_id": event_id, "occurred_at": at.isoformat(),
                     "prebalance_minor": prebalance, "requested_amount_minor": amount,
                     "funded": funded, "features": features})
        history[source].append({"at": at, "amount": amount, "funded": funded})
        if funded:
            balances[source] -= amount
            balances[target] += amount
        prior_key = key
        seen.add(event_id)
    final_total = sum(balances.values()) + sponsor_balance_minor
    if final_total != initial_total:
        raise AssertionError("ledger conservation failed")
    return {"rows": rows, "final_balances_minor": balances,
            "sponsor_final_minor": sponsor_balance_minor,
            "initial_total_minor": initial_total, "final_total_minor": final_total,
            "applied_credits": credit_cursor, "remaining_credits": len(pending) - credit_cursor}


def _rng(seed, *parts):
    value = ":".join(map(str, (seed, *parts))).encode("utf-8")
    return random.Random(int.from_bytes(hashlib.sha256(value).digest()[:8], "big"))


def _choose_goal(rng, weights):
    if set(weights) != {"routine", "planned_major", "liquidity", "staged"}:
        raise ValueError("all public goal types require explicit weights")
    if any(value < 0 for value in weights.values()) or abs(sum(weights.values()) - 1.0) > 1e-9:
        raise ValueError("invalid goal mixture")
    draw = rng.random()
    for goal, probability in weights.items():
        draw -= probability
        if draw < 0:
            return goal
    return next(reversed(weights))


def _case_amounts(rng, goal, typical, prebalance, size):
    if goal == "routine":
        return [max(1, round(typical * rng.uniform(0.25, 2.5))) for _ in range(size)]
    if goal == "staged":
        return [max(1, round(typical * rng.uniform(0.6, 1.8))) for _ in range(size)]
    if goal == "planned_major":
        total = max(typical * rng.uniform(4, 12), prebalance * rng.uniform(0.12, 0.65))
    elif goal == "liquidity":
        total = max(typical * rng.uniform(3, 8), prebalance * rng.uniform(0.42, 0.92))
    else:
        raise ValueError("unknown public financial goal")
    weights = [rng.uniform(0.5, 1.5) for _ in range(size)]
    return [max(1, round(total * weight / sum(weights))) for weight in weights]


def financial_overlay(events, truth, case_ids, world, *, seed, goal_mixes,
                      initial_typical_multiplier=500, weekly_credit_typical_multiplier=150):
    """Agents choose public requests from overlapping goals; public ledger executes them.

    Private scenario affects only the predeclared goal mix. No scenario or
    future credit enters the public executor or the numerical feature rows.
    """
    ids = [event["event_id"] for event in events]
    if len(set(ids)) != len(ids) or [row["event_id"] for row in truth] != ids or set(case_ids) != set(ids):
        raise ValueError("whole-case public events and private truth must align")
    if type(initial_typical_multiplier) is not int or initial_typical_multiplier <= 0:
        raise ValueError("positive initial balance multiplier required")
    if type(weekly_credit_typical_multiplier) is not int or weekly_credit_typical_multiplier <= 0:
        raise ValueError("positive weekly credit multiplier required")
    clients = {row["client_id"]: row for row in world["clients"]}
    accounts = {row["account_id"]: row for row in world["accounts"]}
    if len(accounts) != len(world["accounts"]):
        raise ValueError("duplicate world account")
    typical = {aid: int(clients[row["client_id"]]["typical_amount_minor"])
               for aid, row in accounts.items()}
    initial = {aid: amount * initial_typical_multiplier for aid, amount in typical.items()}
    sources = {row["source_account_id"] for row in events}
    if not sources <= set(accounts):
        raise ValueError("unknown source account")
    start = _at(world["start_at"])
    last = max((_at(row["occurred_at"]) for row in events), default=start)
    credits = []
    for source in sorted(sources):
        week = 1
        while start + timedelta(days=7 * week) < last:
            at = start + timedelta(days=7 * week)
            amount = max(1, round(typical[source] * weekly_credit_typical_multiplier
                                  * _rng(seed, "credit", source, week).uniform(0.65, 1.35)))
            credits.append({"available_at": at.isoformat(), "target_account_id": source,
                            "amount_minor": amount})
            week += 1
    credits.sort(key=lambda row: (row["available_at"], row["target_account_id"]))
    sponsor_initial = sum(row["amount_minor"] for row in credits)
    scenario_by_case = {}
    members = defaultdict(list)
    for event, label in zip(events, truth, strict=True):
        case_id = case_ids[event["event_id"]]
        if case_id in scenario_by_case and scenario_by_case[case_id] != label["scenario"]:
            raise ValueError("mixed private scenario inside case")
        scenario_by_case[case_id] = label["scenario"]
        members[case_id].append(event["event_id"])
    if set(scenario_by_case.values()) - set(goal_mixes):
        raise ValueError("goal mixture missing a private scenario")
    # The planner observes the current balance and public source profile.
    # It creates requests; the separate public executor replays them below.
    balances = dict(initial)
    credit_cursor = 0
    requests = []
    plans = {}
    audit = []
    planner_prebalances = []
    prior_at = None
    for event in events:
        at = _at(event["occurred_at"])
        if prior_at is not None and at < prior_at:
            raise ValueError("events must be chronological")
        while credit_cursor < len(credits) and _at(credits[credit_cursor]["available_at"]) < at:
            credit = credits[credit_cursor]
            balances[credit["target_account_id"]] += credit["amount_minor"]
            credit_cursor += 1
        source, target = event["source_account_id"], event["target_account_id"]
        case_id = case_ids[event["event_id"]]
        if case_id not in plans:
            rng = _rng(seed, "goal", case_id)
            goal = _choose_goal(rng, goal_mixes[scenario_by_case[case_id]])
            amounts = _case_amounts(rng, goal, typical[source], balances[source], len(members[case_id]))
            plans[case_id] = dict(zip(members[case_id], amounts, strict=True))
            audit.append({"case_id": case_id, "scenario": scenario_by_case[case_id],
                          "goal": goal, "source_prebalance_minor": balances[source],
                          "requested_total_minor": sum(amounts)})
        amount = plans[case_id][event["event_id"]]
        request = {**event, "money": {"currency": "RUB", "amount_minor": str(amount)}}
        requests.append(request)
        planner_prebalances.append(balances[source])
        if amount <= balances[source]:
            balances[source] -= amount
            balances[target] += amount
        prior_at = at
    ledger = execute_public_ledger(requests, initial, credits, sponsor_balance_minor=sponsor_initial)
    if planner_prebalances != [row["prebalance_minor"] for row in ledger["rows"]]:
        raise AssertionError("agent-planning balances diverged from actor-blind public executor")
    return {"events": requests, "ledger": ledger, "credits": credits,
            "initial_balances_minor": initial, "sponsor_initial_minor": sponsor_initial,
            "private_goal_audit": audit}
