import numpy as np
import pytest
from sklearn.pipeline import Pipeline

from safeflow.features import FEATURE_NAMES
from safeflow.modeling import choose_threshold, fit_candidate, load_artifact, predict_scores, save_artifact


def row(amount=0.0, **values):
    result = dict.fromkeys(FEATURE_NAMES, 0.0)
    result["amount_rub"] = float(amount)
    result.update(values)
    return result


def training_rows():
    return [row(value) for value in (1, 2, 3, 4, 100, 101, 102, 103)]


def test_logistic_learns_and_preserves_training_scaler_after_prediction():
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    assert isinstance(model, Pipeline)
    low, high = predict_scores(model, [row(1), row(100)])
    assert low < 0.5 < high
    mean = model.named_steps["scaler"].mean_.copy()
    predict_scores(model, [row(1_000_000)])
    np.testing.assert_array_equal(model.named_steps["scaler"].mean_, mean)
    assert mean[0] == 52.0


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: {**r, "scenario": 1},
        lambda r: {k: v for k, v in r.items() if k != "night"},
        lambda r: {**r, "amount_rub": float("nan")},
        lambda r: {**r, "count_1h": "3"},
        lambda r: {**r, "device_unknown": True},
    ],
)
def test_training_rejects_wrong_shape_nonfinite_and_coerced_features(mutate):
    rows = training_rows()
    rows[0] = mutate(rows[0])
    with pytest.raises(ValueError):
        fit_candidate("logistic", rows, [False] * 4 + [True] * 4)


def test_hybrid_explicitly_retains_rules_and_unknown_indicators():
    rows = [row(rule_score=0.0, device_unknown=0.0)] * 4 + [row(rule_score=1.0, device_unknown=1.0)] * 4
    model = fit_candidate("hybrid", rows, [False] * 4 + [True] * 4)
    assert model.safeflow_feature_names == (*FEATURE_NAMES, "rule_score")
    assert model.named_steps["scaler"].n_features_in_ == 13
    low, high = predict_scores(model, [rows[0], rows[-1]])
    assert low < high


def test_random_forest_uses_fixed_bounded_candidate_and_seed():
    rows = training_rows() * 3
    labels = ([False] * 4 + [True] * 4) * 3
    first = fit_candidate("random_forest", rows, labels, seed=43)
    second = fit_candidate("random_forest", rows, labels, seed=43)
    assert first.named_steps["classifier"].get_params()["n_estimators"] == 100
    assert first.named_steps["classifier"].get_params()["n_jobs"] == 1
    assert predict_scores(first, rows) == predict_scores(second, rows)
    assert predict_scores(first, [row(1)])[0] < predict_scores(first, [row(100)])[0]


@pytest.mark.parametrize(
    "name,labels",
    [
        ("unknown", [False] * 4 + [True] * 4),
        ("logistic", [False] * 7 + [2]),
        ("logistic", [False] * 7 + ["true"]),
        ("logistic", [False] * 7 + [None]),
        ("logistic", [False] * 8),
        ("logistic", [False, True]),
    ],
)
def test_fit_rejects_unknown_candidate_and_invalid_training_labels(name, labels):
    with pytest.raises(ValueError):
        fit_candidate(name, training_rows(), labels)


def test_threshold_maximizes_recall_under_validation_false_positive_budget():
    result = choose_threshold([False, False, True, True], [0.1, 0.6, 0.5, 0.9], max_fpr=0.0)
    assert result["threshold"] == 0.9
    assert result["recall"] == 0.5
    assert result["false_positive_rate"] == 0.0
    assert result["confusion_matrix"] == [[2, 0], [1, 1]]


def test_threshold_ties_prefer_lower_fpr_then_higher_threshold_and_no_flags():
    result = choose_threshold([True, False, False], [0.8, 0.5, 0.1], max_fpr=1.0)
    assert result["threshold"] == 0.8
    assert result["false_positive_rate"] == 0.0
    tied = choose_threshold([True, False], [0.5, 0.5], max_fpr=0.0)
    assert tied["threshold"] == np.nextafter(0.5, np.inf)
    assert tied["flagged_rows"] == 0
    assert tied["no_positive_predictions"] is True


@pytest.mark.parametrize(
    "scores,budget",
    [
        ([0.1, float("nan")], 0.05),
        ([0.1, float("inf")], 0.05),
        ([0.1, True], 0.05),
        ([0.1, 0.2], -0.1),
        ([0.1, 0.2], 1.1),
        ([0.1, 0.2], True),
    ],
)
def test_threshold_rejects_invalid_scores_and_budget(scores, budget):
    with pytest.raises(ValueError):
        choose_threshold([False, True], scores, max_fpr=budget)


