import json
import subprocess
import sys

import pytest

from safeflow.ml_experiment import run_models


def test_comparison_saves_train_validation_provenance_without_activation(tmp_path):
    result = run_models(tmp_path / "run", {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2"}}})
    assert set(result["models"]) == {"rules", "logistic", "random_forest", "hybrid"}
    assert result["activated"] is False
    folder = tmp_path / "run"
    split = json.loads((folder / "dataset/split.json").read_text())
    provenance = json.loads((folder / "training.json").read_text())
    assert set(provenance["train_ids"]) <= set(split["parts"]["train"])
    assert set(provenance["validation_ids"]) <= set(split["parts"]["validation"])
    assert not set(provenance["train_ids"]) & set(split["parts"]["test"])
    assert (folder / "report.html").exists()
    artifact = json.loads((folder / "artifacts/hybrid/manifest.json").read_text())
    settings = json.loads((folder / "config.json").read_text())
    assert artifact["metadata"]["rules"] == settings["experiment"]["rules"]
    assert (
        artifact["metadata"]["timezone_offset_minutes"]
        == settings["experiment"]["generator"]["timezone_offset_minutes"]
    )


def test_saved_comparison_reloads_and_recomputes_scores(tmp_path):
    from safeflow.ml_experiment import verify_models

    folder = tmp_path / "run"
    run_models(folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2"}}})
    assert verify_models(folder)["verified"] is True
    (folder / "logistic-predictions.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="checksum"):
        verify_models(folder)


def test_missing_labels_are_omitted_from_training_but_not_history(tmp_path):
    folder = tmp_path / "run"
    result = run_models(
        folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2", "label_missing_ratio": "0.3"}}}
    )
    provenance = json.loads((folder / "training.json").read_text())
    truth = [json.loads(line) for line in (folder / "dataset/truth.jsonl").read_text().splitlines()]
    assert result["rows"] == 600
    assert provenance["excluded_unknown_labels"]["train"] > 0
    unknown = {row["event_id"] for row in truth if row["observed_label"] is None}
    assert not unknown & set(provenance["train_ids"] + provenance["validation_ids"])
    assert len((folder / "dataset/features.jsonl").read_text().splitlines()) == 600


def test_untrainable_observed_labels_leave_a_failed_run_and_dataset(tmp_path):
    folder = tmp_path / "run"
    with pytest.raises(ValueError, match="both observed classes"):
        run_models(folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2", "label_missing_ratio": "1"}}})
    assert json.loads((folder / "status.json").read_text())["status"] == "failed"
    assert (folder / "dataset/truth.jsonl").exists()
    before = (folder / "status.json").read_bytes()
    with pytest.raises(FileExistsError):
        run_models(folder, {})
    assert (folder / "status.json").read_bytes() == before


def test_fresh_process_reload(tmp_path):
    folder = tmp_path / "run"
    run_models(folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2"}}})
    process = subprocess.run(
        [sys.executable, "-m", "safeflow.ml_experiment", "verify", "--run-dir", str(folder)],
        capture_output=True,
        text=True,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["max_score_difference"] <= 1e-12


def test_fit_and_threshold_use_available_labels_even_when_truth_is_opposite(tmp_path, monkeypatch):
    from safeflow import modeling
    from safeflow.features import FEATURE_NAMES

    fitted, tuned = [], []
    real_fit, real_threshold = modeling.fit_candidate, modeling.choose_threshold

    def observe_fit(name, rows, labels, seed=42):
        fitted.append((name, rows, labels))
        return real_fit(name, rows, labels, seed=seed)

    def observe_threshold(labels, scores, max_fpr=0.05):
        tuned.append(labels)
        return real_threshold(labels, scores, max_fpr=max_fpr)

    monkeypatch.setattr(modeling, "fit_candidate", observe_fit)
    monkeypatch.setattr(modeling, "choose_threshold", observe_threshold)
    folder = tmp_path / "run"
    run_models(folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2", "label_noise_ratio": "1"}}})
    truth = {
        row["event_id"]: row
        for row in [json.loads(line) for line in (folder / "dataset/truth.jsonl").read_text().splitlines()]
    }
    split = json.loads((folder / "dataset/split.json").read_text())
    train = [truth[eid]["observed_label"] for eid in split["parts"]["train"]]
    validation = [truth[eid]["observed_label"] for eid in split["parts"]["validation"]]
    assert all(t["is_fraud"] != t["observed_label"] for t in truth.values())
    for name, rows, labels in fitted:
        assert labels == train
        assert all(set(row) == set(FEATURE_NAMES) | ({"rule_score"} if name == "hybrid" else set()) for row in rows)
    assert len(fitted) == 3 and tuned == [validation] * 3


@pytest.mark.parametrize("target", ["validation", "artifact_threshold", "selection"])
def test_verification_recomputes_selection_semantics_beyond_checksums(tmp_path, target):
    from safeflow.experiment import digest, write_json
    from safeflow.ml_experiment import verify_models

    folder = tmp_path / "run"
    run_models(folder, {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2"}}})
    if target == "validation":
        name = "result.json"
        data = json.loads((folder / name).read_text())
        data["models"]["logistic"]["validation_metrics"]["average_precision"] = -1
    elif target == "artifact_threshold":
        name = "artifacts/logistic/manifest.json"
        data = json.loads((folder / name).read_text())
        data["metadata"]["threshold"] = -1
    else:
        name = "selection.json"
        data = json.loads((folder / name).read_text())
        data["activated"] = True
    write_json(folder / name, data)
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["hashes"][name] = digest(folder / name)
    write_json(folder / "manifest.json", manifest)
    status = json.loads((folder / "status.json").read_text())
    status["manifest_sha256"] = digest(folder / "manifest.json")
    write_json(folder / "status.json", status)
    with pytest.raises(ValueError):
        verify_models(folder)
