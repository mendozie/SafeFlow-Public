from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from safeflow.contracts import Money, ObservedEvent, Truth
from safeflow.features import FEATURE_NAMES, FeatureState, feature_rows
from safeflow.rules import RuleConfig, evaluate_rules


def event(seq=1, **overrides):
    data = dict(
        stream_id=UUID(int=1),
        event_id=UUID(int=100 + seq),
        event_seq=seq,
        occurred_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
        source_account_id=UUID(int=2),
        target_account_id=UUID(int=3),
        money=Money(amount_minor="100"),
    )
    data.update(overrides)
    return ObservedEvent(**data)


def test_missing_context_is_unknown_not_known_false():
    observed = event()
    assert observed.recipient_new is None
    assert observed.device_changed is None
    assert observed.contract_version == "event.v2"


def test_truth_rejects_fraud_without_episode_and_scenario():
    with pytest.raises(ValidationError):
        Truth(event_id=UUID(int=5), is_fraud=True, scenario="legitimate")


def test_current_amount_and_unknown_indicators_without_history():
    row = FeatureState().observe(event(money=Money(amount_minor="12345")))
    assert list(row) == list(FEATURE_NAMES)
    assert row["amount_rub"] == 123.45
    assert row["recipient_unknown"] == row["device_unknown"] == 1.0
    assert row["count_1h"] == row["sum_7d_rub"] == 0.0


def test_prior_attempt_windows_include_cutoff_and_exclude_current():
    start = datetime(2026, 1, 1, 12, tzinfo=UTC)
    rows = feature_rows(
        [
            event(1, occurred_at=start, money=Money(amount_minor="111")),
            event(2, occurred_at=start + timedelta(hours=1), money=Money(amount_minor="222")),
            event(3, occurred_at=start + timedelta(days=1)),
            event(4, occurred_at=start + timedelta(days=7)),
            event(5, occurred_at=start + timedelta(days=7, microseconds=1)),
        ]
    )
    assert (rows[1]["count_1h"], rows[1]["sum_1h_rub"]) == (1.0, 1.11)
    assert (rows[2]["count_1h"], rows[2]["count_1d"], rows[2]["sum_1d_rub"]) == (0.0, 2.0, 3.33)
    assert (rows[3]["count_7d"], rows[3]["sum_7d_rub"]) == (3.0, 4.33)
    assert (rows[4]["count_7d"], rows[4]["sum_7d_rub"]) == (3.0, 4.22)


@pytest.mark.parametrize(
    "bad",
    [
        dict(event_id=UUID(int=101), event_seq=2),
        dict(event_seq=1),
        dict(event_seq=2, occurred_at=datetime(2025, 1, 1, tzinfo=UTC)),
        dict(event_seq=2, stream_id=UUID(int=9)),
    ],
)
def test_rejected_order_does_not_mutate_history(bad):
    state = FeatureState()
    state.observe(event())
    with pytest.raises(ValueError):
        state.observe(event(**bad))
    assert state.observe(event(3))["count_1h"] == 1.0


def test_night_uses_configured_timezone():
    observed = event(occurred_at=datetime(2026, 1, 1, 20, tzinfo=UTC))
    assert FeatureState().observe(observed)["night"] == 1.0
    assert FeatureState(timezone_offset_minutes=0).observe(observed)["night"] == 0.0


def test_composite_rules_explain_and_disable_each_trigger():
    row = FeatureState().observe(event(recipient_new=True, device_changed=True, money=Money(amount_minor="500000")))
    result = evaluate_rules(row)
    assert result["score"] == 2
    assert result["flagged"] is True
    assert {reason["rule_id"] for reason in result["reasons"]} == {"new_recipient_device.v1", "new_recipient_amount.v1"}
    assert evaluate_rules(row, RuleConfig(enabled=()))["score"] == 0


def test_unknown_signals_are_reported_and_night_alone_does_not_flag():
    row = FeatureState().observe(event(occurred_at=datetime(2026, 1, 1, 22, tzinfo=UTC)))
    result = evaluate_rules(row)
    assert result["unknown_signals"] == ["recipient_new", "device_changed"]
    assert result["score"] == 0
    assert result["flagged"] is False


@pytest.mark.parametrize("enabled", [("missing.v1",), ("new_recipient_device.v1", "new_recipient_device.v1")])
def test_rule_config_rejects_unknown_and_duplicate_ids(enabled):
    with pytest.raises(ValidationError):
        RuleConfig(enabled=enabled)


@pytest.mark.parametrize("value", ["0", "01", "1.0", "1e3", "-1", 100, 1.5, True, "10000000000000"])
def test_money_rejects_noncanonical_minor_units(value):
    with pytest.raises(ValidationError):
        Money(amount_minor=value)


