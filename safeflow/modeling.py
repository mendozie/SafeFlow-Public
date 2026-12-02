"""Train-only candidate pipelines and trusted local artifact transport."""

import hashlib
import io
import json
import math
import platform
import warnings
from fractions import Fraction
from importlib.metadata import version
from numbers import Real
from pathlib import Path

import joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from safeflow.evaluation import classification_metrics
from safeflow.features import FEATURE_NAMES, FEATURE_VERSION


def _matrix(rows, names):
    matrix = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(names):
            raise ValueError("exact feature schema required; labels and IDs are not features")
        values = [row[key] for key in names]
        if any(isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) for value in values):
            raise ValueError("features must be finite numbers, not booleans or strings")
        matrix.append(values)
    if not matrix:
        raise ValueError("nonempty feature rows required")
    return matrix


def _labels(labels, size):
    labels = list(labels)
    if len(labels) != size or any(type(value) not in (bool, int) or value not in (0, 1) for value in labels):
        raise ValueError("aligned binary labels required; omit unlabelled rows explicitly")
    if set(labels) != {0, 1}:
        raise ValueError("both label classes required")
    return labels


def fit_candidate(name: str, rows: list[dict[str, float]], labels: list[bool | int], seed: int = 42) -> Pipeline:
    """Fit on supplied training rows only; callers supply observed labels and omit missing labels."""
    if name not in ("logistic", "random_forest", "hybrid"):
        raise ValueError("unknown candidate")
    model = Pipeline(
        [("scaler", StandardScaler()), ("classifier", LogisticRegression(max_iter=2000, random_state=seed))]
    )
    if name == "random_forest":
        model = Pipeline(
            [
                (
                    "classifier",
                    RandomForestClassifier(
                        n_estimators=100, max_depth=8, min_samples_leaf=5, n_jobs=1, random_state=seed
                    ),
                )
            ]
        )
    model.safeflow_feature_names = (*FEATURE_NAMES, "rule_score") if name == "hybrid" else FEATURE_NAMES
    model.safeflow_candidate = name
    matrix = _matrix(rows, model.safeflow_feature_names)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(matrix, _labels(labels, len(matrix)))
    return model


def _model_schema(model):
    candidate = getattr(model, "safeflow_candidate", None)
    if not isinstance(model, Pipeline) or candidate not in ("logistic", "random_forest", "hybrid"):
        raise ValueError("a fitted SafeFlow candidate pipeline is required")
    names = (*FEATURE_NAMES, "rule_score") if candidate == "hybrid" else FEATURE_NAMES
    if getattr(model, "safeflow_feature_names", None) != names or getattr(model, "n_features_in_", None) != len(names):
        raise ValueError("model feature schema mismatch")
    return names


def predict_scores(model: Pipeline, rows: list[dict[str, float]]) -> list[float]:
    """Return positive-class scores without refitting preprocessing; calibration is not implied."""
    return model.predict_proba(_matrix(rows, _model_schema(model)))[:, 1].tolist()


def choose_threshold(labels: list[bool | int], scores: list[float], max_fpr: float = 0.05) -> dict:
    """Choose on validation only, maximizing recall, then minimizing FPR, then raising threshold."""
    scores = list(scores)
    if not scores or any(
        isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or not 0 <= value <= 1
        for value in scores
    ):
        raise ValueError("finite numerical scores within [0, 1] required")
    if (
        isinstance(max_fpr, bool)
        or not isinstance(max_fpr, Real)
        or not math.isfinite(max_fpr)
        or not 0 <= max_fpr <= 1
    ):
        raise ValueError("false-positive budget must be within [0, 1]")
    if not math.isfinite(math.nextafter(max(scores), math.inf)):
        raise ValueError("a finite no-flags threshold must exist above the maximum score")
    labels = _labels(labels, len(scores))
    pairs = sorted(zip(scores, labels, strict=True), reverse=True)
    negatives = len(labels) - sum(labels)
    best_threshold = math.nextafter(max(scores), math.inf)
    best_key = (0, 0, best_threshold)
    budget = Fraction(str(max_fpr))
    tp = fp = index = 0
    while index < len(pairs):
        threshold = pairs[index][0]
        while index < len(pairs) and pairs[index][0] == threshold:
            tp += int(pairs[index][1])
            fp += int(not pairs[index][1])
            index += 1
        key = (tp, -fp, threshold)
        if Fraction(fp, negatives) <= budget and key > best_key:
            best_key, best_threshold = key, threshold
    metrics = classification_metrics(labels, [{"score": score, "flagged": score >= best_threshold} for score in scores])
    return {"threshold": best_threshold, **metrics}


