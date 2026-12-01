"""Contract checks for the eight fixed issue #9 fits."""

import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from sklearn.base import BaseEstimator, ClassifierMixin

from safeflow.auth_features import AUTH_FEATURE_NAMES
from safeflow.experiment import digest
from scripts.phase4.issue9_models import build_new_pipeline, fit_one, new_candidate_configs, verify_new_candidate

PROTOCOL = json.loads(
    (Path(__file__).resolve().parents[2] / "configs/phase4/issue9-model-comparison-v1.json").read_text(encoding="utf-8")
)


def test_new_candidates_follow_preregistered_order_once_each():
    candidates = new_candidate_configs(PROTOCOL)
    assert [candidate["candidate_id"] for candidate in candidates] == PROTOCOL["training"]["fit_order"]
    assert len({candidate["candidate_id"] for candidate in candidates}) == 8
    assert [
        (candidate["condition"], candidate["representation"], candidate["estimator"]) for candidate in candidates
    ] == [
        ("capability", "fullauth", "catboost"),
        ("capability", "fullauth", "xgboost"),
        ("capability", "networkonly", "catboost"),
        ("capability", "networkonly", "xgboost"),
        ("access_overlap", "fullauth", "catboost"),
        ("access_overlap", "fullauth", "xgboost"),
        ("access_overlap", "networkonly", "catboost"),
        ("access_overlap", "networkonly", "xgboost"),
    ]


def test_protocol_order_rejects_unregistered_extra_fit():
    changed = json.loads(json.dumps(PROTOCOL))
    changed["training"]["fit_order"].append("capability-fullauth-catboost")
    with pytest.raises(ValueError, match="fit_order"):
        new_candidate_configs(changed)


class RecordingClassifier(ClassifierMixin, BaseEstimator):
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def fit(self, x, y):
        self.fit_x_ = np.asarray(x).copy()
        self.fit_y_ = np.asarray(y).copy()
        self.classes_ = np.array([0, 1])
        return self

    def predict_proba(self, x):
        self.predict_x_ = np.asarray(x).copy()
        return np.tile([0.4, 0.6], (len(x), 1))


@pytest.mark.parametrize("estimator", ["catboost", "xgboost"])
@pytest.mark.parametrize("representation,width", [("fullauth", 61), ("networkonly", 43)])
def test_pipeline_uses_fixed_parameters_and_train_only_observed_columns(monkeypatch, estimator, representation, width):
    module = types.ModuleType(estimator)
    setattr(module, "CatBoostClassifier" if estimator == "catboost" else "XGBClassifier", RecordingClassifier)
    monkeypatch.setitem(sys.modules, estimator, module)
    candidate = next(
        item
        for item in new_candidate_configs(PROTOCOL)
        if item["estimator"] == estimator and item["representation"] == representation
    )
    pipeline = build_new_pipeline(candidate, PROTOCOL)
    assert list(pipeline.named_steps) == ["numeric", "representation", "observed_columns", "classifier"]
    params = PROTOCOL["new_candidates"][estimator]["parameters"]
    expected = dict(params)
    if estimator == "xgboost":
        expected["missing"] = np.nan
    assert pipeline.named_steps["classifier"].kwargs == expected
    train = np.zeros((4, 61), dtype=np.float64)
    train[:, 0] = np.nan
    train[1, 1] = np.nan
    pipeline.fit(train, np.array([0, 1, 0, 1]))
    assert pipeline.named_steps["classifier"].fit_x_.shape == (4, width - 1)
    validation = train[:1].copy()
    validation[0, 0] = 7.0  # availability discovered only on validation must not add a column
    pipeline.predict_proba(validation)
    assert pipeline.named_steps["classifier"].predict_x_.shape == (1, width - 1)
    assert np.isnan(pipeline.named_steps["classifier"].fit_x_).any()


def test_pipeline_refuses_package_version_drift(monkeypatch):
    monkeypatch.setattr("scripts.phase4.issue9_models.importlib.metadata.version", lambda _package: "0.0.0")
    with pytest.raises(ValueError, match="package version"):
        build_new_pipeline(new_candidate_configs(PROTOCOL)[0], PROTOCOL)


@pytest.mark.parametrize("estimator,index", [("catboost", 0), ("xgboost", 1)])
def test_one_fit_freezes_validation_and_reloads_without_using_test(tmp_path, estimator, index):
    """A small synthetic matrix tests the artifact contract, never H3 data."""
    pytest.importorskip(estimator)
    records = []
    for prevalence in ("0.01", "0.05"):
        for seed in (83001, 83002, 83003):
            dataset_id = f"dev-capability-p{prevalence}-seed{seed}"
            directory = tmp_path / "h3" / "datasets" / dataset_id
            directory.mkdir(parents=True)
            matrix = np.zeros((8, 61), dtype=np.float64)
            matrix[:, 0] = np.nan
            matrix[:, 1] = np.array([0, 1, 0, 1, 0, 1, 0, 1])
            matrix[:, 2] = seed % 7
            np.savez_compressed(
                directory / "matrix.npz",
                X=matrix,
                part=np.array(["train"] * 4 + ["validation"] * 4),
                observed_labels=np.array([0, 1, 0, 1, 0, 1, 0, 1]),
                is_fraud=np.zeros(8, dtype=np.int64),
                event_ids=np.array([f"{dataset_id}:{index}" for index in range(8)]),
                case_ids=np.array([f"case:{dataset_id}:{index}" for index in range(8)]),
            )
            (directory / "schema.json").write_text(
                json.dumps({"feature_names": list(AUTH_FEATURE_NAMES)}), encoding="utf-8"
            )
            records.append(
                {
                    "dataset_id": dataset_id,
                    "condition": "capability",
                    "prevalence": prevalence,
                    "seed": seed,
                    "path": f"h3/datasets/{dataset_id}",
                    "file_hashes": {name: digest(directory / name) for name in ("matrix.npz", "schema.json")},
                }
            )
    candidate = new_candidate_configs(PROTOCOL)[index]
    protocol_path = Path(__file__).resolve().parents[2] / "configs/phase4/issue9-model-comparison-v1.json"
    result = fit_one(
        tmp_path,
        candidate,
        records,
        PROTOCOL,
        source_sha256={},
        protocol_sha256=digest(protocol_path),
    )
    directory = tmp_path / result["artifact"]["directory"]
    assert result["artifact"]["directory"] == f"candidates/capability-fullauth-{estimator}"
    assert (directory / "pipeline.joblib").is_file()
    assert (directory / "validation-predictions.jsonl").is_file()
    verification = verify_new_candidate(directory, result["artifact"]["manifest_sha256"], PROTOCOL)
    assert verification == {
        "candidate_id": candidate["candidate_id"],
        "verified": True,
        "rows": 24,
        "max_abs_error": 0.0,
    }
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["input_sha256"]) == {record["dataset_id"] for record in records}
    assert manifest["retained_indices"] == list(range(1, 61))
    assert manifest["validation_rows"] == 24
    with (directory / "validation-predictions.jsonl").open(encoding="utf-8") as stream:
        assert len(stream.readlines()) == 24
