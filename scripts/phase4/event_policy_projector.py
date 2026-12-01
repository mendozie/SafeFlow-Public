"""Shared public-only financial history and bounded action policy.

Input is the owner's chronological journal; candidate capacity is authoritative
for its account/facility. Identifiers are used for scoping, never as features.
Amounts stay integer minor units until statistical feature ratios are computed.
"""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from statistics import median

PROJECTOR_VERSION = "financial-events.v1"
BASE_FEATURES = ("amount_minor", "recipient_new", "recipient_new_missing", "device_changed", "device_changed_missing")
HISTORY_FEATURES = (
    "available_minor",
    "available_missing",
    "amount_to_available",
    "attempt_count_24h",
    "attempt_amount_24h",
    "settled_count_24h",
    "settled_amount_24h",
    "decline_count_24h",
    "outstanding_reserved_minor",
    "cash_outflow_24h",
    "settled_median_30d",
    "amount_to_settled_median",
    "cash_inflow_24h",
    "history_count_30d",
)
TYPED_FEATURES = (
    "bank_credit_inflow_24h",
    "own_topup_inflow_24h",
    "salary_inflow_24h",
    "unknown_inflow_24h",
    "credit_released_24h",
    "minutes_since_cash_inflow",
    "minutes_since_credit_release",
    "spend_to_inflow_24h",
)
FEATURE_NAMES = BASE_FEATURES + HISTORY_FEATURES + TYPED_FEATURES
KINDS = {
    "opening",
    "cash_inflow",
    "cash_outflow",
    "credit_limit_released",
    "attempt",
    "reserve",
    "release",
    "settle",
    "decline",
    "repay",
    "refund",
}


def source_hash():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def _at(value):
    value = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware_timestamp_required")
    return value.astimezone(timezone(timedelta(hours=3)))


def _money(value, nullable=False):
    if value is None and nullable:
        return None
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative_minor_required")
    return value


def project(history, candidate):
    """Return features before candidate, excluding its journal attempt if present."""
    at = _at(candidate["at"])
    key = (at, candidate["sequence"])
    amount = _money(candidate["amount_minor"])
    available = _money(candidate.get("available_minor"), True)
    rows = []
    previous = None
    reserves = {}
    for event in history:
        event_key = (_at(event["at"]), event["sequence"])
        if previous is not None and event_key <= previous:
            raise ValueError("journal_not_strictly_ordered")
        previous = event_key
        if event.get("owner_id") != candidate["owner_id"] or event_key >= key:
            continue
        if event["kind"] not in KINDS:
            raise ValueError("unknown_event_kind")
        _money(event["amount_minor"])
        reserve_key = (event.get("account_id"), event.get("instruction_id"))
        if event["kind"] == "reserve":
            reserves[reserve_key] = event["amount_minor"]
        elif event["kind"] in ("release", "settle"):
            reserves.pop(reserve_key, None)
        if event_key[0] >= at - timedelta(days=30):
            rows.append(event)
    recent = [e for e in rows if _at(e["at"]) >= at - timedelta(days=1)]

    def total(kind, inflow_type=None):
        return sum(
            e["amount_minor"]
            for e in recent
            if e["kind"] == kind
            and (inflow_type is None or e.get("payload", {}).get("inflow_type", "unknown") == inflow_type)
        )

    def minutes(kind):
        times = [_at(e["at"]) for e in rows if e["kind"] == kind]
        return (at - max(times)).total_seconds() / 60 if times else None

    past = [e["amount_minor"] for e in rows if e["kind"] == "settle"]
    typical = median(past) if past else None
    f = {
        "amount_minor": amount,
        "hour": at.hour,
        "is_purchase": int(candidate["operation_kind"] == "purchase"),
        "is_cash": int(candidate["operation_kind"] == "cash"),
    }
    for field in ("recipient_new", "device_changed"):
        value = candidate.get(field)
        if value is not None and type(value) is not bool:
            raise ValueError("nullable_bool_required")
        f[field] = None if value is None else int(value)
        f[field + "_missing"] = int(value is None)
    f.update(
        available_minor=available,
        available_missing=int(available is None),
        amount_to_available=amount / available if available else None,
        attempt_count_24h=sum(e["kind"] == "attempt" for e in recent),
        attempt_amount_24h=total("attempt"),
        settled_count_24h=sum(e["kind"] == "settle" for e in recent),
        settled_amount_24h=total("settle"),
        decline_count_24h=sum(e["kind"] == "decline" for e in recent),
        outstanding_reserved_minor=sum(reserves.values()),
        cash_outflow_24h=total("cash_outflow"),
        settled_median_30d=typical,
        amount_to_settled_median=amount / typical if typical else None,
        cash_inflow_24h=total("cash_inflow"),
        history_count_30d=len(rows),
        bank_credit_inflow_24h=total("cash_inflow", "bank_credit"),
        own_topup_inflow_24h=total("cash_inflow", "own_topup"),
        salary_inflow_24h=total("cash_inflow", "salary"),
        unknown_inflow_24h=total("cash_inflow", "unknown"),
        credit_released_24h=total("credit_limit_released"),
        minutes_since_cash_inflow=minutes("cash_inflow"),
        minutes_since_credit_release=minutes("credit_limit_released"),
        spend_to_inflow_24h=(total("settle") + amount) / total("cash_inflow") if total("cash_inflow") else None,
    )
    return {name: f[name] for name in FEATURE_NAMES}


def rule_reasons(f, strength=1):
    """Six preregistered composite rules; no private scenario selectors."""

    def v(key):
        return f.get(key) or 0

    new = v("recipient_new") == 1
    unusual = v("amount_to_settled_median") >= 3 * strength
    return [
        name
        for name, fired in (
            ("new_device_unusual", new and v("device_changed") == 1 and unusual),
            (
                "credit_fast_depletion",
                new and v("bank_credit_inflow_24h") > 0 and v("spend_to_inflow_24h") >= 0.7 * strength,
            ),
            ("released_credit_unusual", new and v("credit_released_24h") > 0 and unusual),
            (
                "repeated_declines_velocity",
                v("decline_count_24h") >= 2 * strength and v("attempt_count_24h") >= 4 * strength,
            ),
            (
                "topup_fast_depletion",
                new and v("own_topup_inflow_24h") > 0 and unusual and v("spend_to_inflow_24h") >= 0.8 * strength,
            ),
            ("new_recipient_velocity", new and unusual and v("settled_count_24h") >= 3 * strength),
        )
        if fired
    ]


def policy(features, config, score=None):
    mode = config.get("mode", "rules")
    if mode not in ("rules", "ml", "hybrid") or config.get("reaction", "verify") not in ("verify", "hold"):
        raise ValueError("invalid_policy_config")
    reasons = rule_reasons(features, config.get("strength", 1)) if mode != "ml" else []
    if mode != "rules":
        if score is None or not 0 <= score <= 1:
            raise ValueError("valid_model_score_required")
        if score >= config["threshold"]:
            reasons.append("model_risk")
    action = config.get("reaction", "verify") if reasons else "allow"
    return {
        "action": action,
        "reason_codes": reasons,
        "max_wait_seconds": {"allow": 0, "verify": 600, "hold": 86400}[action],
        "projector_version": PROJECTOR_VERSION,
    }
