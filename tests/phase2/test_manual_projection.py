"""Literal default-bank inputs, independent of generator context flags."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from safeflow.contracts import Money, ObservedEvent
from safeflow.manual_projection import manual_feature_rows, manual_observations


def attempt(seq, amount, *, source=2, target=3, clock=None):
    return ObservedEvent(
        stream_id=UUID(int=1),
        event_id=UUID(int=100 + seq),
        event_seq=seq,
        occurred_at=clock or datetime(2026, 10, 9, 10, tzinfo=UTC),
        source_account_id=UUID(int=source),
        target_account_id=UUID(int=target),
        money=Money(amount_minor=str(amount)),
        # Generator knowledge is unavailable to an ordinary manual request.
        recipient_new=False,
        device_changed=True,
    )


def test_manual_rows_use_all_prior_attempts_and_native_unknown_device():
    events = [attempt(1, 600_000), attempt(2, 700_000, target=4), attempt(3, 10_000)]
    rows = manual_feature_rows(events)
    assert rows == [
        {
            "amount_rub": amount,
            "count_1h": count,
            "sum_1h_rub": total,
            "count_1d": count,
            "sum_1d_rub": total,
            "count_7d": count,
            "sum_7d_rub": total,
            "recipient_new": fresh,
            "device_changed": 0.0,
            "recipient_unknown": 0.0,
            "device_unknown": 1.0,
            "night": 0.0,
        }
        for amount, count, total, fresh in [
            (6000.0, 0.0, 0.0, 1.0),
            (7000.0, 1.0, 6000.0, 1.0),
            (100.0, 2.0, 13000.0, 0.0),
        ]
    ]


def test_projection_rejects_stream_mix_before_inventing_recipient_history():
    other_world = attempt(2, 10_000).model_copy(update={"stream_id": UUID(int=20)})
    with pytest.raises(ValueError, match="one stream"):
        manual_observations([attempt(1, 10_000), other_world])


def test_projection_rejects_reversed_same_clock_attempts():
    with pytest.raises(ValueError, match="time and sequence"):
        manual_observations([attempt(2, 10_000), attempt(1, 10_000)])


def test_projection_rejects_duplicate_event_with_new_sequence():
    duplicate = attempt(2, 10_000).model_copy(update={"event_id": attempt(1, 10_000).event_id})
    with pytest.raises(ValueError, match="duplicate event"):
        manual_observations([attempt(1, 10_000), duplicate])


def test_projection_preserves_identity_and_input_and_is_causal_per_sender():
    prefix = (attempt(1, 10_000), attempt(2, 90_000, source=8), attempt(3, 20_000))
    before = [event.model_dump() for event in prefix]
    projected = manual_observations(prefix)
    assert [event.recipient_new for event in projected] == [True, True, False]
    assert [event.device_changed for event in projected] == [None, None, None]
    assert [event.model_dump() for event in prefix] == before
    for original, public in zip(prefix, projected, strict=True):
        assert public.model_dump(exclude={"recipient_new", "device_changed"}) == original.model_dump(
            exclude={"recipient_new", "device_changed"}
        )
    rows = manual_feature_rows(iter(prefix))
    assert [(row["count_1h"], row["sum_1h_rub"]) for row in rows] == [(0, 0), (0, 0), (1, 100)]
    extended = manual_feature_rows([*prefix, attempt(4, 50_000)])
    assert extended[:3] == rows


def test_old_recipient_attempt_survives_amount_window_eviction():
    rows = manual_feature_rows([attempt(1, 10_000), attempt(2, 20_000, clock=datetime(2026, 10, 17, 10, tzinfo=UTC))])
    assert rows[1]["recipient_new"] == 0
    assert rows[1]["count_7d"] == 0
    assert rows[1]["sum_7d_rub"] == 0


def test_projection_revalidates_bypass_input_and_rejects_private_fields():
    with pytest.raises(ValueError):
        manual_observations([attempt(1, 10_000).model_copy(update={"event_seq": 0})])
    with pytest.raises(ValueError):
        manual_observations([{**attempt(1, 10_000).model_dump(), "is_fraud": True}])
    assert manual_feature_rows([]) == []
