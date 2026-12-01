"""Prepayment transaction-confirmation observations for research."""

import hashlib
import hmac
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import numpy as np

CONFIRMATION_FEATURE_NAMES = (
    "confirmation_verified", "confirmation_invalid",
    "confirmation_missing", "confirmation_unavailable",
)


def registered_key(seed, source_account_id):
    return hashlib.sha256(f"confirmation-key:{seed}:{source_account_id}".encode()).digest()


def issue_request(event, seed):
    """Issue a transaction-specific bank nonce before the decision instant."""
    at = _time(event["occurred_at"])
    nonce = hashlib.sha256(f"bank-nonce:{seed}:{event['event_id']}".encode()).hexdigest()
    return {"event_id": event["event_id"], "nonce": nonce,
            "requested_at": (at - timedelta(seconds=2)).isoformat(),
            "deadline_at": (at - timedelta(microseconds=500000)).isoformat()}


def _payload(event, nonce):
    return "|".join((
        event["source_account_id"], event["target_account_id"],
        str(event["money"]["amount_minor"]), event["money"]["currency"],
        event["event_id"], nonce,
    )).encode()


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _draw(seed, *parts):
    value = hashlib.sha256(":".join(map(str, (seed, *parts))).encode()).digest()
    return random.Random(int.from_bytes(value[:8], "big")).random()


def confirm_payment(event, key, request):
    proof = hmac.new(key, _payload(event, request["nonce"]), hashlib.sha256).hexdigest()
    at = _time(event["occurred_at"]) - timedelta(seconds=1)
    return {"event_id": event["event_id"], "proof": proof,
            "submitted_at": at.isoformat()}


def project_confirmation(events, registry, requests, submissions, available):
    """Verify submitted bytes without knowing actor, case, truth, or intent."""
    if (len(events) != len(submissions)
            or len({e["event_id"] for e in events}) != len(events)
            or set(requests) != {e["event_id"] for e in events}):
        raise ValueError("unaligned or duplicate confirmation events")
    rows, logs = [], []
    for event, submission in zip(events, submissions, strict=True):
        eid = event["event_id"]
        at = _time(event["occurred_at"])
        request = requests[eid]
        requested_at = _time(request["requested_at"])
        deadline_at = _time(request["deadline_at"])
        if (request["event_id"] != eid or not requested_at < deadline_at < at):
            raise ValueError("invalid bank challenge timeline or event identity")
        if not available[eid]:
            status, logged_at = "unavailable", requested_at
        elif submission is None:
            status, logged_at = "missing", deadline_at
        else:
            logged_at = _time(submission["submitted_at"])
            if logged_at >= at:
                raise ValueError("future confirmation cannot enter predecision features")
            key = registry[event["source_account_id"]]
            expected = hmac.new(key, _payload(event, request["nonce"]),
                                hashlib.sha256).hexdigest()
            status = ("verified" if requested_at <= logged_at <= deadline_at
                      and submission["event_id"] == eid
                      and hmac.compare_digest(expected, submission["proof"])
                      else "invalid")
        rows.append(tuple(float(status == name) for name in
                          ("verified", "invalid", "missing", "unavailable")))
        logs.append({"event_id": eid, "status": status, "logged_at": logged_at.isoformat()})
    return np.asarray(rows, dtype=np.float64).reshape(-1, 4), logs


def make_confirmation_overlay(events, truth, case_ids, *, seed, service_coverage,
                              owner_key_available, attacker_key_possession,
                              attacker_seed=None):
    """Generate actor resources, then run the same public verifier for all cases."""
    if any(not 0 <= value <= 1 for value in
           (service_coverage, owner_key_available, attacker_key_possession)):
        raise ValueError("confirmation probabilities must lie within [0, 1]")
    if ([e["event_id"] for e in events] != [t["event_id"] for t in truth]
            or set(case_ids) != {e["event_id"] for e in events}):
        raise ValueError("events, truth and whole cases must align")
    registry = {event["source_account_id"]:
                registered_key(seed, event["source_account_id"]) for event in events}
    requests = {event["event_id"]: issue_request(event, seed) for event in events}
    case_meta = defaultdict(set)
    for event, private in zip(events, truth, strict=True):
        if private["scenario"] not in ("legitimate", "social_engineering", "ato"):
            raise ValueError("unknown private scenario")
        case_meta[case_ids[event["event_id"]]].add((event["source_account_id"],
                                                    private["scenario"]))
    if any(len(values) != 1 for values in case_meta.values()):
        raise ValueError("a case cannot change actor or source")
    submissions, available = [], {}
    for event, private in zip(events, truth, strict=True):
        eid, source = event["event_id"], event["source_account_id"]
        case = case_ids[eid]
        has_key = (_draw(seed if attacker_seed is None else attacker_seed,
                         "attacker-has-source-key", source) < attacker_key_possession
                   if private["scenario"] == "ato" else
                   _draw(seed, "owner-key-available", source, case) < owner_key_available)
        if has_key:
            submission = confirm_payment(event, registry[source], requests[eid])
        elif _draw(seed, "unavailable-key-response", source, case) < 0.5:
            submission = None
        else:
            wrong_key = registered_key(seed, f"invalid:{case}")
            submission = confirm_payment(event, wrong_key, requests[eid])
        submissions.append(submission)
        available[eid] = _draw(seed, "confirmation-service", eid) < service_coverage
    matrix, public = project_confirmation(events, registry, requests,
                                          submissions, available)
    scenario_counts = defaultdict(Counter)
    for private, log in zip(truth, public, strict=True):
        scenario_counts[private["scenario"]]["events"] += 1
        scenario_counts[private["scenario"]][log["status"]] += 1
    audit = {"by_scenario": {name: dict(scenario_counts[name]) for name in
                              ("legitimate", "social_engineering", "ato")},
             "key_state": "fixed per attacker-source, owner availability per source-case",
             "proof_bytes_persisted": False}
    return matrix, public, audit
