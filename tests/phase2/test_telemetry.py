from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from safeflow.contracts import Money, ObservedEvent
from safeflow.telemetry import PrepaymentObservation, prepayment_features, telemetry_features

PAYMENT_AT = datetime(2026, 1, 1, 12, tzinfo=UTC)
SOURCE = UUID(int=1)


def test_missing_evidence_is_unknown_rather_than_zero_age_or_known_absence():
    row = prepayment_features(SOURCE, PAYMENT_AT, [])
    assert row.get("seconds_since_login", "absent") is None
    assert row["login_unknown"] == 1.0


def observation(**overrides):
    value = dict(
        observation_id=UUID(int=10),
        source_account_id=SOURCE,
        kind="login",
        origin="authentication",
        occurred_at=PAYMENT_AT - timedelta(minutes=5),
        recorded_at=PAYMENT_AT - timedelta(minutes=4),
    )
    value.update(overrides)
    return value


def test_known_recency_uses_occurrence_time_and_retains_missing_other_signals():
    row = prepayment_features(SOURCE, PAYMENT_AT, [observation()])
    assert row["seconds_since_login"] == 300.0
    assert row["login_unknown"] == 0.0
    assert row["seconds_since_account_recovery"] is None
    assert row["account_recovery_unknown"] == 1.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"recorded_at": PAYMENT_AT + timedelta(seconds=1)},
        {"occurred_at": PAYMENT_AT + timedelta(seconds=1), "recorded_at": PAYMENT_AT + timedelta(seconds=2)},
        {"recorded_at": PAYMENT_AT},
        {"source_account_id": UUID(int=9)},
    ],
)
def test_historical_decision_rejects_unavailable_or_other_account_evidence(overrides):
    with pytest.raises(ValueError):
        prepayment_features(SOURCE, PAYMENT_AT, [observation(**overrides)])


def test_beneficiary_recency_matches_payment_target_not_most_recent_other_recipient():
    known = observation(kind="beneficiary_registration", origin="beneficiary_registry", subject_id=UUID(int=2))
    other = observation(
        observation_id=UUID(int=11),
        kind="beneficiary_registration",
        origin="beneficiary_registry",
        subject_id=UUID(int=3),
        occurred_at=PAYMENT_AT - timedelta(minutes=2),
        recorded_at=PAYMENT_AT - timedelta(minutes=1),
    )
    row = prepayment_features(SOURCE, PAYMENT_AT, [known, other], target_account_id=UUID(int=2))
    assert row["seconds_since_beneficiary_registration"] == 300.0
    missing = prepayment_features(SOURCE, PAYMENT_AT, [other], target_account_id=UUID(int=2))
    assert missing["seconds_since_beneficiary_registration"] is None
    assert missing["beneficiary_registration_unknown"] == 1.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"origin": "device_registry"},
        {"kind": "account_recovery", "origin": "session"},
        {"kind": "beneficiary_registration", "origin": "beneficiary_registry"},
        {"recorded_at": PAYMENT_AT - timedelta(minutes=6)},
        {"occurred_at": datetime(2026, 1, 1, 11)},
        {"recorded_at": 1767268500},
    ],
)
def test_provenance_requires_consistent_source_identity_and_explicit_time(overrides):
    with pytest.raises(ValueError):
        prepayment_features(SOURCE, PAYMENT_AT, [observation(**overrides)])


@pytest.mark.parametrize("second", [observation(), observation(kind="account_recovery")])
def test_duplicate_ids_are_rejected_even_when_records_agree(second):
    with pytest.raises(ValueError, match="duplicate"):
        prepayment_features(SOURCE, PAYMENT_AT, [observation(), second])


def test_payment_cutoff_requires_explicit_aware_timestamp_even_with_empty_evidence():
    with pytest.raises(ValueError):
        prepayment_features(SOURCE, datetime(2026, 1, 1, 12), [])


@pytest.mark.parametrize("field", ["is_fraud", "scenario", "episode_id", "initial_world"])
def test_hidden_truth_is_not_an_observation_input(field):
    with pytest.raises(ValueError):
        PrepaymentObservation.model_validate(observation(**{field: "hidden"}))


def test_payment_adapter_and_json_roundtrip_preserve_evidence_and_missing_values():
    evidence = PrepaymentObservation(**observation())
    restored = PrepaymentObservation.model_validate_json(evidence.model_dump_json())
    payment = ObservedEvent(
        stream_id=UUID(int=90),
        event_id=UUID(int=91),
        event_seq=1,
        occurred_at=PAYMENT_AT,
        source_account_id=SOURCE,
        target_account_id=UUID(int=2),
        money=Money(amount_minor="10000"),
    )
    row = telemetry_features(payment, [restored])
    assert row["seconds_since_login"] == 300.0
    assert row["seconds_since_device_registration"] is None
    assert restored.recorded_at == PAYMENT_AT - timedelta(minutes=4)


def test_latest_account_device_registration_is_order_independent():
    earlier = observation(kind="device_registration", origin="device_registry", subject_id=UUID(int=50))
    later = observation(
        kind="device_registration",
        origin="device_registry",
        subject_id=UUID(int=51),
        observation_id=UUID(int=11),
        occurred_at=PAYMENT_AT - timedelta(minutes=2),
        recorded_at=PAYMENT_AT - timedelta(minutes=1),
    )
    forward = prepayment_features(SOURCE, PAYMENT_AT, [earlier, later])
    backward = prepayment_features(SOURCE, PAYMENT_AT, [later, earlier])
    assert forward == backward
    assert forward["seconds_since_device_registration"] == 120.0
    assert forward["device_registration_unknown"] == 0.0


def test_validation_bypasses_are_revalidated_at_feature_boundary():
    invalid = PrepaymentObservation(**observation()).model_copy(update={"origin": "device_registry"})
    with pytest.raises(ValueError):
        prepayment_features(SOURCE, PAYMENT_AT, [invalid])
