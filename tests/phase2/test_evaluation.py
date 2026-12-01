from datetime import UTC, datetime, timedelta

import pytest

from safeflow.evaluation import classification_metrics, signal_summary, temporal_split


def records():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    events = [
        {"event_id": str(i), "occurred_at": (start + timedelta(minutes=i)).isoformat(), "event_seq": i + 1}
        for i in range(20)
    ]
    truth = [{"event_id": str(i), "is_fraud": bool(i % 2), "episode_id": None} for i in range(20)]
    return events, truth


def test_time_split_keeps_timestamp_group_and_purges_crossing_episode():
    events, truth = records()
    events[12]["occurred_at"] = events[11]["occurred_at"]
    truth[12]["episode_id"] = truth[13]["episode_id"] = "boundary-episode"
    result = temporal_split(events, truth)
    assert result["parts"] == {
        "train": [str(i) for i in range(12)],
        "validation": ["14", "15"],
        "test": ["16", "17", "18", "19"],
    }
    assert result["excluded"] == [
        {"event_id": "12", "reason": "episode_crosses_time_boundary"},
        {"event_id": "13", "reason": "episode_crosses_time_boundary"},
    ]


def test_unusable_class_split_fails_instead_of_random_fallback():
    events, truth = records()
    for row in truth[16:]:
        row["is_fraud"] = False
    with pytest.raises(ValueError, match="both classes.*test"):
        temporal_split(events, truth)


@pytest.mark.parametrize("damage", ["truth_order", "duplicate", "time", "sequence", "length", "naive"])
def test_split_rejects_misaligned_or_unordered_records(damage):
    events, truth = records()
    if damage == "truth_order":
        truth[0], truth[1] = truth[1], truth[0]
    elif damage == "duplicate":
        events[1]["event_id"] = truth[1]["event_id"] = events[0]["event_id"]
    elif damage == "time":
        events[0]["occurred_at"] = events[3]["occurred_at"]
    elif damage == "sequence":
        events[1]["event_seq"] = events[0]["event_seq"]
    elif damage == "length":
        truth.pop()
    else:
        events[0]["occurred_at"] = "2026-01-01T00:00:00"
    with pytest.raises(ValueError):
        temporal_split(events, truth)


def test_metrics_use_frozen_flags_and_nonprobability_scores():
    decisions = [{"flagged": flag, "score": score} for flag, score in [(False, 0), (True, 1), (True, 2), (False, 0)]]
    metrics = classification_metrics([False, False, True, True], decisions)
    assert metrics["confusion_matrix"] == [[1, 1], [1, 1]]
    assert metrics["precision"] == metrics["recall"] == 0.5
    assert metrics["average_precision"] == 0.75
    assert metrics["roc_auc"] == 0.625
    assert metrics["fraud_rows"] == 2


@pytest.mark.parametrize("targets", [[], [False, False], [True, True]])
def test_degenerate_group_metrics_are_explicit_and_json_safe(targets):
    metrics = classification_metrics(targets, [{"flagged": False, "score": 0} for _ in targets])
    assert metrics["average_precision"] is None
    assert metrics["roc_auc"] is None
    assert metrics["precision"] == 0
    assert metrics["no_positive_predictions"] is True
    assert metrics["zero_division_policy"] == "0; undefined ranking metrics are null"


def test_signal_summary_distinguishes_missing_from_false_by_class():
    events = [
        {"recipient_new": True, "device_changed": None},
        {"recipient_new": False, "device_changed": False},
        {"recipient_new": None, "device_changed": True},
    ]
    truth = [{"is_fraud": True}, {"is_fraud": False}, {"is_fraud": False}]
    summary = signal_summary(events, truth)
    assert summary["recipient_new"] == {
        "fraud": {"true": 1, "false": 0, "unknown": 0},
        "legitimate": {"true": 0, "false": 1, "unknown": 1},
    }
    assert summary["device_changed"]["fraud"]["unknown"] == 1
