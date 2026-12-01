"""Hypothetical prepayment name check and delayed recipient reports.

Private case truth drives later reports in the synthetic world, never the
current payment's features. Name outcomes arise from the payer's entered name
and the recipient's registered name; actor type changes input behavior, with
large overlap between lawful and attacker distributions.
"""

import hashlib
import random
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

SIGNAL_NAMES = (
    "cop_match", "cop_close", "cop_no_match", "cop_unavailable",
    "recipient_prior_reports", "recipient_reports_unknown",
)

# Scenario assumptions, not empirical match frequencies. Entries describe
# name entry behavior: registered name, related trading/alias name, other name.
ENTRY_BEHAVIOR = {
    "peer": (0.84, 0.10, 0.06),
    "merchant": (0.70, 0.20, 0.10),
    "aggregator": (0.58, 0.25, 0.17),
    "fundraiser": (0.62, 0.23, 0.15),
    "attacker": (0.72, 0.13, 0.15),
}


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _rng(seed, *parts):
    encoded = ":".join(map(str, (seed, *parts))).encode()
    return random.Random(int.from_bytes(hashlib.sha256(encoded).digest()[:8], "big"))


def signal_rows(
    events, truth, traces, *, seed, cop_coverage=0.80, report_coverage=0.80,
    fraud_report_probability=0.60, lawful_report_probability=0.003,
    minimum_report_delay_hours=24, maximum_report_delay_hours=168,
    entry_behavior=None,
):
    """Return aligned public observations and a private generation audit."""
    if not (0 <= cop_coverage <= 1 and 0 <= report_coverage <= 1
            and 0 <= fraud_report_probability <= 1 and 0 <= lawful_report_probability <= 1):
        raise ValueError("probabilities must lie within [0, 1]")
    if minimum_report_delay_hours < 24 or maximum_report_delay_hours < minimum_report_delay_hours:
        raise ValueError("reports require at least one day of latency")
    behavior = ENTRY_BEHAVIOR if entry_behavior is None else entry_behavior
    for kind, weights in behavior.items():
        if len(weights) != 3 or min(weights) < 0 or abs(sum(weights) - 1) > 1e-9:
            raise ValueError(f"invalid name entry behavior for {kind}")
    if len(events) != len(truth) or [e["event_id"] for e in events] != [t["event_id"] for t in truth]:
        raise ValueError("events and private truth must align")
    event_by_id = {e["event_id"]: e for e in events}
    truth_by_id = {t["event_id"]: t for t in truth}
    if len(event_by_id) != len(events):
        raise ValueError("duplicate event identity")
    case_by_event = {}
    cases = []
    for trace in traces:
        case_id = trace["case_id"]
        ids = trace["event_ids"]
        if not ids or trace["analogous_kind"] not in behavior:
            raise ValueError("invalid recipient case trace")
        if any(eid not in event_by_id or eid in case_by_event for eid in ids):
            raise ValueError("missing or duplicated traced event")
        if len({event_by_id[eid]["target_account_id"] for eid in ids}) != 1:
            raise ValueError("one recipient per case required")
        fraud_values = {truth_by_id[eid]["is_fraud"] for eid in ids}
        if len(fraud_values) != 1:
            raise ValueError("mixed case truth")
        for eid in ids:
            case_by_event[eid] = case_id
        cases.append({"case_id": case_id, "event_ids": ids,
                      "recipient": event_by_id[ids[0]]["target_account_id"],
                      "kind": trace["analogous_kind"], "is_fraud": fraud_values.pop(),
                      "last_at": max(_time(event_by_id[eid]["occurred_at"]) for eid in ids)})
    if len(case_by_event) != len(events):
        raise ValueError("every event needs one whole-case trace")

    cop_by_case = {}
    name_audit = []
    for case in cases:
        target, case_id = case["recipient"], case["case_id"]
        registered = f"registered:{target}"
        alias = f"alias:{target}"
        wrong = f"unrelated:{case_id}"
        covered = _rng(seed, "cop-coverage", target).random() < cop_coverage
        roll = _rng(seed, "name-entry", case_id).random()
        exact, close, _ = behavior[case["kind"]]
        entered = registered if roll < exact else alias if roll < exact + close else wrong
        outcome = "unavailable" if not covered else (
            "match" if entered == registered else "close" if entered == alias else "no_match"
        )
        cop_by_case[case_id] = outcome
        name_audit.append({"case_id": case_id, "recipient": target,
                           "registered": registered, "entered": entered,
                           "outcome": outcome, "recipient_kind": case["kind"]})

    reports_by_recipient = defaultdict(list)
    reports = []
    for case in cases:
        target, case_id = case["recipient"], case["case_id"]
        if _rng(seed, "report-coverage", target).random() >= report_coverage:
            continue
        probability = fraud_report_probability if case["is_fraud"] else lawful_report_probability
        if _rng(seed, "report-decision", case_id).random() >= probability:
            continue
        delay = _rng(seed, "report-delay", case_id).uniform(
            minimum_report_delay_hours, maximum_report_delay_hours
        )
        available = case["last_at"] + timedelta(hours=delay)
        report = {"recipient": target, "source_case_id": case_id,
                  "source_case_last_at": case["last_at"].isoformat(),
                  "available_at": available.isoformat(),
                  "reported_fraud_case": bool(case["is_fraud"])}
        reports.append(report)
        reports_by_recipient[target].append((available, case_id))
    for values in reports_by_recipient.values():
        values.sort()

    rows = []
    for event in events:
        target, at = event["target_account_id"], _time(event["occurred_at"])
        case_id = case_by_event[event["event_id"]]
        outcome = cop_by_case[case_id]
        covered = _rng(seed, "report-coverage", target).random() < report_coverage
        prior = sum(available < at and source_case != case_id
                    for available, source_case in reports_by_recipient[target]) if covered else np.nan
        rows.append((float(outcome == "match"), float(outcome == "close"),
                     float(outcome == "no_match"), float(outcome == "unavailable"),
                     float(prior), float(not covered)))
    return np.asarray(rows, dtype=np.float64).reshape(-1, len(SIGNAL_NAMES)), {
        "name_exchange": name_audit, "reports": reports,
        "signal_names": SIGNAL_NAMES, "source": "synthetic scenario assumptions",
    }
