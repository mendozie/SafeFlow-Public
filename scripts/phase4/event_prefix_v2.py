"""Public event-prefix encoding for the bounded NR-03 comparison.

The original 27 aggregates are unchanged. Eight spending-attempt tokens and
four cash-inflow tokens retain additional public information; this comparison
does not isolate a causal effect of ordering alone. No effects or private truth
are read, and no input journal/context is modified.
"""

from datetime import timedelta
from math import log1p

import numpy as np

from scripts.phase4.event_policy_projector import FEATURE_NAMES, _at, project

PAYMENT_FIELDS = (
    "present",
    "log_amount",
    "log_age_seconds",
    "log_previous_gap_seconds",
    "gap_missing",
    "credit_account",
    "account_missing",
    "same_recipient",
    "recipient_missing",
    "device_changed",
    "device_missing",
    "settled",
    "declined",
    "released",
    "pending",
)
INFLOW_FIELDS = (
    "present",
    "log_amount",
    "log_age_seconds",
    "bank_credit",
    "salary",
    "own_topup",
    "unknown",
    "source_missing",
)
PREFIX_FEATURE_NAMES = (
    FEATURE_NAMES
    + tuple(f"payment_{slot}_{name}" for slot in range(8) for name in PAYMENT_FIELDS)
    + tuple(f"inflow_{slot}_{name}" for slot in range(4) for name in INFLOW_FIELDS)
)


def project_prefix(history, candidate, *, owned_recipient_ids, credit_account_ids):
    """Return float64(179,), with newest-first tokens from the prior 30 days.

    ``history`` is an iterable in strict (aware timestamp, sequence) order.
    Account and recipient ID collections must be complete public, owner-scoped
    context; membership is used without inspecting opaque identifiers. Accounts
    absent from the credit collection are non-credit, while an absent account ID
    is unknown. Credit transfers to owned cash recipients are auxiliary funding
    and excluded only from payment tokens, never from the original aggregates.

    Outcomes join on account/instruction IDs and only use journal events before
    the candidate key. Reserved means pending; a release may be followed by a
    decline. Missing join IDs remain pending, and orphan outcomes with no attempt
    in the window do not create tokens. Impossible linked transitions raise.
    Inflows with explicit ``other`` use the residual unknown bucket; omitted/None
    sources instead have source_missing=1 and no type indicator. Padding has
    present=0, NaN numeric values, missing flags=1, and zero categorical flags.
    """

    def public_ids(ids):
        if ids is None or isinstance(ids, (str, bytes)):
            raise ValueError("public_id_collection_required")
        result = frozenset(ids)
        if None in result:
            raise ValueError("public_id_collection_required")
        return result

    owned_recipient_ids = public_ids(owned_recipient_ids)
    credit_account_ids = public_ids(credit_account_ids)
    history = list(history)
    aggregate = project(history, candidate)
    features = [aggregate[name] for name in FEATURE_NAMES]
    payment_padding = [0, np.nan, np.nan, np.nan, 1, np.nan, 1, np.nan, 1, np.nan, 1, 0, 0, 0, 0]
    inflow_padding = [0, np.nan, np.nan, 0, 0, 0, 0, 1]
    at = _at(candidate["at"])
    cutoff = (at, candidate["sequence"])
    rows = [
        event
        for event in history
        if event.get("owner_id") == candidate["owner_id"]
        and (event_at := _at(event["at"])) >= at - timedelta(days=30)
        and (event_at, event["sequence"]) < cutoff
    ]
    attempts = [
        event
        for event in rows
        if event["kind"] == "attempt"
        and not (
            event.get("account_id") in credit_account_ids
            and event.get("payload", {}).get("operation_kind") == "transfer"
            and event.get("payload", {}).get("recipient_id") in owned_recipient_ids
        )
    ]
    states = {}
    for event in rows:
        key = (event.get("account_id"), event.get("instruction_id"))
        if None in key:
            continue
        kind = event["kind"]
        if kind == "attempt":
            if key in states:
                raise ValueError("invalid_attempt_lifecycle")
            states[key] = "pending"
        elif key in states and kind in ("reserve", "settle", "decline", "release"):
            next_state = {
                ("pending", "reserve"): "reserved",
                ("pending", "settle"): "settled",
                ("pending", "decline"): "declined",
                ("reserved", "settle"): "settled",
                ("reserved", "release"): "released",
                ("released", "decline"): "declined",
            }.get((states[key], kind))
            if next_state is None:
                raise ValueError("invalid_attempt_lifecycle")
            states[key] = next_state
    payments = []
    for index, event in enumerate(attempts):
        payload = event.get("payload", {})
        account = event.get("account_id")
        recipient = payload.get("recipient_id")
        recipient_missing = recipient is None or candidate.get("recipient_id") is None
        device = payload.get("device_changed")
        if device is not None and type(device) is not bool:
            raise ValueError("nullable_bool_required")
        state = states.get((account, event.get("instruction_id")), "pending")
        if state == "reserved":
            state = "pending"
        gap = (_at(event["at"]) - _at(attempts[index - 1]["at"])).total_seconds() if index else None
        payments.append(
            [
                1,
                log1p(event["amount_minor"]),
                log1p((at - _at(event["at"])).total_seconds()),
                log1p(gap) if gap is not None else np.nan,
                int(gap is None),
                int(account in credit_account_ids) if account is not None else np.nan,
                int(account is None),
                int(recipient == candidate["recipient_id"]) if not recipient_missing else np.nan,
                int(recipient_missing),
                int(device) if device is not None else np.nan,
                int(device is None),
                *(int(state == outcome) for outcome in ("settled", "declined", "released", "pending")),
            ]
        )
    payment_slots = list(reversed(payments[-8:])) + [payment_padding] * max(0, 8 - len(payments))
    inflows = []
    for event in reversed([event for event in rows if event["kind"] == "cash_inflow"][-4:]):
        source = event.get("payload", {}).get("inflow_type")
        if source not in (None, "bank_credit", "salary", "own_topup", "other", "unknown"):
            raise ValueError("invalid_inflow_type")
        if source == "other":
            source = "unknown"
        inflows.append(
            [
                1,
                log1p(event["amount_minor"]),
                log1p((at - _at(event["at"])).total_seconds()),
                *(int(source == kind) for kind in ("bank_credit", "salary", "own_topup", "unknown")),
                int(source is None),
            ]
        )
    inflow_slots = inflows + [inflow_padding] * (4 - len(inflows))
    return np.array(features + [value for row in payment_slots + inflow_slots for value in row], dtype=np.float64)
