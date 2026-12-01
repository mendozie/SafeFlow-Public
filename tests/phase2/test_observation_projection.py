from datetime import timedelta
from uuid import UUID

import pytest

from safeflow.observation_projection import observation_feature_rows
from tests.phase2.test_network_features import event


def observation(payment, recorded_offset=-1, source=None):
    return dict(
        observation_id=str(UUID(int=999)),
        source_account_id=str(source or payment.source_account_id),
        kind="account_recovery",
        origin="authentication",
        occurred_at=(payment.occurred_at - timedelta(seconds=10)).isoformat(),
        recorded_at=(payment.occurred_at + timedelta(seconds=recorded_offset)).isoformat(),
    )


def test_projection_preserves_unknown_when_no_external_observation_is_supplied():
    rows = observation_feature_rows([event(1, 1, 3)], [])
    assert rows[0].get("account_recovery_unknown") == 1
    assert rows[0]["seconds_since_account_recovery"] is None
    assert rows[0]["recipient_incoming_count_1d"] == 0


def test_observation_becomes_visible_only_after_recording_and_only_to_its_account():
    first = event(1, 1, 3, seconds=20)
    second = event(2, 1, 3, seconds=22)
    third = event(3, 2, 3, seconds=23)
    rows = observation_feature_rows([first, second, third], [observation(first, recorded_offset=1)])
    assert rows[0]["account_recovery_unknown"] == 1
    assert rows[1]["account_recovery_unknown"] == 0
    assert rows[1]["seconds_since_account_recovery"] == 12
    assert rows[2]["account_recovery_unknown"] == 1


def test_duplicate_observation_ids_are_rejected_even_when_not_yet_available():
    payment = event(1, 1, 3, seconds=20)
    evidence = observation(payment, recorded_offset=1)
    with pytest.raises(ValueError, match="duplicate"):
        observation_feature_rows([payment], [evidence, evidence])


def test_future_records_and_equal_timestamp_records_do_not_change_past_features():
    payment = event(1, 1, 3, seconds=20)
    empty = observation_feature_rows([payment], [])
    assert observation_feature_rows([payment], [observation(payment, 0)]) == empty
    assert observation_feature_rows([payment], [observation(payment, 100)]) == empty


def test_delayed_old_evidence_does_not_reset_latest_known_recency():
    payment = event(1, 1, 3, seconds=20)
    newer = observation(payment, -3)
    older = {
        **newer,
        "observation_id": str(UUID(int=998)),
        "occurred_at": (payment.occurred_at - timedelta(seconds=15)).isoformat(),
        "recorded_at": (payment.occurred_at - timedelta(seconds=1)).isoformat(),
    }
    assert observation_feature_rows([payment], [older, newer])[0]["seconds_since_account_recovery"] == 10


def test_beneficiary_evidence_follows_matching_target_and_declared_schema():
    from safeflow.observation_projection import OBSERVATION_FEATURE_NAMES

    first = event(1, 1, 3, seconds=20)
    second = event(2, 1, 4, seconds=22)
    evidence = {
        **observation(first),
        "kind": "beneficiary_registration",
        "origin": "beneficiary_registry",
        "subject_id": str(UUID(int=3)),
    }
    rows = observation_feature_rows([first, second], [evidence])
    assert tuple(rows[0]) == OBSERVATION_FEATURE_NAMES
    assert rows[0]["seconds_since_beneficiary_registration"] == 10
    assert rows[1]["seconds_since_beneficiary_registration"] is None
    assert rows[1]["beneficiary_registration_unknown"] == 1
