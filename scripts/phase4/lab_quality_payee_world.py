"""Hypothetical passive bank payee-check generation over existing payment plans."""

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from scripts.phase4.lab_quality_payee_check import assess_payee_name


def _time(value):
    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("payee world requires valid timestamps") from exc
    if at.utcoffset() is None:
        raise ValueError("payee world requires timezone-aware timestamps")
    return at


def _id(value):
    if not isinstance(value, str) or not value:
        raise ValueError("payee world requires nonempty string identities")
    return value


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _draw(seed, label, identity):
    return int(_digest(f"payee-world.v1:{seed}:{label}:{identity}")[:16], 16) / 2**64


def _registered_name(client_id):
    """One synthetic bank-registry naming rule for every receiving client."""
    return f"Account holder {_digest('registered-name.v1:' + client_id)[:16]}"


def make_payee_world(
    events,
    case_ids,
    case_plans,
    world,
    *,
    seed,
    ordinary_no_match,
    manipulated_no_match,
    close_probability,
    service_coverage,
    response_delay_seconds,
):
    """Return one passive prepayment check per case and a private audit.

    Only the upstream instruction draw depends on owner_intent. The name
    assessor receives entered/registered strings and service availability,
    never truth, actor control, scenario or receiver operator role. Checks
    contain no names, private intent, or postcheck payer behavior.
    """
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("payee-world seed must be a nonnegative integer")
    probabilities = (ordinary_no_match, manipulated_no_match, close_probability, service_coverage)
    if any(
        isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
        for value in probabilities
    ):
        raise ValueError("payee-world probabilities must be finite numbers")
    if not (
        0 < ordinary_no_match < manipulated_no_match < 1 and 0 <= close_probability < 1 and 0 <= service_coverage <= 1
    ):
        raise ValueError("payee-world probabilities require overlapping ordinary and manipulated cases")
    if (
        not isinstance(response_delay_seconds, int)
        or isinstance(response_delay_seconds, bool)
        or response_delay_seconds < 0
    ):
        raise ValueError("payee-world response delay must be a nonnegative integer")

    accounts = {}
    for account in world["accounts"]:
        aid, client = _id(account["account_id"]), _id(account["client_id"])
        if aid in accounts:
            raise ValueError("duplicate account identity")
        accounts[aid] = client

    events_by_id = {}
    for event in events:
        eid = _id(event["event_id"])
        if eid in events_by_id:
            raise ValueError("duplicate payment event identity")
        events_by_id[eid] = event
    if set(case_ids) != set(events_by_id):
        raise ValueError("case membership and events differ")

    plans = []
    seen_cases = set()
    planned_events = set()
    for private in case_plans:
        public = private["public"]
        case = _id(public["case_id"])
        if case in seen_cases:
            raise ValueError("duplicate case identity")
        seen_cases.add(case)
        source, target = _id(public["source_account_id"]), _id(public["target_account_id"])
        if source not in accounts or target not in accounts:
            raise ValueError("payee plan references an unknown account")
        intent = private["owner_intent"]
        if intent not in ("genuine", "manipulated"):
            raise ValueError("unknown private owner intent")
        payments = public["payments"]
        if not payments:
            raise ValueError("payee case requires a payment")
        first = min(_time(item["occurred_at"]) for item in payments)
        for item in payments:
            eid = _id(item["event_id"])
            if eid in planned_events or eid not in events_by_id or case_ids[eid] != case:
                raise ValueError("payee plan and event membership differ")
            planned_events.add(eid)
            event = events_by_id[eid]
            if (
                event["source_account_id"] != source
                or event["target_account_id"] != target
                or _time(event["occurred_at"]) != _time(item["occurred_at"])
            ):
                raise ValueError("payee plan changed a frozen payment")
        beneficiary = [action for action in public["actions"] if action["kind"] == "beneficiary_registration"]
        if len(beneficiary) != 1 or beneficiary[0]["subject_id"] != target:
            raise ValueError("payee case requires one matching beneficiary action")
        checked = _time(beneficiary[0]["occurred_at"])
        available = checked + timedelta(seconds=response_delay_seconds)
        if not checked < first or not available < first:
            raise ValueError("payee check must be available before the first payment")
        plans.append((first, case, source, target, intent, checked, available))
    if planned_events != set(events_by_id):
        raise ValueError("payee plans do not cover all events")

    checks = []
    evidence = []
    counts = defaultdict(Counter)
    for _, case, source, target, intent, checked, available in sorted(plans):
        registered_name = _registered_name(accounts[target])
        false_claim = _draw(seed, "instruction-false-claim", case) < (
            manipulated_no_match if intent == "manipulated" else ordinary_no_match
        )
        close_claim = not false_claim and _draw(seed, "instruction-single-typo", case) < close_probability
        if false_claim:
            entered_name = f"Claimed counterparty {_digest('false-claim.v1:' + case)[:16]}"
            instruction_kind = "false_claim"
        elif close_claim:
            entered_name = registered_name[:-1] + ("0" if registered_name[-1] != "0" else "1")
            instruction_kind = "single_typo"
        else:
            entered_name = registered_name
            instruction_kind = "registered_name"
        service_available = _draw(seed, "service-coverage", target) < service_coverage
        status = assess_payee_name(entered_name, registered_name, service_available)
        check_id = str(uuid5(NAMESPACE_URL, f"payee-world.v1:{seed}:{case}"))
        checks.append(
            {
                "check_id": check_id,
                "source_account_id": source,
                "target_account_id": target,
                "checked_at": checked.isoformat(),
                "available_at": available.isoformat(),
                "status": status,
                "name_edited_since_previous": False,
            }
        )
        evidence.append(
            {
                "case_id": case,
                "check_id": check_id,
                "instruction_name_sha256": _digest(entered_name),
                "registered_name_sha256": _digest(registered_name),
                "instruction_kind": instruction_kind,
            }
        )
        counts[intent][status] += 1
    audit = {
        "hypothetical": True,
        "mechanism": "passive synthetic payer instruction followed by a bank name check; no payer response or payment change",
        "registered_name_rule": "Account holder plus first 16 hex digits of SHA-256 of registered-name.v1:client_id",
        "service_rule": "one deterministic seed/account_id draw for every target account",
        "instruction_rule": "case-level false-claim draw by upstream owner_intent; otherwise one common typo draw or exact registered name",
        "assessor": "assess_payee_name(entered_name, registered_name, service_available)",
        "timing_rule": "beneficiary_registration occurred_at plus fixed response delay; strictly before first payment",
        "owner_intent_used_upstream_only": True,
        "actor_control_and_truth_unused": True,
        "seed": seed,
        "ordinary_no_match": ordinary_no_match,
        "manipulated_no_match": manipulated_no_match,
        "close_probability": close_probability,
        "service_coverage": service_coverage,
        "response_delay_seconds": response_delay_seconds,
        "by_owner_intent": {name: dict(counts[name]) for name in ("genuine", "manipulated")},
        "name_exchange_evidence": evidence,
        "public_checks_sha256": _digest(json.dumps(checks, sort_keys=True, separators=(",", ":"))),
    }
    return checks, audit
