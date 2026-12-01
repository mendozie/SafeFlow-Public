from datetime import timedelta
from uuid import UUID

import pytest

from safeflow.auth_features import auth_feature_rows
from tests.phase2.test_network_features import event


def log(payment, seq, kind, offset, *, success=True, recorded_offset=None, **kwargs):
    return dict(
        log_id=UUID(int=1000 + seq),
        auth_seq=seq,
        source_account_id=payment.source_account_id,
        device_id=UUID(int=800),
        kind=kind,
        success=success,
        occurred_at=payment.occurred_at + timedelta(seconds=offset),
        recorded_at=payment.occurred_at + timedelta(seconds=offset if recorded_offset is None else recorded_offset),
        **kwargs,
    )


def test_only_recorded_past_failures_are_counted_and_absent_sessions_remain_unknown():
    payment = event(1, 1, 3, seconds=4000)
    records = [
        log(payment, 1, "coverage", -4000),
        log(payment, 2, "login", -20, success=False),
        log(payment, 3, "login", -10, success=False, recorded_offset=5),
        log(payment, 4, "login", 1, success=False),
    ]
    row = auth_feature_rows([payment], [], records, [])[0]
    assert row["auth_failed_login_count_1h"] == 1
    assert row["auth_seconds_since_failed_login"] == 20
    assert row["auth_current_session_unknown"] == 1
    assert row["auth_current_session_age_seconds"] is None


def test_session_cannot_be_authenticated_before_it_was_created():
    payment = event(1, 1, 3, seconds=4000)
    session = log(
        payment,
        1,
        "session_created",
        -100,
        session_id=UUID(int=900),
        session_expires_at=payment.occurred_at + timedelta(seconds=100),
        session_recovered=True,
    )
    link = dict(
        event_id=payment.event_id,
        source_account_id=payment.source_account_id,
        device_id=UUID(int=800),
        session_id=UUID(int=900),
        authenticated_at=payment.occurred_at - timedelta(seconds=200),
    )
    with pytest.raises(ValueError, match="precedes session"):
        auth_feature_rows([payment], [], [session], [link])


def test_public_session_recency_is_bound_to_request_and_other_worlds_do_not_leak():
    payment = event(1, 1, 3, seconds=4000)
    session = log(
        payment,
        2,
        "session_created",
        -100,
        session_id=UUID(int=900),
        session_expires_at=payment.occurred_at + timedelta(seconds=100),
        session_recovered=True,
    )
    link = dict(
        event_id=payment.event_id,
        source_account_id=payment.source_account_id,
        device_id=UUID(int=800),
        session_id=UUID(int=900),
        authenticated_at=payment.occurred_at - timedelta(seconds=50),
    )
    logs = [log(payment, 1, "coverage", -4000), session]
    row = auth_feature_rows([payment], [], logs, [link])[0]
    assert row["auth_current_session_age_seconds"] == 100
    assert row["auth_current_session_recovered"] == 1
    assert row["auth_failed_login_count_1d"] == 0
    assert row["auth_failed_login_unknown"] == 1
    fresh = auth_feature_rows([payment], [], [], [link])[0]
    assert fresh["auth_current_session_unknown"] == 1
    assert fresh["auth_failed_login_count_1d"] is None
    assert auth_feature_rows([payment], [], list(reversed(logs)), [link])[0] == row
    other = event(2, 2, 3, seconds=4001)
    unknown = auth_feature_rows([other], [], logs, [])[0]
    assert unknown["auth_failed_login_count_1h"] is None


def test_auth_contract_rejects_private_roles_and_ambiguous_public_records():
    from safeflow.auth_contracts import AuthLog

    payment = event(1, 1, 3)
    with pytest.raises(ValueError):
        AuthLog.model_validate(log(payment, 1, "login", -1, actor_control="attacker"))
    with pytest.raises(ValueError):
        AuthLog.model_validate(log(payment, 1, "session_created", -1))
    duplicate = log(payment, 1, "login", -1)
    with pytest.raises(ValueError, match="duplicate"):
        auth_feature_rows([payment], [], [duplicate, duplicate], [])
