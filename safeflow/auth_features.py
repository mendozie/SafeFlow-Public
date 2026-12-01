"""Causal public authentication history, separate from credentials and roles."""

from collections import defaultdict
from datetime import timedelta

from safeflow.auth_contracts import AuthLog, PaymentAccessLink
from safeflow.contracts import ObservedEvent
from safeflow.observation_projection import OBSERVATION_FEATURE_NAMES, observation_feature_rows

AUTH_FEATURE_VERSION = "features.v6"
AUTH_EXTRA_NAMES = (
    "auth_failed_login_count_1h",
    "auth_failed_login_count_1d",
    "auth_seconds_since_failed_login",
    "auth_failed_login_unknown",
    "auth_recovery_count_1d",
    "auth_distinct_login_devices_1d",
    "auth_current_session_age_seconds",
    "auth_current_session_unknown",
    "auth_current_session_recovered",
    "auth_successful_login_count_1d",
)
AUTH_FEATURE_NAMES = (*OBSERVATION_FEATURE_NAMES, *AUTH_EXTRA_NAMES)


def auth_feature_rows(events, observations, auth_logs, payment_access_links, timezone_offset_minutes=180):
    events = [ObservedEvent.model_validate(e) for e in events]
    logs = [AuthLog.model_validate(r) for r in auth_logs]
    links = [PaymentAccessLink.model_validate(r) for r in payment_access_links]
    if len({r.log_id for r in logs}) != len(logs) or len({r.auth_seq for r in logs}) != len(logs):
        raise ValueError("duplicate authentication log identity or sequence")
    if len({r.event_id for r in links}) != len(links):
        raise ValueError("duplicate payment access link")
    links = {r.event_id: r for r in links}
    logs.sort(key=lambda r: (r.recorded_at, r.auth_seq))
    past, covered, sessions = defaultdict(list), set(), {}
    cursor = 0
    rows = observation_feature_rows(events, observations, timezone_offset_minutes)
    for payment, row in zip(events, rows, strict=True):
        while cursor < len(logs) and logs[cursor].recorded_at < payment.occurred_at:
            record = logs[cursor]
            if record.kind == "coverage":
                covered.add(record.source_account_id)
            else:
                past[record.source_account_id].append(record)
                if record.kind == "session_created":
                    key = record.source_account_id, record.session_id
                    if key in sessions:
                        raise ValueError("duplicate session creation")
                    sessions[key] = record
            cursor += 1
        history = past[payment.source_account_id]
        failures = [r for r in history if r.kind == "login" and not r.success]
        day = [r for r in history if r.occurred_at >= payment.occurred_at - timedelta(days=1)]
        known = payment.source_account_id in covered
        latest = max((r.occurred_at for r in failures), default=None)
        link = links.get(payment.event_id)
        if link is not None and link.source_account_id != payment.source_account_id:
            raise ValueError("payment access link belongs to another account")
        session = sessions.get((payment.source_account_id, link.session_id)) if link else None
        if session and link.authenticated_at < session.occurred_at:
            raise ValueError("authentication precedes session creation")
        if session and (
            link.authenticated_at >= payment.occurred_at
            or session.device_id != link.device_id
            or session.session_expires_at <= payment.occurred_at
        ):
            session = None
        row.update(
            {
                "auth_failed_login_count_1h": sum(
                    r.occurred_at >= payment.occurred_at - timedelta(hours=1) for r in failures
                )
                if known
                else None,
                "auth_failed_login_count_1d": sum(r.kind == "login" and not r.success for r in day) if known else None,
                "auth_seconds_since_failed_login": (payment.occurred_at - latest).total_seconds() if latest else None,
                "auth_failed_login_unknown": float(latest is None),
                "auth_recovery_count_1d": sum(r.kind == "recovery" and r.success for r in day) if known else None,
                "auth_distinct_login_devices_1d": len(
                    {r.device_id for r in day if r.kind == "login" and r.success and r.device_id is not None}
                )
                if known
                else None,
                "auth_current_session_age_seconds": (payment.occurred_at - session.occurred_at).total_seconds()
                if session
                else None,
                "auth_current_session_unknown": float(session is None),
                "auth_current_session_recovered": float(session.session_recovered) if session else None,
                "auth_successful_login_count_1d": sum(r.kind == "login" and r.success for r in day) if known else None,
            }
        )
    return rows