def test_artifact_preserves_full_pipeline_manifest_and_prediction_parity(tmp_path):
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    before = predict_scores(model, training_rows())
    manifest = save_artifact(model, tmp_path / "artifact", metadata={"threshold": 0.6})
    assert manifest["feature_names"] == list(FEATURE_NAMES)
    assert manifest["metadata"]["threshold"] == 0.6
    restored = load_artifact(tmp_path / "artifact")
    np.testing.assert_allclose(predict_scores(restored, training_rows()), before, atol=1e-12, rtol=0)
    np.testing.assert_array_equal(restored.named_steps["scaler"].mean_, model.named_steps["scaler"].mean_)


@pytest.mark.parametrize("tamper", ["hash", "artifact_version", "feature_version", "feature_names", "package_versions"])
def test_artifact_rejects_tampering_before_joblib_load(tmp_path, monkeypatch, tamper):
    import json

    import joblib

    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    directory = tmp_path / "artifact"
    save_artifact(model, directory)
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text())
    if tamper == "hash":
        (directory / "pipeline.joblib").write_bytes(b"tampered")
    else:
        manifest[tamper] = "incompatible"
        path.write_text(json.dumps(manifest))

    def forbidden_load(*args, **kwargs):
        pytest.fail("joblib.load must not receive an incompatible artifact")

    monkeypatch.setattr(joblib, "load", forbidden_load)
    with pytest.raises(ValueError):
        load_artifact(directory)


def test_artifact_save_refuses_overwriting_existing_directory(tmp_path):
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    save_artifact(model, tmp_path)
    original = (tmp_path / "pipeline.joblib").read_bytes()
    with pytest.raises(ValueError):
        save_artifact(model, tmp_path)
    assert (tmp_path / "pipeline.joblib").read_bytes() == original


def test_threshold_budget_is_exact_rational_constraint():
    labels = [False] * 10 + [True]
    scores = [0.8] * 7 + [0.1] * 3 + [0.8]
    # The supplied decimal budget lies below the exact rational rate 7/10.
    result = choose_threshold(labels, scores, max_fpr=np.nextafter(0.7, 0.0))
    assert result["flagged_rows"] == 0


def test_threshold_does_not_round_rational_fpr_down_to_budget():
    result = choose_threshold([False, False, False, True], [0.8, 0.1, 0.1, 0.8], max_fpr=0.3333333333333333)
    assert result["flagged_rows"] == 0


def test_artifact_records_full_estimator_and_preprocessing_configuration(tmp_path):
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4, seed=44)
    manifest = save_artifact(model, tmp_path)
    params = manifest["pipeline_parameters"]
    assert params["scaler"]["with_mean"] is True
    assert params["classifier"]["max_iter"] == 2000
    assert params["classifier"]["random_state"] == 44
    assert params["classifier"]["C"] == 1.0
    assert params["classifier"]["solver"] == "lbfgs"


def test_failed_convergence_is_not_published_as_fitted_candidate(monkeypatch):
    import warnings

    from sklearn.exceptions import ConvergenceWarning
    from sklearn.linear_model import LogisticRegression

    def nonconvergent_fit(*args, **kwargs):
        warnings.warn("failed convergence", ConvergenceWarning)

    monkeypatch.setattr(LogisticRegression, "fit", nonconvergent_fit)
    with pytest.raises(ConvergenceWarning):
        fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)


def test_model_schema_cannot_be_replaced_with_hidden_input():
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    model.safeflow_feature_names = ("scenario",) * len(FEATURE_NAMES)
    with pytest.raises(ValueError):
        predict_scores(model, [{"scenario": 0.0}])


def test_invalid_metadata_is_rejected_before_writing_artifact(tmp_path):
    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    directory = tmp_path / "artifact"
    with pytest.raises(ValueError):
        save_artifact(model, directory, metadata={"threshold": float("nan")})
    assert not directory.exists()


def test_loaded_pipeline_parameters_must_match_manifest(tmp_path):
    import json

    model = fit_candidate("logistic", training_rows(), [False] * 4 + [True] * 4)
    save_artifact(model, tmp_path)
    path = tmp_path / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["pipeline_parameters"]["classifier"]["C"] = 9.0
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        load_artifact(tmp_path)


@pytest.mark.parametrize("score", [-0.1, 1.1])
def test_probability_threshold_rejects_scores_outside_unit_interval(score):
    with pytest.raises(ValueError):
        choose_threshold([False, True], [0.5, score])
