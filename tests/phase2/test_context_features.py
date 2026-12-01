from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from safeflow.context_features import ContextFeatureState, context_feature_rows
from safeflow.contracts import Money, ObservedEvent


def event(seq=1, amount="10000", **overrides):
    data = dict(
        stream_id=UUID(int=1),
        event_id=UUID(int=100 + seq),
        event_seq=seq,
        occurred_at=datetime(2026, 1, 1, 12, tzinfo=UTC) + timedelta(minutes=seq),
        source_account_id=UUID(int=2),
        target_account_id=UUID(int=3),
        money=Money(amount_minor=amount),
    )
    data.update(overrides)
    return ObservedEvent(**data)


def test_relative_amount_distinguishes_source_history_and_excludes_current():
    rows = context_feature_rows([event(1, "10000"), event(2, "30000"), event(3, "50000")])
    assert rows[2]["source_amount_mean_7d_rub"] == 200.0
    assert rows[2]["source_amount_std_7d_rub"] == 100.0
    assert rows[2]["source_amount_min_7d_rub"] == 100.0
    assert rows[2]["source_amount_max_7d_rub"] == 300.0
    assert rows[2]["amount_to_mean_7d"] == 2.5
    assert rows[2]["amount_zscore_7d"] == 3.0


def test_cold_start_and_source_isolation_have_explicit_indicators():
    state = ContextFeatureState()
    first = state.observe(event(1))
    assert first.get("source_cold_start") == 1.0
    assert first.get("source_history_count") == 0.0
    assert first.get("source_window_empty") == 1.0
    state.observe(event(2, source_account_id=UUID(int=8)))
    third = state.observe(event(3))
    assert third["source_cold_start"] == 0.0
    assert third["source_history_count"] == 1.0
    assert third["source_window_empty"] == 0.0
    assert third["source_amount_mean_7d_rub"] == 100.0


def test_source_and_recipient_recency_use_only_their_previous_attempts():
    rows = context_feature_rows(
        [event(1, "10000"), event(2, "20000", target_account_id=UUID(int=4)), event(3, "90000")]
    )
    assert rows[0].get("source_previous_missing") == 1.0
    assert rows[0].get("target_previous_missing") == 1.0
    assert rows[2].get("seconds_since_source_previous") == 60.0
    assert rows[2].get("seconds_since_target_previous") == 120.0
    assert rows[2].get("target_count_7d") == 1.0
    assert rows[2].get("target_sum_7d_rub") == 100.0
    assert rows[2]["target_previous_missing"] == 0.0
    assert rows[2]["source_previous_missing"] == 0.0


def test_device_history_separates_unknown_and_prior_device_changes():
    rows = context_feature_rows(
        [
            event(1, device_changed=None),
            event(2, device_changed=True),
            event(3, device_changed=False),
            event(4, device_changed=None),
        ]
    )
    assert rows[0].get("device_history_unknown") == 1.0
    assert rows[1].get("device_history_unknown") == 1.0
    assert rows[2].get("device_change_rate_7d") == 1.0
    assert rows[3].get("device_change_rate_7d") == 0.5
    assert rows[2].get("previous_device_changed") == 1.0
    assert rows[1].get("previous_device_unknown") == 1.0
    assert rows[3].get("previous_device_unknown") == 0.0


def test_previous_burst_is_based_on_history_before_the_previous_attempt():
    rows = context_feature_rows([event(seq, transfer_kind="own") for seq in range(1, 6)])
    assert rows[0].get("transfer_is_own") == 1.0
    assert rows[3].get("previous_burst") == 0.0
    assert rows[4].get("previous_burst") == 1.0


@pytest.mark.parametrize(
    "override",
    [
        dict(event_id=UUID(int=101)),
        dict(event_seq=1),
        dict(stream_id=UUID(int=8)),
        dict(occurred_at=datetime(2025, 1, 1, tzinfo=UTC)),
    ],
)
def test_invalid_event_does_not_change_any_context(override):
    state, control = ContextFeatureState(), ContextFeatureState()
    state.observe(event(1))
    control.observe(event(1))
    with pytest.raises(ValueError):
        state.observe(event(2, **override))
    assert state.observe(event(3)) == control.observe(event(3))


def test_context_is_unchanged_by_future_events_and_v2_prefix_is_preserved():
    from safeflow.features import FEATURE_NAMES, feature_rows

    events = [event(1), event(2), event(3)]
    original = context_feature_rows(events)
    altered = context_feature_rows([*events[:2], event(3, "9999999999999", device_changed=True)])
    assert original[:2] == altered[:2]
    assert [{name: row[name] for name in FEATURE_NAMES} for row in original] == feature_rows(events)


def test_seven_day_context_includes_cutoff_then_expires_without_resetting_lifetime():
    stamp = datetime(2026, 1, 1, 12, tzinfo=UTC)
    state = ContextFeatureState()
    state.observe(event(1, "10000", occurred_at=stamp))
    at = state.observe(event(2, "30000", occurred_at=stamp + timedelta(days=7)))
    assert at["source_amount_mean_7d_rub"] == 100.0
    assert at["target_count_7d"] == 1.0
    after = state.observe(event(3, occurred_at=stamp + timedelta(days=14, microseconds=1)))
    assert after["source_window_empty"] == 1.0
    assert after["source_amount_mean_7d_rub"] == after["amount_to_mean_7d"] == 0.0
    assert after["source_cold_start"] == 0.0
    assert after["source_history_count"] == 2.0
    assert after["seconds_since_target_previous"] == 604800.000001
    assert after["target_previous_missing"] == 0.0


def test_extreme_canonical_money_and_zero_variance_remain_finite():
    import math

    from safeflow.context_features import CONTEXT_FEATURE_NAMES

    rows = context_feature_rows([event(1, "9999999999999"), event(2, "9999999999999"), event(3, "1")])
    assert rows[2]["source_amount_std_7d_rub"] == 0.0
    assert rows[2]["amount_zscore_7d"] < 0.0
    assert all(type(value) is float and math.isfinite(value) for row in rows for value in row.values())
    assert all(tuple(row) == CONTEXT_FEATURE_NAMES for row in rows)


def test_identifiers_are_only_state_keys_not_numeric_features():
    events = [event(1), event(2), event(3)]
    remapped = [
        observed.model_copy(
            update={
                "stream_id": UUID(int=501),
                "event_id": UUID(int=700 + i),
                "source_account_id": UUID(int=502),
                "target_account_id": UUID(int=503),
                "event_seq": 100 + i,
            }
        )
        for i, observed in enumerate(events)
    ]
    assert context_feature_rows(events) == context_feature_rows(remapped)


def test_unvalidated_copy_rejection_preserves_context_and_id_is_reusable():
    state, control = ContextFeatureState(), ContextFeatureState()
    state.observe(event(1))
    control.observe(event(1))
    with pytest.raises(ValueError):
        state.observe(event(2).model_copy(update={"device_changed": "true"}))
    assert state.observe(event(2)) == control.observe(event(2))


def test_unknown_signals_are_not_used_as_known_false_in_history_rate():
    rows = context_feature_rows(
        [event(1, device_changed=True), event(2, device_changed=None), event(3, device_changed=None)]
    )
    assert rows[-1]["device_change_rate_7d"] == 1.0
    assert rows[-1]["device_history_unknown"] == 0.0
    assert rows[-1]["previous_device_unknown"] == 1.0
