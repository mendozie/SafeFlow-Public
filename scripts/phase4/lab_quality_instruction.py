"""Research-only passive instruction observations; not a production verifier."""

import hashlib
import hmac
import json
import math
from collections import Counter
from datetime import datetime, timedelta

import numpy as np

INSTRUCTION_FEATURE_NAMES = (
    "instruction_verified",
    "instruction_signature_invalid",
    "instruction_beneficiary_mismatch",
    "instruction_unknown_source",
    "instruction_service_unavailable",
    "instruction_missing",
    "instruction_reported_external_contact",
    "instruction_reported_unfamiliar_source",
    "instruction_response_missing",
    "instruction_response_latency_seconds",
    "instruction_check_age_seconds",
    "instruction_response_confident",
)


def project_instruction_observations(events, journal):
    """Project evidence strictly available before each unchanged payment.

    A journal belongs to exact listed payment IDs and payer/payee pair, not all
    later payments to that payee. Keys and identities are never model features.
    Private/extra fields are ignored. Outcomes are recomputed from the common
    verifier, never taken from a caller-supplied status. Availability covers the
    complete response; a late or absent journal gets only the missing flag.
    Coverage refers to the independent verification service, not the customer
    query. Coverage zero therefore ablates verification only; no_signal is the
    complete intent-independent control. Runtime is linear in payments/journal.
    """
    decisions, previous = {}, None
    for event in events:
        eid = _identifier(event["event_id"])
        at = _time(event["occurred_at"])
        pair = (_identifier(event["source_account_id"]), _identifier(event["target_account_id"]))
        if eid in decisions or (previous is not None and at < previous):
            raise ValueError("instruction payments must be unique and chronological")
        previous = at
        decisions[eid] = (at, pair)
    observations, seen = {}, set()
    for row in journal:
        oid = _identifier(row["observation_id"])
        if oid in seen:
            raise ValueError("duplicate instruction observation")
        seen.add(oid)
        asked, available = _time(row["asked_at"]), _time(row["available_at"])
        if available < asked:
            raise ValueError("instruction response cannot precede query")
        pair = (_identifier(row["source_account_id"]), _identifier(row["target_account_id"]))
        covered = row["service_available"]
        if not isinstance(covered, bool):
            raise ValueError("instruction service flag must be boolean")
        if covered:
            if row["request"]["target_account_id"] != pair[1]:
                raise ValueError("instruction evidence targets a different payee")
            status = verify_instruction(row["request"], row["registry"])
        else:
            if row["request"] is not None or row["registry"] is not None:
                raise ValueError("unavailable instruction service exposes evidence")
            status = "service_unavailable"
        response = row["response"]
        for flag in ("missing", "external_contact", "unfamiliar_source", "confident"):
            if not isinstance(response[flag], bool):
                raise ValueError("instruction response flags must be boolean")
        latency = response["latency_seconds"]
        if (
            isinstance(latency, bool)
            or not isinstance(latency, (float, int))
            or not math.isfinite(latency)
            or not 0 <= latency <= (available - asked).total_seconds() + 1e-6
        ):
            raise ValueError("instruction response latency is invalid")
        if response["missing"] and (
            latency or any(response[name] for name in ("external_contact", "unfamiliar_source", "confident"))
        ):
            raise ValueError("missing instruction response exposes answer fields")
        if response["unfamiliar_source"] and not response["external_contact"]:
            raise ValueError("unfamiliar instruction source requires reported contact")
        ids = row["event_ids"]
        if not isinstance(ids, list) or not ids:
            raise ValueError("instruction observation requires payment references")
        for eid in ids:
            _identifier(eid)
            if eid in observations:
                raise ValueError("multiple instruction observations for one payment")
            if eid in decisions and decisions[eid][1] != pair:
                raise ValueError("instruction observation has wrong payer or payee")
            observations[eid] = (asked, available, status, response)
    rows = []
    for eid, (at, _) in decisions.items():
        observation = observations.get(eid)
        if observation is None or observation[1] >= at:
            rows.append((0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0))
            continue
        asked, _, status, response = observation
        rows.append(
            (
                *(
                    float(status == name)
                    for name in (
                        "verified",
                        "signature_invalid",
                        "beneficiary_mismatch",
                        "unknown_source",
                        "service_unavailable",
                    )
                ),
                0,
                float(response["external_contact"]),
                float(response["unfamiliar_source"]),
                float(response["missing"]),
                response["latency_seconds"],
                (at - asked).total_seconds(),
                float(response["confident"]),
            )
        )
    result = np.asarray(rows, dtype=np.float64).reshape(-1, len(INSTRUCTION_FEATURE_NAMES))
    if not np.isfinite(result).all():
        raise ValueError("instruction features are not finite")
    return result


def _identifier(value):
    if not isinstance(value, str) or not value:
        raise ValueError("instruction requires nonempty string identities")
    return value