ARTIFACT_VERSION = "model.v2"


def _versions():
    return {
        "python": platform.python_version(),
        **{name: version(name) for name in ("numpy", "scipy", "scikit-learn", "joblib")},
    }


def save_artifact(model: Pipeline, directory: str | Path, metadata: dict | None = None) -> dict:
    """Save a locally trained candidate, including its fitted preprocessing."""
    _model_schema(model)
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("artifact metadata must be an object")
    parameters = {name: step.get_params(deep=False) for name, step in model.steps}
    json.dumps({"metadata": metadata, "parameters": parameters}, allow_nan=False)
    directory = Path(directory)
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError("artifact destination must be new or empty")
    directory.mkdir(parents=True, exist_ok=True)
    pipeline_path = directory / "pipeline.joblib"
    joblib.dump(model, pipeline_path)
    manifest = {
        "artifact_version": ARTIFACT_VERSION,
        "feature_version": FEATURE_VERSION,
        "feature_names": list(model.safeflow_feature_names),
        "candidate": model.safeflow_candidate,
        "package_versions": _versions(),
        "pipeline_parameters": parameters,
        "pipeline_sha256": hashlib.sha256(pipeline_path.read_bytes()).hexdigest(),
        "metadata": metadata or {},
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return manifest


def load_artifact(directory: str | Path) -> Pipeline:
    """Load only artifacts created by this trusted local experiment; hashes are not authentication."""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    return load_artifact_snapshot(manifest, (directory / "pipeline.joblib").read_bytes())


def load_artifact_snapshot(
    manifest: dict, pipeline_bytes: bytes, *, python_patch_upgrade: tuple[str, str] | None = None
) -> Pipeline:
    """Validate and deserialize a single in-memory snapshot from a trusted source."""
    if not isinstance(manifest, dict):
        raise ValueError("artifact manifest must be an object")
    if manifest.get("artifact_version") != ARTIFACT_VERSION or manifest.get("feature_version") != FEATURE_VERSION:
        raise ValueError("artifact or feature version mismatch")
    candidate = manifest.get("candidate")
    if candidate not in ("logistic", "random_forest", "hybrid"):
        raise ValueError("unknown candidate in artifact")
    names = (*FEATURE_NAMES, "rule_score") if candidate == "hybrid" else FEATURE_NAMES
    if manifest.get("feature_names") != list(names):
        raise ValueError("artifact feature schema mismatch")
    runtime = _versions()
    recorded = manifest.get("package_versions")
    if recorded != runtime:
        if (
            python_patch_upgrade is None
            or runtime["python"] != python_patch_upgrade[1]
            or recorded != {**runtime, "python": python_patch_upgrade[0]}
        ):
            raise ValueError("artifact package versions mismatch")
    if hashlib.sha256(pipeline_bytes).hexdigest() != manifest.get("pipeline_sha256"):
        raise ValueError("artifact checksum mismatch")
    model = joblib.load(io.BytesIO(pipeline_bytes))
    if (
        not isinstance(model, Pipeline)
        or getattr(model, "safeflow_feature_names", None) != names
        or getattr(model, "safeflow_candidate", None) != candidate
    ):
        raise ValueError("saved pipeline differs from manifest")
    _model_schema(model)
    if manifest.get("pipeline_parameters") != {name: step.get_params(deep=False) for name, step in model.steps}:
        raise ValueError("pipeline parameters differ from manifest")
    return model
