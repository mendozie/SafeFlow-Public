"""Research-only recipient settlement and causal prior-flow projection.

The planner represents hypothetical receiver behavior. The public executor
receives only dated payment and outward-transfer instructions; it never reads
recipient roles, fraud truth, case membership, or future payment outcomes.
"""

import hashlib
import random
from collections import defaultdict
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

FLOW_FEATURE_NAMES = (
    "recipient_settled_in_count_30d",
    "recipient_settled_in_sum_30d_minor",
    "recipient_settled_out_count_30d",
    "recipient_settled_out_sum_30d_minor",
    "recipient_settled_out_count_6h",
    "recipient_settled_out_count_24h",
    "recipient_out_to_in_ratio_30d",
    "recipient_seconds_since_last_out",
    "recipient_out_distinct_destinations_30d",
)


def plan_recipient_outflows(events, recipient_traces, policy_by_kind, *, seed, sink_count_per_operator):
    """Plan possible outward transfers from each pool-account receipt.

    A possible transfer is executed only if its source receipt later settles.
    The random draw and sink namespace omit private kind, so equal policies
    produce identical public instructions under a kind permutation.
    """
    if type(seed) is not int or type(sink_count_per_operator) is not int or sink_count_per_operator < 1:
        raise ValueError("integer seed and positive sink count required")
    for kind, policy in policy_by_kind.items():
        if not 0 <= policy["fast_probability"] <= 1:
            raise ValueError(f"invalid fast probability: {kind}")
        for key in ("fast_delay_hours", "slow_delay_hours"):
            low, high = policy[key]
            if not 0.5 <= low <= high:
                raise ValueError(f"invalid delay range: {kind}:{key}")
        low, high = policy["outflow_fraction"]
        if not 0 < low <= high <= 1:
            raise ValueError(f"invalid outflow fraction: {kind}")
    event_by_id = {row["event_id"]: row for row in events}
    if len(event_by_id) != len(events):
        raise ValueError("duplicate public payment identity")
    event_owner = {}
    account_owner = {}
    for trace in recipient_traces:
        target = trace["target_account_id"]
        owner = (trace["operator_id"], trace["analogous_kind"])
        if target in account_owner and account_owner[target] != owner:
            raise ValueError("recipient account has conflicting private operator")
        account_owner[target] = owner
        for event_id in trace["event_ids"]:
            if event_id in event_owner or event_id not in event_by_id:
                raise ValueError("duplicate or unknown traced payment")
            if event_by_id[event_id]["target_account_id"] != target:
                raise ValueError("trace recipient differs from public payment")
            event_owner[event_id] = owner
    if set(event_owner) != set(event_by_id):
        raise ValueError("whole public stream needs recipient traces")
    result = []
    for event in events:
        operator, kind = event_owner[event["event_id"]]
        if operator is None:
            if kind != "peer":
                raise ValueError("pool recipient lacks operator")
            continue
        if kind not in policy_by_kind:
            raise ValueError(f"missing receiver policy: {kind}")
        rng = random.Random(int.from_bytes(hashlib.sha256(
            f"{seed}:{event['event_id']}".encode("utf-8")
        ).digest()[:8], "big"))
        fast_draw, delay_draw, fraction_draw, sink_draw = (rng.random() for _ in range(4))
        policy = policy_by_kind[kind]
        delay_low, delay_high = policy[
            "fast_delay_hours" if fast_draw < policy["fast_probability"] else "slow_delay_hours"
        ]
        delay_hours = delay_low + delay_draw * (delay_high - delay_low)
        frac_low, frac_high = policy["outflow_fraction"]
        fraction = frac_low + fraction_draw * (frac_high - frac_low)
        amount = int(event["money"]["amount_minor"])
        if amount <= 0:
            raise ValueError("positive receipt amount required")
        sink_index = min(int(sink_draw * sink_count_per_operator), sink_count_per_operator - 1)
        sink = str(uuid5(NAMESPACE_URL, f"safeflow:recipient-flow:{seed}:{operator}:{sink_index}"))
        result.append({
            "outflow_id": f"flow:{event['event_id']}",
            "due_at": (_at(event["occurred_at"]) + timedelta(hours=delay_hours)).isoformat(),
            "origin_event_id": event["event_id"],
            "source_account_id": event["target_account_id"],
            "target_account_id": sink,
            "amount_minor": max(1, min(amount, round(amount * fraction))),
        })
    return result