def _signature(request, key):
    payload = {name: _identifier(request[name]) for name in ("sender_id", "target_account_id", "nonce")}
    return hmac.new(
        _identifier(key).encode(),
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
        hashlib.sha256,
    ).hexdigest()


def verify_instruction(request, registry):
    """Verify a simulated sender credential and its beneficiary binding."""
    sender = _identifier(request["sender_id"])
    target = _identifier(request["target_account_id"])
    _identifier(request["nonce"])
    signature = _identifier(request["signature"])
    if sender not in registry:
        return "unknown_source"
    entry = registry[sender]
    if not isinstance(entry["beneficiaries"], list) or not entry["beneficiaries"]:
        raise ValueError("instruction registry requires beneficiary bindings")
    for beneficiary in entry["beneficiaries"]:
        _identifier(beneficiary)
    if not hmac.compare_digest(signature, _signature(request, entry["key"])):
        return "signature_invalid"
    return "verified" if target in entry["beneficiaries"] else "beneficiary_mismatch"


def _time(value):
    try:
        result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("instruction timestamp is invalid") from exc
    if result.utcoffset() is None:
        raise ValueError("instruction timestamps require a timezone")
    return result


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _draw(seed, case, label):
    return int(_digest(f"instruction.v1:{seed}:{case}:{label}")[:16], 16) / 2**64


