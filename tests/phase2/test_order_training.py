from scripts.phase2.order_training import select_candidates


def test_condition_selection_uses_worst_group_not_pooled_recall():
    records = [
        {
            "candidate_id": "pooled",
            "condition": "overlap",
            "validation": {
                "feasible": True,
                "threshold": 0.9,
                "by_group": {
                    "a": {"confusion_matrix": [[200, 0], [0, 10]]},
                    "b": {"confusion_matrix": [[200, 0], [9, 1]]},
                },
            },
        },
        {
            "candidate_id": "robust",
            "condition": "overlap",
            "validation": {
                "feasible": True,
                "threshold": 0.8,
                "by_group": {
                    "a": {"confusion_matrix": [[200, 0], [5, 5]]},
                    "b": {"confusion_matrix": [[200, 0], [5, 5]]},
                },
            },
        },
    ]
    assert select_candidates(records) == {"overlap": "robust"}


def test_infeasible_candidates_leave_condition_without_selection():
    assert select_candidates([{"candidate_id": "none", "condition": "overlap", "validation": {"feasible": False}}]) == {
        "overlap": None
    }


def test_trusted_artifact_roundtrip_preserves_train_only_columns_and_scores(tmp_path):
    import json
    import subprocess
    import sys

    import numpy as np
    import pytest

    from safeflow.experiment import write_json
    from scripts.phase2.order_training import ROOT, build_pipeline, save_candidate, verify_candidate

    x = np.asarray([[0.0, np.nan], [1.0, np.nan]] * 10)
    y = [0, 1] * 10
    model = build_pipeline("rf").fit(x, y)
    validation = np.asarray([[0.0, 9.0], [1.0, 3.0]])
    scores = model.predict_proba(validation)[:, 1]
    assert model.named_steps["observed_columns"].retained_indices_ == [0]
    directory = tmp_path / "candidates" / "tiny"
    record = save_candidate(
        directory,
        model,
        {"candidate_id": "tiny", "estimator": "rf", "feature_version": "test"},
        {"feasible": False, "threshold": 1.1},
        ["observed", "missing"],
        validation,
        scores,
    )
    verified = verify_candidate(directory, record["manifest_sha256"])
    assert verified["verified"] is True
    assert verified["max_abs_error"] == 0.0
    write_json(tmp_path / "candidates.json", [{"artifact": record}])
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase2.order_training", "--verify", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(process.stdout)["candidates"][0]["verified"] is True
    (directory / "pipeline.joblib").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="pipeline checksum mismatch"):
        verify_candidate(directory, record["manifest_sha256"])


def test_part_loading_keeps_excluded_and_test_rows_outside_training(tmp_path):
    import numpy as np

    from safeflow.experiment import write_json
    from safeflow.sequence_features import SEQUENCE_FEATURE_NAMES
    from scripts.phase2.order_training import load_part

    folder = tmp_path / "dataset"
    folder.mkdir()
    write_json(folder / "schema.json", {"feature_names": list(SEQUENCE_FEATURE_NAMES)})
    x = np.zeros((6, 259), dtype=np.float64)
    x[:, 0] = [1, 2, 101, 102, 201, 202]
    np.savez(
        folder / "matrix.npz",
        X=x,
        is_fraud=[0, 1] * 3,
        observed_labels=[0, 1] * 3,
        event_ids=["a", "b", "c", "d", "e", "f"],
        case_ids=["a", "b", "c", "d", "e", "f"],
        part=["train", "train", "test", "test", "excluded", "excluded"],
    )
    chunks, names = load_part(tmp_path, [{"path": "dataset", "seed": 1, "prevalence": "0.01"}], "train", 51)
    assert chunks[0]["x"][:, 0].tolist() == [1, 2]
    assert chunks[0]["event_ids"].tolist() == ["a", "b"]
    assert len(names) == 51


def test_real_saved_dataset_fits_and_audits_through_training_input_boundary(tmp_path):
    from safeflow.access_generator import AccessGeneratorConfig, generate_access
    from safeflow.order_ablation import full_interval_split
    from scripts.phase2.access_development import case_temporal_split
    from scripts.phase2.order_datasets import save_dataset
    from scripts.phase2.order_development import case_uncertainty
    from scripts.phase2.order_training import audit_candidate, fit_validation

    config = AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2)
    dataset = generate_access(config)
    original = case_temporal_split(
        [e.model_dump(mode="json") for e in dataset.events],
        [t.model_dump(mode="json") for t in dataset.truth],
        dataset.event_case_ids,
    )
    record = save_dataset(tmp_path, "illustrative", config, dataset, original, full_interval_split(dataset))
    candidate = fit_validation(
        tmp_path,
        {
            "candidate_id": "tiny-rf",
            "condition": "illustrative",
            "training_prevalence": "0.20",
            "feature_version": "features.v5",
            "estimator": "rf",
        },
        [record],
    )
    assert set(candidate["validation"]["by_group"]) == {"0.20:42"}
    audit = audit_candidate(tmp_path, candidate, [record], case_uncertainty)
    assert audit["by_group"]["0.20:42"]["metrics"]["rows"] == record["part_counts"]["test"]
    assert audit["by_group"]["0.20:42"]["uncertainty"]["repeats"] == 500
    assert (tmp_path / audit["path"]).exists()
