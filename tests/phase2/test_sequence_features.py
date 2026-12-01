from uuid import UUID

import pytest

from safeflow.sequence_features import SEQUENCE_FEATURE_NAMES, sequence_feature_rows
from tests.phase2.test_network_features import event


def test_lags_are_previous_source_snapshots_with_null_padding_and_age():
    events = [event(1, 1, 3, 10000, 10), event(2, 2, 3, 90000, 12), event(3, 1, 3, 20000, 20)]
    rows = sequence_feature_rows(events, [])
    assert rows[2].get("lag_1_amount_rub") == 100
    assert rows[2]["lag_1_count_1h"] == 0
    assert rows[2]["lag_1_age_seconds"] == 10
    assert rows[2]["lag_1_seconds_since_login"] is None
    assert rows[2]["lag_1_login_unknown"] == 1
    assert rows[2]["lag_2_amount_rub"] is None
    assert rows[1]["lag_1_amount_rub"] is None
    assert tuple(rows[0]) == SEQUENCE_FEATURE_NAMES
    assert len(rows[0]) == 259


def test_streams_keep_separate_base_and_lag_history():
    first = event(1, 1, 3)
    other = event(1, 1, 3).model_copy(update={"stream_id": UUID(int=200)})
    last = event(2, 1, 3)
    rows = sequence_feature_rows([first, other, last], [])
    assert rows[1]["count_1h"] == 0
    assert rows[1]["lag_1_amount_rub"] is None
    assert rows[2]["count_1h"] == 1
    assert rows[2]["lag_2_amount_rub"] is None


def test_future_and_renamed_identifiers_cannot_change_snapshots():
    events = [event(i, 1, 3, seconds=i * 10) for i in range(1, 7)]
    rows = sequence_feature_rows(events, [])
    assert rows[:2] == sequence_feature_rows(events[:2], [])
    renamed = [
        item.model_copy(
            update={
                "event_id": UUID(int=2000 + i),
                "stream_id": UUID(int=201),
                "source_account_id": UUID(int=21),
                "target_account_id": UUID(int=23),
            }
        )
        for i, item in enumerate(events)
    ]
    assert rows == sequence_feature_rows(renamed, [])
    assert rows[5]["lag_4_age_seconds"] == 40
    assert rows[5]["lag_4_count_1h"] == 1


def test_chronology_and_duplicate_events_rejected():
    with pytest.raises(ValueError, match="time|sequence"):
        sequence_feature_rows([event(2, 1, 3), event(1, 1, 3)], [])
    with pytest.raises(ValueError, match="duplicate"):
        sequence_feature_rows([event(1, 1, 3)] * 2, [])
