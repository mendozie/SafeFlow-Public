from datetime import UTC, datetime
from uuid import UUID

import pytest

from safeflow.contracts import Money, ObservedEvent, Truth
from safeflow.quality_metrics import supplemental_metrics


def sample():
    events, truth, decisions = [], [], []
    for index, (amount, fraud, flagged) in enumerate(
        [(900, True, True), (100, True, False), (50, False, True), (50, False, False)]
    ):
        event_id = UUID(int=index + 1)
        events.append(
            ObservedEvent(
                stream_id=UUID(int=50),
                event_id=event_id,
                event_seq=index + 1,
                occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                source_account_id=UUID(int=51),
                target_account_id=UUID(int=52),
                money=Money(amount_minor=str(amount)),
                recipient_new=False,
                device_changed=False,
            )
        )
        truth.append(
            Truth(
                event_id=event_id,
                is_fraud=fraud,
                scenario="ato" if fraud else "legitimate",
                episode_id=UUID(int=60) if fraud else None,
                legitimate_kind=None if fraud else "routine",
            )
        )
        decisions.append({"event_id": str(event_id), "score": index, "flagged": flagged})
    return events, truth, decisions


def test_amount_recall_counts_attempt_amounts_not_number_of_flags():
    result = supplemental_metrics(*sample())
    assert result["fraud_amount_recall"] == 0.9
    assert result["flagged_fraud_amount_minor"] == "900"
    assert result["fraud_amount_minor"] == "1000"


def test_false_alerts_are_normalized_to_legitimate_attempts():
    result = supplemental_metrics(*sample())
    assert result["false_alerts_per_1000_legitimate"] == 500
    assert result["false_alerts"] == 1
    assert result["legitimate_rows"] == 2


def test_episode_recall_counts_each_episode_once_when_any_attempt_is_flagged():
    events, truth, decisions = sample()
    result = supplemental_metrics(events, truth, decisions)
    assert result["fraud_episode_recall"] == 1
    assert result["fraud_episodes"] == result["flagged_fraud_episodes"] == 1
    truth[1] = truth[1].model_copy(update={"episode_id": UUID(int=61)})
    assert supplemental_metrics(events, truth, decisions)["fraud_episode_recall"] == 0.5


def test_scenario_and_legitimate_kind_diagnostics_keep_denominators():
    result = supplemental_metrics(*sample())
    assert result["by_fraud_scenario"]["ato"] == {"fraud_rows": 2, "flagged_fraud_rows": 1, "recall": 0.5}
    assert result["by_fraud_scenario"]["social_engineering"] == {
        "fraud_rows": 0,
        "flagged_fraud_rows": 0,
        "recall": None,
    }
    assert result["by_legitimate_kind"]["routine"] == {
        "legitimate_rows": 2,
        "false_alerts": 1,
        "false_positive_rate": 0.5,
    }


def test_unknown_signal_slices_distinguish_false_and_missing_and_include_empty_classes():
    events, truth, decisions = sample()
    events[0] = events[0].model_copy(update={"recipient_new": None})
    events[2] = events[2].model_copy(update={"recipient_new": None, "device_changed": None})
    result = supplemental_metrics(events, truth, decisions)["unknown_signal_slices"]
    assert (
        result["recipient_new"]
        == result["any_unknown"]
        == {
            "rows": 2,
            "fraud_rows": 1,
            "legitimate_rows": 1,
            "confusion_matrix": [[0, 1], [0, 1]],
            "recall": 1,
            "false_positive_rate": 1,
        }
    )
    assert result["device_changed"] == {
        "rows": 1,
        "fraud_rows": 0,
        "legitimate_rows": 1,
        "confusion_matrix": [[0, 1], [0, 0]],
        "recall": None,
        "false_positive_rate": 1,
    }


@pytest.mark.parametrize(
    "damage",
    [
        "truth_order",
        "decision_order",
        "duplicate",
        "truth_length",
        "decision_length",
        "flag_string",
        "flag_int",
        "truth_string",
        "bad_episode",
    ],
)
def test_invalid_alignment_or_labels_are_rejected_before_aggregation(damage):
    events, truth, decisions = sample()
    if damage == "truth_order":
        truth.reverse()
    elif damage == "decision_order":
        decisions.reverse()
    elif damage == "duplicate":
        events[1], truth[1], decisions[1] = events[0], truth[0], decisions[0]
    elif damage == "truth_length":
        truth.pop()
    elif damage == "decision_length":
        decisions.pop()
    elif damage == "flag_string":
        decisions[0]["flagged"] = "false"
    elif damage == "flag_int":
        decisions[0]["flagged"] = 1
    elif damage == "truth_string":
        truth[0] = truth[0].model_copy(update={"is_fraud": "false"})
    else:
        truth[0] = truth[0].model_copy(update={"episode_id": None})
    with pytest.raises(ValueError):
        supplemental_metrics(events, truth, decisions)


@pytest.mark.parametrize("indices", [[], [0, 1], [2, 3]])
def test_absent_classes_have_null_rates_and_json_safe_output(indices):
    import json

    records = sample()
    result = supplemental_metrics(*[[rows[i] for i in indices] for rows in records])
    json.dumps(result, allow_nan=False)
    if not indices or indices == [2, 3]:
        assert result["fraud_amount_recall"] is result["fraud_episode_recall"] is None
    if not indices or indices == [0, 1]:
        assert result["false_alerts_per_1000_legitimate"] is None
    assert result["unknown_signal_slices"]["any_unknown"]["recall"] is None
    assert result["unknown_signal_slices"]["any_unknown"]["false_positive_rate"] is None
