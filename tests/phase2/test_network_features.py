from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from safeflow.contracts import Money, ObservedEvent
from safeflow.network_features import NetworkFeatureState


def event(seq, source, target, amount=10000, seconds=None):
    return ObservedEvent(
        stream_id=UUID(int=100),
        event_id=UUID(int=1000 + seq),
        event_seq=seq,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seq if seconds is None else seconds),
        source_account_id=UUID(int=source),
        target_account_id=UUID(int=target),
        money=Money(amount_minor=str(amount)),
    )


def test_recipient_history_counts_past_attempts_from_other_sources_not_current_attempt():
    state = NetworkFeatureState()
    assert state.observe(event(1, 1, 3))["recipient_incoming_count_1d"] == 0
    state.observe(event(2, 2, 3))
    assert state.observe(event(3, 1, 3))["recipient_incoming_count_1d"] == 2


def test_recipient_direction_and_distinct_neighbors_are_separate_from_sender_history():
    state = NetworkFeatureState()
    state.observe(event(1, 1, 3, 10000))
    state.observe(event(2, 1, 3, 20000))
    state.observe(event(3, 2, 3, 5000))
    state.observe(event(4, 3, 1, 15000))
    row = state.observe(event(5, 1, 3, 90000))
    assert row.get("recipient_distinct_senders_1d") == 2
    assert row["recipient_incoming_sum_1d_rub"] == 350
    assert row["recipient_outgoing_count_1d"] == 1
    assert row["recipient_outgoing_sum_1d_rub"] == 150
    assert row["recipient_distinct_payees_1d"] == 1
    assert row["reverse_pair_count_1d"] == 1
    assert row["source_incoming_count_1d"] == 1


def test_unseen_recipient_is_not_an_account_age_or_global_cleanliness_claim():
    state = NetworkFeatureState()
    first = state.observe(event(1, 1, 3))
    assert first.get("recipient_observed_before") == 0
    assert first.get("recipient_seconds_since_previous_attempt") == 0
    second = state.observe(event(2, 2, 3))
    assert second["recipient_observed_before"] == 1
    assert second["recipient_seconds_since_previous_attempt"] == 1
    # Outgoing participation also establishes observation, without implying inflows.
    third = state.observe(event(3, 3, 2))
    assert third["recipient_observed_before"] == 1
    assert third["recipient_incoming_count_1d"] == 0


def test_window_is_inclusive_and_expiration_preserves_observed_recency():
    state = NetworkFeatureState()
    state.observe(event(1, 1, 3, seconds=0))
    assert state.observe(event(2, 2, 3, seconds=86400))["recipient_incoming_count_1d"] == 1
    row = state.observe(event(3, 1, 3, seconds=172801))
    assert row["recipient_incoming_count_1d"] == 0
    assert row["recipient_observed_before"] == 1
    assert row["recipient_seconds_since_previous_attempt"] == 86401


def test_rejected_observation_does_not_mutate_network_or_context():
    state, control = NetworkFeatureState(), NetworkFeatureState()
    first = event(1, 1, 3)
    state.observe(first)
    control.observe(first)
    for bad in [first, event(2, 2, 3, seconds=0), event(2, 2, 3).model_copy(update={"stream_id": UUID(int=999)})]:
        with pytest.raises(ValueError):
            state.observe(bad)
    assert state.observe(event(2, 2, 3)) == control.observe(event(2, 2, 3))


def test_account_identifiers_are_only_keys_and_future_events_do_not_change_saved_features():
    state, renamed = NetworkFeatureState(), NetworkFeatureState()
    events = [event(1, 1, 3), event(2, 2, 3), event(3, 3, 1), event(4, 1, 3)]
    before = []
    for e in events:
        row = state.observe(e)
        before.append(dict(row))
        other = e.model_copy(
            update={
                "source_account_id": UUID(int=e.source_account_id.int + 50),
                "target_account_id": UUID(int=e.target_account_id.int + 50),
            }
        )
        assert row == renamed.observe(other)
    state.observe(event(5, 4, 3, 9999999999999))
    assert before[0]["recipient_incoming_count_1d"] == 0
    assert before[-1]["recipient_incoming_count_1d"] == 2
