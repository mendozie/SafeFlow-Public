import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import numpy as np
import pytest
from pydantic import ValidationError

from probes.phase0.contract import FeatureState, Money, ObservedEvent, feature_rows
from probes.phase0.experiment import generate, load_artifact, run, temporal_split


@pytest.mark.parametrize("amount", [0, 100, 1.1, True, "0", "-1", "1.01", "01", "10000000000000"])
def test_money_rejects_lossy_or_noncanonical_input(amount):
    with pytest.raises(ValidationError):
        Money(amount_minor=amount)


def test_money_is_exact_and_currency_is_explicit():
    assert Money(amount_minor="9999999999999").minor == 9999999999999
    with pytest.raises(ValidationError):
        Money(amount_minor="1", currency="USD")


def test_ordered_history_excludes_current_and_later_equal_timestamp():
    events, _ = generate(20)
    source = events[0].source_account_id
    second = ObservedEvent.model_validate(
        {**events[1].model_dump(), "source_account_id": source, "target_account_id": events[0].target_account_id}
    )
    rows = feature_rows([events[0], second])
    assert rows[0][1:3] == [0, 0]
    assert rows[1][1:3] == [1, events[0].money.minor / 100]
    changed_future = second.model_copy(update={"money": Money(amount_minor="999999")})
    assert feature_rows([events[0], changed_future])[0] == rows[0]


def test_one_hour_window_boundary():
    events, _ = generate(20)
    a = events[0]
    b = ObservedEvent.model_validate(
        {**a.model_dump(), "event_id": uuid4(), "event_seq": 2, "occurred_at": a.occurred_at + timedelta(hours=1)}
    )
    c = ObservedEvent.model_validate(
        {
            **b.model_dump(),
            "event_id": uuid4(),
            "event_seq": 3,
            "occurred_at": b.occurred_at + timedelta(microseconds=1),
        }
    )
    rows = feature_rows([a, b, c])
    assert rows[1][1] == 1
    assert rows[2][1] == 1
    assert rows[2][2] == b.money.minor / 100


def test_duplicate_late_and_cross_stream_rejected():
    events, _ = generate(20)
    state = FeatureState()
    state.observe(events[1])
    for invalid in (events[1], events[0], events[2].model_copy(update={"stream_id": uuid4()})):
        with pytest.raises(ValueError):
            state.observe(invalid)


def test_timezone_and_truth_boundary():
    events, _ = generate(20)
    body = events[0].model_dump(mode="json")
    with pytest.raises(ValidationError):
        ObservedEvent.model_validate({**body, "occurred_at": "2026-01-01T00:00:00"})
    with pytest.raises(ValidationError):
        ObservedEvent.model_validate({**body, "is_fraud": True})
    shifted = ObservedEvent.model_validate({**body, "occurred_at": "2026-01-01T03:00:00+03:00"})
    assert shifted.occurred_at == datetime(2026, 1, 1, tzinfo=UTC)


def test_seed_size_zero_fraud_and_truth_independence():
    events, truth = generate(200, seed=17, fraud_ratio="0.055")
    events2, truth2 = generate(200, seed=17, fraud_ratio="0.055")
    assert events == events2 and truth == truth2
    assert len(events) == 200 and sum(t.is_fraud for t in truth) == 11
    changed_truth = [t.model_copy(update={"is_fraud": not t.is_fraud}) for t in truth]
    assert changed_truth != truth
    # Event-only boundary is exactly the same after relabelling the separate truth file.
    original = feature_rows([ObservedEvent.model_validate_json(e.model_dump_json()) for e in events])
    assert original == feature_rows(events2)
    assert not any(t.is_fraud for t in generate(200, fraud_ratio="0")[1])


def test_episode_crossing_time_cut_is_purged():
    events, truth = generate(200)
    episode = uuid4()
    truth[119] = truth[119].model_copy(update={"is_fraud": True, "episode_id": episode})
    truth[120] = truth[120].model_copy(update={"is_fraud": True, "episode_id": episode})
    split = temporal_split(events, truth)
    assert 119 not in split["train"] and 120 not in split["validation"]
    sets = [{truth[i].episode_id for i in indices if truth[i].episode_id} for indices in split.values()]
    assert not sets[0] & sets[1] and not sets[0] & sets[2] and not sets[1] & sets[2]


def test_full_pipeline_reloads_and_rejects_bad_artifact(tmp_path):
    folder = tmp_path / "experiment"
    result = run(folder, n=1000)
    assert result["reload_max_abs_difference"] == 0
    model = load_artifact(folder)
    x = np.load(folder / "features.npy")
    assert np.array_equal(model.predict_proba(x)[:, 1], np.load(folder / "reloaded.npy"))
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    original = path.read_text()
    manifest["feature_names"] = list(reversed(manifest["feature_names"]))
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="feature_names"):
        load_artifact(folder)
    path.write_text(original)
    with (folder / "pipeline.joblib").open("ab") as stream:
        stream.write(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        load_artifact(folder)