def make_instruction_world(
    events,
    case_ids,
    case_plans,
    world,
    *,
    seed,
    service_coverage=0.8,
    verification_error=0.05,
    concealment=0.5,
    response_delay_seconds=2,
    impersonation_fraction=0.7,
    credential_compromise=0.15,
    lawful_unverifiable=0.1,
    no_signal=False,
):
    """Return bank-visible journals and a separate private generation audit.

    Every probability is a hypothetical assumption, NOT an empirical APP rate.
    A manipulated owner can receive an impersonated instruction or an authentic
    instruction from a dishonest sender. The latter verifies successfully.
    Impersonators may possess the claimed sender credential; half target an
    already-bound account, half redirect the beneficiary. Registry binding is
    checked even when a credential is stolen. Legitimate sources can be absent
    from the registry; registry errors affect everybody by the same mechanism.

    All actors receive the same neutral query. Contact source, unfamiliarity,
    confidence, nonresponse and reported latency overlap across intentions.
    Concealment hides a received external instruction, rather than supplying a
    fraud answer. No payment or bank action is altered by this passive overlay.
    With no_signal=True all upstream draws use the genuine-owner mechanism,
    making the entire observable journal invariant to private intentions.

    HMAC keys here are deterministic synthetic verification material, not real
    credentials or a proposed bank PKI. A bank-visible registry snapshot is an
    assumed additional service; no claim of existing bank access is made.
    """
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("instruction seed must be a nonnegative integer")
    if not isinstance(no_signal, bool):
        raise ValueError("instruction no_signal must be boolean")
    probabilities = (
        service_coverage,
        verification_error,
        concealment,
        impersonation_fraction,
        credential_compromise,
        lawful_unverifiable,
    )
    if any(
        isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1
        for p in probabilities
    ):
        raise ValueError("instruction probabilities must be finite and in [0, 1]")
    if (
        isinstance(response_delay_seconds, bool)
        or not isinstance(response_delay_seconds, (int, float))
        or not math.isfinite(response_delay_seconds)
        or response_delay_seconds < 0
    ):
        raise ValueError("instruction delay must be finite and nonnegative")
    accounts = [_identifier(row["account_id"]) for row in world["accounts"]]
    if len(accounts) != len(set(accounts)):
        raise ValueError("duplicate instruction world account")
    accounts = set(accounts)
    by_event = {}
    for event in events:
        eid = _identifier(event["event_id"])
        if eid in by_event:
            raise ValueError("duplicate instruction payment")
        if event["source_account_id"] not in accounts or event["target_account_id"] not in accounts:
            raise ValueError("instruction payment references unknown account")
        _time(event["occurred_at"])
        by_event[eid] = event
    if set(case_ids) != set(by_event):
        raise ValueError("instruction case map does not match payments")
    journal, private_audit, seen_cases, seen_events = [], [], set(), set()
    counts = Counter()
    for plan in case_plans:
        public = plan["public"]
        case = _identifier(public["case_id"])
        source = _identifier(public["source_account_id"])
        target = _identifier(public["target_account_id"])
        if case in seen_cases or source not in accounts or target not in accounts:
            raise ValueError("instruction case is duplicate or has unknown accounts")
        seen_cases.add(case)
        if plan["owner_intent"] not in ("genuine", "manipulated"):
            raise ValueError("unknown instruction owner intent")
        payments = public["payments"]
        if not payments:
            raise ValueError("instruction case has no payments")
        ids = []
        for payment in payments:
            eid = _identifier(payment["event_id"])
            if eid in seen_events or eid not in by_event or case_ids[eid] != case:
                raise ValueError("instruction plan and case membership differ")
            event = by_event[eid]
            if (
                source != event["source_account_id"]
                or target != event["target_account_id"]
                or _time(payment["occurred_at"]) != _time(event["occurred_at"])
            ):
                raise ValueError("instruction plan changed a frozen payment")
            seen_events.add(eid)
            ids.append(eid)
        actions = [a for a in public["actions"] if a["kind"] == "beneficiary_registration"]
        if len(actions) != 1 or actions[0]["subject_id"] != target:
            raise ValueError("instruction requires one matching beneficiary registration")
        asked = _time(actions[0]["occurred_at"])
        first = min(_time(p["occurred_at"]) for p in payments)
        if asked >= first:
            raise ValueError("instruction query must precede the first payment")
        available = asked + timedelta(seconds=response_delay_seconds)
        manipulated = not no_signal and plan["owner_intent"] == "manipulated"
        impersonates = manipulated and _draw(seed, case, "impersonation") < impersonation_fraction
        stolen = impersonates and _draw(seed, case, "credential-compromise") < credential_compromise
        redirected = impersonates and _draw(seed, case, "redirected-beneficiary") < 0.5
        # Sender IDs are opaque alignment material with the same format for all actors.
        sender = _digest(f"instruction-source:{seed}:{case}")
        registered_key = _digest(f"instruction-key:{sender}")
        controlled_key = registered_key if not impersonates or stolen else _digest(f"other-key:{sender}")
        binding = source if redirected else target
        request = {
            "sender_id": sender,
            "target_account_id": target,
            "nonce": _digest(f"instruction-nonce:{seed}:{case}"),
        }
        request["signature"] = _signature(request, controlled_key)
        registry = {sender: {"key": registered_key, "beneficiaries": [binding]}}
        # Unregistered lawful third-party issuers are adverse examples; the same
        # registry coverage draw also applies to dishonest or impersonated issuers.
        unregistered = _draw(seed, case, "issuer-not-registered") < lawful_unverifiable
        error = _draw(seed, case, "registry-error") < verification_error
        if unregistered:
            registry = {}
        elif error:
            registry[sender]["key"] = _digest(f"stale-key:{sender}")
        external = manipulated or _draw(seed, case, "external-contact") < 0.65
        unfamiliar = _draw(seed, case, "unfamiliar-source") < 0.4
        withheld = _draw(seed, case, "conceal-source") < (concealment if manipulated else 0.1)
        response_missing = _draw(seed, case, "no-response") < 0.1
        # Identical latency/confidence distributions prevent a synthetic side channel.
        latency = response_delay_seconds * _draw(seed, case, "response-latency")
        response = {
            "missing": response_missing,
            "external_contact": bool(external and not withheld and not response_missing),
            "unfamiliar_source": bool(external and unfamiliar and not withheld and not response_missing),
            "confident": bool(not response_missing and _draw(seed, case, "confidence") < 0.8),
            "latency_seconds": 0.0 if response_missing else latency,
        }
        covered = _draw(seed, case, "service-coverage") < service_coverage
        row = {
            "observation_id": _digest(f"instruction-observation:{seed}:{case}"),
            "event_ids": ids,
            "source_account_id": source,
            "target_account_id": target,
            "asked_at": asked.isoformat(),
            "available_at": available.isoformat(),
            "service_available": covered,
            "response": response,
            # Unavailable service cannot expose its otherwise hypothetical result.
            "request": request if covered else None,
            "registry": registry if covered else None,
        }
        journal.append(row)
        status = verify_instruction(request, registry) if covered else "service_unavailable"
        counts[status] += 1
        private_audit.append(
            {
                "case_id": case,
                "owner_intent": plan["owner_intent"],
                "impersonates": impersonates,
                "credential_compromised": stolen,
                "beneficiary_redirected": redirected,
                "source_concealed": withheld,
                "status": status,
            }
        )
    if seen_events != set(by_event):
        raise ValueError("instruction plans do not cover all payments")
    journal.sort(key=lambda row: (row["asked_at"], row["observation_id"]))
    return journal, {
        "hypothetical": True,
        "version": "instruction.v1",
        "no_signal": no_signal,
        "assumptions": {
            "service_coverage": service_coverage,
            "verification_error": verification_error,
            "concealment": concealment,
            "response_delay_seconds": response_delay_seconds,
            "impersonation_fraction": impersonation_fraction,
            "credential_compromise": credential_compromise,
            "lawful_unverifiable": lawful_unverifiable,
            "redirected_given_impersonation": 0.5,
            "lawful_external_contact": 0.65,
            "unfamiliar_source": 0.4,
            "lawful_concealment": 0.1,
            "nonresponse": 0.1,
            "confidence": 0.8,
        },
        "calibration": "No empirical calibration; no measured real-bank effectiveness.",
        "counts": dict(counts),
        "private_cases": private_audit,
    }