def _at(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone required")
    return parsed


def _features(target, at, incoming, outgoing):
    cutoff = at - timedelta(days=30)
    in_month = [(when, amount, peer) for when, amount, peer in incoming[target]
                if cutoff <= when < at]
    out_month = [(when, amount, peer) for when, amount, peer in outgoing[target]
                 if cutoff <= when < at]
    six_hours = at - timedelta(hours=6)
    day = at - timedelta(days=1)
    sum_in = sum(amount for _, amount, _ in in_month)
    sum_out = sum(amount for _, amount, _ in out_month)
    return {
        "recipient_settled_in_count_30d": float(len(in_month)),
        "recipient_settled_in_sum_30d_minor": float(sum_in),
        "recipient_settled_out_count_30d": float(len(out_month)),
        "recipient_settled_out_sum_30d_minor": float(sum_out),
        "recipient_settled_out_count_6h": float(sum(when >= six_hours for when, _, _ in out_month)),
        "recipient_settled_out_count_24h": float(sum(when >= day for when, _, _ in out_month)),
        "recipient_out_to_in_ratio_30d": float(sum_out / sum_in) if sum_in else None,
        "recipient_seconds_since_last_out": float((at - out_month[-1][0]).total_seconds())
        if out_month else None,
        "recipient_out_distinct_destinations_30d": float(len({peer for _, _, peer in out_month})),
    }


def project_public_recipient_flow(events, initial_balances_minor, credits, scheduled_outflows,
                                  *, sponsor_balance_minor):
    """Score prepayment receiver history, then settle the current request.

    Credits and outward postings at the exact decision timestamp are excluded.
    Outward instructions are public requests linked to an earlier payment ID;
    a declined origin cannot create an outward posting.
    """
    if not initial_balances_minor or any(type(v) is not int or v < 0 for v in initial_balances_minor.values()):
        raise ValueError("nonnegative integer opening balances required")
    if type(sponsor_balance_minor) is not int or sponsor_balance_minor < 0:
        raise ValueError("nonnegative integer sponsor balance required")
    balances = dict(initial_balances_minor)
    sources = {event["source_account_id"] for event in events}
    event_by_id = {event["event_id"]: event for event in events}
    if len(event_by_id) != len(events):
        raise ValueError("duplicate event id")
    previous_time = None
    for event in events:
        at = _at(event["occurred_at"])
        if previous_time is not None and at < previous_time:
            raise ValueError("events must be chronological")
        previous_time = at
        amount = int(event["money"]["amount_minor"])
        if (event["source_account_id"] == event["target_account_id"]
                or event["source_account_id"] not in balances
                or event["target_account_id"] not in balances or amount <= 0):
            raise ValueError("invalid public payment request")
    schedule = sorted(scheduled_outflows, key=lambda row: (_at(row["due_at"]), row["outflow_id"]))
    if len({row["outflow_id"] for row in schedule}) != len(schedule):
        raise ValueError("duplicate outward instruction")
    for transfer in schedule:
        origin = event_by_id.get(transfer["origin_event_id"])
        if origin is None or transfer["source_account_id"] != origin["target_account_id"]:
            raise ValueError("outward transfer lacks public receiving origin")
        if _at(transfer["due_at"]) <= _at(origin["occurred_at"]):
            raise ValueError("outward transfer cannot precede source receipt")
        amount = transfer["amount_minor"]
        if (type(amount) is not int or amount <= 0
                or amount > int(origin["money"]["amount_minor"])):
            raise ValueError("invalid outward amount")
        if transfer["target_account_id"] in sources or transfer["target_account_id"] in initial_balances_minor:
            raise ValueError("outward sink must be fresh and cannot feed source accounts")
        balances.setdefault(transfer["target_account_id"], 0)
    dated_credits = sorted(credits, key=lambda row: (_at(row["available_at"]), row["target_account_id"]))
    for credit in dated_credits:
        if (credit["target_account_id"] not in balances or type(credit["amount_minor"]) is not int
                or credit["amount_minor"] <= 0):
            raise ValueError("invalid credit")
    opening_total = sum(balances.values()) + sponsor_balance_minor
    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    funded_by_event = {}
    rows = []
    outflow_results = []
    credit_cursor = outflow_cursor = 0
    for event in events:
        at = _at(event["occurred_at"])
        while True:
            credit_at = (_at(dated_credits[credit_cursor]["available_at"])
                         if credit_cursor < len(dated_credits) else None)
            outward_at = (_at(schedule[outflow_cursor]["due_at"])
                          if outflow_cursor < len(schedule) else None)
            if (credit_at is None or credit_at >= at) and (outward_at is None or outward_at > at):
                break
            # At one timestamp the outward request cannot use an equally timed
            # credit whose ordering is not independently observable.
            if outward_at is not None and outward_at <= at and (credit_at is None or outward_at <= credit_at):
                transfer = schedule[outflow_cursor]
                origin_funded = funded_by_event.get(transfer["origin_event_id"])
                if origin_funded is None:
                    raise ValueError("outflow source event was not yet processed")
                source = transfer["source_account_id"]
                target = transfer["target_account_id"]
                amount = transfer["amount_minor"]
                if not origin_funded:
                    status = "origin_declined"
                elif balances[source] < amount:
                    status = "insufficient_funds"
                else:
                    status = "settled"
                    balances[source] -= amount
                    balances[target] += amount
                    outgoing[source].append((outward_at, amount, target))
                    incoming[target].append((outward_at, amount, source))
                outflow_results.append({"outflow_id": transfer["outflow_id"], "status": status})
                outflow_cursor += 1
            else:
                credit = dated_credits[credit_cursor]
                amount = credit["amount_minor"]
                if sponsor_balance_minor < amount:
                    raise ValueError("sponsor cannot fund dated credit")
                sponsor_balance_minor -= amount
                balances[credit["target_account_id"]] += amount
                incoming[credit["target_account_id"]].append((credit_at, amount, "sponsor"))
                credit_cursor += 1
        source = event["source_account_id"]
        target = event["target_account_id"]
        amount = int(event["money"]["amount_minor"])
        prebalance = balances[source]
        row = {"event_id": event["event_id"], "occurred_at": at.isoformat(),
               "prebalance_minor": prebalance, "funded": amount <= prebalance,
               "features": _features(target, at, incoming, outgoing)}
        rows.append(row)
        funded_by_event[event["event_id"]] = row["funded"]
        if row["funded"]:
            balances[source] -= amount
            balances[target] += amount
            outgoing[source].append((at, amount, target))
            incoming[target].append((at, amount, source))
    for transfer in schedule[outflow_cursor:]:
        outflow_results.append({"outflow_id": transfer["outflow_id"], "status": "pending"})
    final_total = sum(balances.values()) + sponsor_balance_minor
    if final_total != opening_total or any(value < 0 for value in balances.values()):
        raise AssertionError("ledger conservation or balance violated")
    return {
        "rows": rows,
        "outflows": outflow_results,
        "final_balances_minor": balances,
        "initial_total_minor": opening_total,
        "final_total_minor": final_total,
        "sponsor_final_minor": sponsor_balance_minor,
        "applied_credits": credit_cursor,
        "remaining_credits": len(dated_credits) - credit_cursor,
    }
