"""Public prepayment payee-name checks; no private intent or truth inputs."""

import unicodedata
from bisect import bisect_left, insort
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

PAYEE_CHECK_FEATURE_NAMES = (
    "payee_check_match",
    "payee_check_close",
    "payee_check_no_match",
    "payee_check_unavailable",
    "payee_check_missing",
    "payee_available_check_count_24h",
    "payee_name_revised_after_no_match",
    "payee_latest_check_age_seconds",
)


def assess_payee_name(entered_name, registered_name, service_available=True):
    """Compare normalized names, token order and a single typo; no private inputs."""
    if not isinstance(service_available, bool):
        raise ValueError("service availability must be boolean")
    if not service_available:
        return "unavailable"

    def normalized(value):
        if not isinstance(value, str):
            raise ValueError("available name check requires two names")
        words = "".join(
            character if character.isalnum() else " " for character in unicodedata.normalize("NFKC", value).casefold()
        ).split()
        if not words:
            raise ValueError("available name check requires two nonempty names")
        return " ".join(words)

    entered, registered = normalized(entered_name), normalized(registered_name)
    if entered == registered:
        return "match"
    if sorted(entered.split()) == sorted(registered.split()):
        return "close"
    if min(len(entered), len(registered)) < 5 or abs(len(entered) - len(registered)) > 1:
        return "no_match"
    if len(entered) == len(registered):
        differences = [i for i, (left, right) in enumerate(zip(entered, registered, strict=True)) if left != right]
        if len(differences) == 1:
            return "close"
        if (
            len(differences) == 2
            and differences[1] == differences[0] + 1
            and entered[differences[0]] == registered[differences[1]]
            and entered[differences[1]] == registered[differences[0]]
        ):
            return "close"
        return "no_match"
    shorter, longer = sorted((entered, registered), key=len)
    return "close" if any(shorter == longer[:i] + longer[i + 1 :] for i in range(len(longer))) else "no_match"


def project_payee_checks(events, checks):
    """Project eight finite public features at each prepayment decision.

    A check enters only when checked_at <= available_at < payment time. The
    latest check is the latest checked_at among visible checks for the exact
    payer/payee pair. The 24h count excludes service-unavailable checks and
    uses available_at in [payment-24h, payment). Missing age is zero and has
    its own one-hot flag. IDs are alignment keys only, never feature values.
    """

    def at(value):
        try:
            parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("payee check requires a valid timestamp") from exc
        if parsed.utcoffset() is None:
            raise ValueError("payee check requires timezone-aware timestamps")
        return parsed

    def identifier(value):
        if not isinstance(value, str) or not value:
            raise ValueError("payee check requires nonempty string identities")
        return value

    decisions = []
    event_ids = set()
    previous_at = None
    for event in events:
        eid = identifier(event["event_id"])
        if eid in event_ids:
            raise ValueError("duplicate or conflicting payment event identity")
        event_ids.add(eid)
        event_at = at(event["occurred_at"])
        if previous_at is not None and event_at < previous_at:
            raise ValueError("payee projection requires chronological payments")
        previous_at = event_at
        pair = (identifier(event["source_account_id"]), identifier(event["target_account_id"]))
        decisions.append((event_at, pair))

    visible = []
    check_ids = set()
    valid_statuses = {"match", "close", "no_match", "unavailable"}
    for row in checks:
        cid = identifier(row["check_id"])
        if cid in check_ids:
            raise ValueError("duplicate or conflicting payee check identity")
        check_ids.add(cid)
        checked, available = at(row["checked_at"]), at(row["available_at"])
        if checked > available:
            raise ValueError("payee check cannot be available before it occurred")
        status = row["status"]
        if status not in valid_statuses:
            raise ValueError("unknown payee check status")
        edited = row["name_edited_since_previous"]
        if not isinstance(edited, bool):
            raise ValueError("payee name edited flag must be boolean")
        pair = (identifier(row["source_account_id"]), identifier(row["target_account_id"]))
        visible.append((available, checked, cid, pair, status, edited))
    visible.sort(key=lambda item: (item[0], item[1], item[2]))

    histories = defaultdict(list)
    counted_times = defaultdict(list)
    rows = []
    cursor = 0
    for decision_at, pair in decisions:
        while cursor < len(visible) and visible[cursor][0] < decision_at:
            available, checked, cid, key, status, edited = visible[cursor]
            insort(histories[key], (checked, available, cid, status, edited))
            if status != "unavailable":
                counted_times[key].append(available)
            cursor += 1
        history = histories[pair]
        count_times = counted_times[pair]
        count = len(count_times) - bisect_left(count_times, decision_at - timedelta(days=1))
        if not history:
            rows.append((0, 0, 0, 0, 1, count, 0, 0))
            continue
        checked, available, _, status, edited = history[-1]
        revised = len(history) > 1 and edited and history[-2][3] == "no_match" and history[-2][1] <= checked
        rows.append(
            (
                *(float(status == name) for name in ("match", "close", "no_match", "unavailable")),
                0,
                count,
                float(revised),
                (decision_at - checked).total_seconds(),
            )
        )
    result = np.asarray(rows, dtype=np.float64).reshape(-1, len(PAYEE_CHECK_FEATURE_NAMES))
    if not np.isfinite(result).all():
        raise ValueError("payee projection produced a nonfinite feature")
    return result
