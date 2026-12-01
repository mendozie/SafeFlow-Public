import json

import numpy as np
import pytest

from safeflow.access_generator import AccessGeneratorConfig, generate_access
from safeflow.order_ablation import full_interval_split
from scripts.phase2.access_development import case_temporal_split
from scripts.phase2.order_datasets import save_dataset, verify_archive


def test_saved_matrix_preserves_event_label_case_and_partition_alignment(tmp_path):
    config = AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2)
    dataset = generate_access(config)
    original = case_temporal_split(
        [e.model_dump(mode="json") for e in dataset.events],
        [t.model_dump(mode="json") for t in dataset.truth],
        dataset.event_case_ids,
    )
    split = full_interval_split(dataset)
    record = save_dataset(tmp_path, "illustrative", config, dataset, original, split)
    directory = tmp_path / record["path"]
    with np.load(directory / "matrix.npz", allow_pickle=False) as matrix:
        assert matrix["X"].shape == (600, 259)
        assert matrix["X"].dtype == np.float64
        assert matrix["event_ids"].tolist() == [str(e.event_id) for e in dataset.events]
        assert matrix["case_ids"].tolist() == [dataset.event_case_ids[str(e.event_id)] for e in dataset.events]
        assert matrix["is_fraud"].tolist() == [int(t.is_fraud) for t in dataset.truth]
        assert matrix["observed_labels"].tolist() == [int(t.observed_label) for t in dataset.truth]
        assert matrix["X"][0, 0] == dataset.events[0].money.minor / 100
        membership = {eid: part for part, ids in split["parts"].items() for eid in ids}
        assert matrix["part"].tolist() == [membership.get(str(e.event_id), "excluded") for e in dataset.events]
    schema = json.loads((directory / "schema.json").read_text())
    assert schema["feature_version"] == "features.v5-seq4"
    assert len(schema["feature_names"]) == 259
    assert record["rows"] == 600
    assert sum(record["part_counts"].values()) == 600
    assert record["archive_hash_match"] is None
    from safeflow.experiment import digest

    assert record["file_hashes"]["matrix.npz"] == digest(directory / "matrix.npz")
    repeated = save_dataset(tmp_path / "repeat", "illustrative", config, dataset, original, split, archive=directory)
    assert repeated["archive_hash_match"]["matched"] is True
    with pytest.raises(FileExistsError):
        save_dataset(tmp_path, "illustrative", config, dataset, original, split)
    dataset.truth = list(reversed(dataset.truth))
    with pytest.raises(ValueError, match="align"):
        save_dataset(tmp_path / "misaligned", "illustrative", config, dataset, original, split)


def test_archive_match_checks_exact_bytes_and_stops_on_mismatch(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    names = (
        "events.jsonl",
        "truth.jsonl",
        "case-plans.jsonl",
        "observations.jsonl",
        "world.json",
        "clean-events.jsonl",
        "clean-observations.jsonl",
        "case-ids.json",
        "config.json",
    )
    for name in names:
        (old / name).write_text("{}\n", encoding="utf-8")
        (new / name).write_text("{}\n", encoding="utf-8")
    match = verify_archive(new, old)
    assert match["matched"] is True
    assert set(match["files"]) == set(names)
    (new / "events.jsonl").write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="archive.*events.jsonl"):
        verify_archive(new, old)
    assert (old / "events.jsonl").read_text() == "{}\n"
