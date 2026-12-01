from scripts.phase2.quality_development import labelled_partition, select_candidate


def result(candidate, tp, fp, threshold, feasible=True, audit_recall=0.0):
    return {
        "candidate_id": candidate,
        "validation": {
            "feasible": feasible,
            "threshold": threshold,
            "metrics": {"confusion_matrix": [[100 - fp, fp], [10 - tp, tp]], "recall": tp / 10},
        },
        "development_audit": {"recall": audit_recall},
    }


def test_candidate_selection_uses_validation_and_ignores_exposed_test_audit():
    records = [result("worse", 1, 0, 0.9, audit_recall=1.0), result("better", 3, 0, 0.8, audit_recall=0.0)]
    assert select_candidate(records) == "better"
    records[0]["development_audit"]["recall"] = 0.0
    records[1]["development_audit"]["recall"] = 1.0
    assert select_candidate(records) == "better"


def test_no_feasible_candidate_is_not_published_as_winner():
    assert select_candidate([result("bad", 9, 1, 0.1, feasible=False)]) is None


def test_candidate_ties_use_false_positives_then_threshold_then_frozen_order():
    assert (
        select_candidate([result("fp", 3, 1, 0.99), result("clean", 3, 0, 0.8), result("higher", 3, 0, 0.9)])
        == "higher"
    )
    assert select_candidate([result("first", 3, 0, 0.9), result("second", 3, 0, 0.9)]) == "first"


def test_training_and_threshold_selection_use_only_known_observed_labels():
    truth = {
        "a": {"observed_label": True, "is_fraud": False},
        "b": {"observed_label": None, "is_fraud": True},
        "c": {"observed_label": False, "is_fraud": True},
    }
    part = labelled_partition(
        ["a", "b", "c"], {"a": {"amount": 10}, "b": {"amount": 20}, "c": {"amount": 30}}, truth, ["amount"]
    )
    assert part["event_ids"] == ["a", "c"]
    assert part["labels"] == [True, False]
    assert part["x"] == [[10], [30]]
    assert part["omitted_missing_labels"] == ["b"]


def test_frozen_candidates_preserve_all_ten_exposed_probe_configurations():
    from scripts.phase2.quality_development import candidate_configs

    configs = candidate_configs()
    assert len(configs) == 10
    assert {row["feature_version"] for row in configs} == {"features.v2", "features.v3"}
    expected = [(15, 1, None), (31, 1, None), (63, 1, None), (31, 10, None), (31, 1, "balanced")]
    for offset in (0, 5):
        assert [
            (
                row["parameters"]["max_leaf_nodes"],
                row["parameters"]["l2_regularization"],
                row["parameters"]["class_weight"],
            )
            for row in configs[offset : offset + 5]
        ] == expected
    assert all(
        row["parameters"]["max_iter"] == 250
        and row["parameters"]["learning_rate"] == 0.05
        and row["parameters"]["early_stopping"] is False
        and row["parameters"]["random_state"] == 42
        for row in configs
    )


def test_source_loader_refuses_non_development_seed_before_feature_read(tmp_path):
    import json

    import pytest

    from scripts.phase2.quality_development import load_development

    folder = tmp_path / "n30000-seed42" / "dataset"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"config": {"generator": {"seed": 9001, "n": 30000}}}))
    with pytest.raises(ValueError, match="only exposed"):
        load_development(tmp_path)


def test_runner_freezes_before_fit_and_reloads_in_fresh_process(tmp_path, monkeypatch):
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier

    from scripts.phase2 import quality_development as runner

    config = runner.candidate_configs()[0]
    config["parameters"]["max_iter"] = 3
    labels = [False] * 50 + [True] * 50
    matrix = np.zeros((100, len(runner.FEATURE_NAMES)))
    matrix[50:, 0] = 100.0

    def part(prefix, values):
        return {
            "x": matrix.copy(),
            "labels": values,
            "event_ids": [f"{prefix}-{i}" for i in range(100)],
            "omitted_missing_labels": [],
        }

    parts = {
        "features.v2": {
            "train": part("train", labels),
            "validation": part("validation", labels),
            "test": part("test", [not label for label in labels]),
        }
    }
    output = tmp_path / "run"
    original = HistGradientBoostingClassifier.fit

    def checked_fit(model, x, y, **kwargs):
        assert (output / "requested-config.json").is_file()
        assert (output / "frozen.json").is_file()
        assert y == labels
        return original(model, x, y, **kwargs)

    monkeypatch.setattr(runner, "candidate_configs", lambda: [config])
    monkeypatch.setattr(runner, "load_development", lambda base: (parts, []))
    monkeypatch.setattr(HistGradientBoostingClassifier, "fit", checked_fit)
    result = runner.run(output)
    assert result["status"] == "succeeded"
    assert result["selected_candidate"] == config["candidate_id"]
    assert result["reload_verification"]["fresh_process"] is True
    assert result["reload_verification"]["candidates"][0]["max_abs_error"] == 0.0
    assert result["development_audit"]["metrics"]["recall"] == 0.0
    assert result["development_audit"]["metrics"]["false_positive_rate"] == 1.0