@pytest.mark.parametrize(
    "extra",
    [
        {"is_fraud": True},
        {"scenario": "ato"},
        {"recipient_new": 1},
        {"device_changed": "false"},
        {"contract_version": "event.v1"},
        {"event_seq": True},
        {"occurred_at": datetime(2026, 1, 1)},
    ],
)
def test_event_rejects_truth_wrong_types_and_versions(extra):
    with pytest.raises(ValidationError):
        event(**extra)


def test_same_timestamp_prior_attempt_and_sender_isolation():
    state = FeatureState()
    state.observe(event(1))
    assert state.observe(event(2, source_account_id=UUID(int=4)))["count_7d"] == 0
    assert state.observe(event(3))["count_7d"] == 1


def test_velocity_requires_new_recipient_and_uses_prior_attempts():
    state = FeatureState()
    for seq in range(1, 4):
        state.observe(event(seq))
    result = evaluate_rules(state.observe(event(4, recipient_new=True, device_changed=False)))
    assert result["score"] == 1
    assert result["reasons"][0]["rule_id"] == "new_recipient_velocity.v1"
    assert evaluate_rules(state.observe(event(5, recipient_new=False)))["score"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"amount_threshold_rub": 0},
        {"amount_threshold_rub": float("inf")},
        {"velocity_count_1h": 0},
        {"velocity_count_1h": True},
    ],
)
def test_rule_thresholds_are_validated(kwargs):
    with pytest.raises(ValidationError):
        RuleConfig(**kwargs)


@pytest.mark.parametrize("offset", [True, 1.5, 1440, -1440])
def test_timezone_offset_is_a_valid_fixed_offset(offset):
    with pytest.raises(ValueError):
        FeatureState(offset)


def test_exported_schemas_match_runtime_contracts():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for model, name in ((ObservedEvent, "event.v2"), (Truth, "truth.v2")):
        schema = json.loads((root / "schemas" / f"{name}.schema.json").read_text())
        schema.pop("$schema")
        schema.pop("$id")
        assert schema == model.model_json_schema()


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(is_fraud=False, scenario="ato", episode_id=UUID(int=9)),
        dict(is_fraud=False, scenario="legitimate", episode_id=UUID(int=9)),
        dict(is_fraud=True, scenario="social_engineering"),
        dict(is_fraud=True, scenario="ato", episode_id=UUID(int=9), legitimate_kind="ordinary"),
    ],
)
def test_truth_invalid_combinations_cannot_cross_boundary(kwargs):
    with pytest.raises(ValidationError):
        Truth(event_id=UUID(int=5), **kwargs)


def test_truth_accepts_scenarios_and_preserves_noisy_observation():
    truth = Truth(
        event_id=UUID(int=5), is_fraud=True, scenario="social_engineering", episode_id=UUID(int=9), observed_label=False
    )
    assert truth.is_fraud is True and truth.observed_label is False
    assert Truth.model_validate_json(truth.model_dump_json()) == truth


@pytest.mark.parametrize("hour,minute,expected", [(21, 59, 0.0), (22, 0, 1.0), (5, 59, 1.0), (6, 0, 0.0)])
def test_night_preserves_local_boundaries(hour, minute, expected):
    utc_time = datetime(2026, 1, 2, hour, minute, tzinfo=UTC) - timedelta(hours=3)
    assert FeatureState().observe(event(occurred_at=utc_time))["night"] == expected


@pytest.mark.parametrize(
    "updates",
    [{"recipient_new": "true"}, {"money": Money(amount_minor="100").model_copy(update={"amount_minor": "-1"})}],
)
def test_unvalidated_model_copy_is_rejected_without_history_mutation(updates):
    state = FeatureState()
    state.observe(event(1))
    invalid = event(2).model_copy(update=updates)
    with pytest.raises(ValidationError):
        state.observe(invalid)
    row = state.observe(event(2))
    assert row["count_1h"] == 1.0
    assert row["sum_1h_rub"] == 1.0


@pytest.mark.parametrize(
    "timestamp", [0, 1.5, True, "0", "1234567890", "2026-01-01", "2026-01-01T12:00:00", "2026-01-01 12:00:00Z"]
)
def test_event_time_rejects_non_rfc3339_json_values(timestamp):
    import json

    payload = event().model_dump(mode="json")
    payload["occurred_at"] = timestamp
    with pytest.raises(ValidationError):
        ObservedEvent.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize(
    "timestamp", ["2026-01-01T12:00:00Z", "2026-01-01T15:00:00+03:00", "2026-01-01T12:00:00.123456Z"]
)
def test_event_time_accepts_rfc3339_strings_declared_by_schema(timestamp):
    import json

    payload = event().model_dump(mode="json")
    payload["occurred_at"] = timestamp
    parsed = ObservedEvent.model_validate_json(json.dumps(payload))
    assert parsed.occurred_at.tzinfo == UTC
    assert ObservedEvent.model_json_schema()["properties"]["occurred_at"]["format"] == "date-time"
