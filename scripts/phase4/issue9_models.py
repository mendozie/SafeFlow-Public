"""Frozen CatBoost/XGBoost candidates for the issue #9 research run."""

import argparse
import hashlib
import importlib.metadata
import io
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer

from safeflow.auth_features import AUTH_FEATURE_NAMES
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from safeflow.research_selection import apply_operating_point, choose_grouped_operating_point
from scripts.phase2.access_development import ObservedTrainingColumns, as_float_matrix
from scripts.phase2.auth_training import AuthColumns, load_part

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/issue9-model-comparison-v1.json"


def new_candidate_configs(protocol):
    """Return exactly the preregistered fit schedule; reject any order drift."""
    expected = [
        {
            "candidate_id": f"{condition}-{representation}-{estimator}",
            "condition": condition,
            "representation": representation,
            "feature_version": protocol["source_h3"]["feature_version"],
            "estimator": estimator,
        }
        for condition in ("capability", "access_overlap")
        for representation in ("fullauth", "networkonly")
        for estimator in ("catboost", "xgboost")
    ]
    if protocol["training"]["fit_order"] != [item["candidate_id"] for item in expected]:
        raise ValueError("fit_order differs from eight preregistered candidates")
    if protocol["training"]["new_fits"] != len(expected):
        raise ValueError("new_fits differs from preregistered order")
    return expected


def build_new_pipeline(candidate, protocol):
    """Create the same H3 representation and train-only availability filter."""
    if candidate not in new_candidate_configs(protocol):
        raise ValueError("candidate is not preregistered")
    estimator = candidate["estimator"]
    expected_version = protocol["new_candidates"][estimator]["package_version"]
    if importlib.metadata.version(estimator) != expected_version:
        raise ValueError(f"{estimator} package version differs from preregistration")
    params = dict(protocol["new_candidates"][estimator]["parameters"])
    if estimator == "catboost":
        from catboost import CatBoostClassifier

        classifier = CatBoostClassifier(**params)
    else:
        from xgboost import XGBClassifier

        classifier = XGBClassifier(**params, missing=np.nan)
    return Pipeline(
        [
            ("numeric", FunctionTransformer(as_float_matrix, validate=False)),
            ("representation", AuthColumns(candidate["representation"])),
            ("observed_columns", ObservedTrainingColumns()),
            ("classifier", classifier),
        ]
    )


def fit_one(output, candidate, records, protocol, *, source_sha256, protocol_sha256):
    """Fit once on frozen H3 train and freeze validation scores and a Pipeline.

    Dataset paths are relative to ``output`` and may point into its immutable
    ``h3/`` copy. This function never reads the H3 development test or final parts.
    """
    output = Path(output).resolve()
    if candidate not in new_candidate_configs(protocol):
        raise ValueError("candidate is not preregistered")
    if digest(PROTOCOL) != protocol_sha256 or json.loads(PROTOCOL.read_text(encoding="utf-8")) != protocol:
        raise ValueError("protocol changed after preregistration")
    expected_groups = {
        (prevalence, seed)
        for prevalence in protocol["source_h3"]["prevalences"]
        for seed in protocol["source_h3"]["seeds"]
    }
    actual_groups = {(record["prevalence"], record["seed"]) for record in records}
    if (
        len(records) != 6
        or actual_groups != expected_groups
        or any(record["condition"] != candidate["condition"] for record in records)
    ):
        raise ValueError("exact six frozen development groups for candidate condition required")
    input_hashes = {}
    for record in records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output) or not directory.is_dir():
            raise ValueError("dataset must be inside experiment output")
        hashes = record["file_hashes"]
        for name in ("matrix.npz", "schema.json"):
            if digest(directory / name) != hashes[name]:
                raise ValueError(f"frozen dataset checksum mismatch: {record['dataset_id']}:{name}")
        input_hashes[record["dataset_id"]] = hashes
    train, names = load_part(output, records, "train", 61)
    train_x = np.concatenate([group["x"] for group in train])
    train_y = np.concatenate([group["observed_labels"] for group in train])
    if not np.isfinite(train_x[~np.isnan(train_x)]).all():
        raise ValueError("non-finite train feature")
    model = build_new_pipeline(candidate, protocol)
    model.fit(train_x, train_y)
    del train, train_x, train_y
    validation, validation_names = load_part(output, records, "validation", 61)
    if names != validation_names:
        raise ValueError("train and validation feature schema differ")
    matrix = np.concatenate([group["x"] for group in validation])
    if not np.isfinite(matrix[~np.isnan(matrix)]).all():
        raise ValueError("non-finite validation feature")
    scores = np.asarray(model.predict_proba(matrix)[:, 1], dtype=np.float64)
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("non-finite or out-of-range validation score")
    labels = np.concatenate([group["observed_labels"] for group in validation]).tolist()
    groups = [group["group"] for group in validation for _ in group["x"]]
    choice = choose_grouped_operating_point(
        labels,
        scores.tolist(),
        groups,
        max_fpr=protocol["selection"]["max_fpr"],
        min_precision=protocol["selection"]["min_precision"],
    )
    directory = output / "candidates" / candidate["candidate_id"]
    directory.mkdir(parents=True, exist_ok=False)
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "controls.npz", x=matrix, scores=scores)
    ids = np.concatenate([group["event_ids"] for group in validation]).tolist()
    write_jsonl(
        directory / "validation-predictions.jsonl",
        (
            dict(event_id=event_id, group=group, **decision)
            for event_id, group, decision in zip(
                ids, groups, apply_operating_point(choice, scores.tolist()), strict=True
            )
        ),
    )
    manifest = {
        "artifact_version": "issue9-model-comparison.v1",
        **candidate,
        "feature_names": list(names),
        "schema_sha256": hashlib.sha256(json.dumps(list(names), separators=(",", ":")).encode()).hexdigest(),
        "validation": choice,
        "declared_parameters": protocol["new_candidates"][candidate["estimator"]]["parameters"],
        "actual_parameters": _json_safe_parameters(model.named_steps["classifier"].get_params(deep=False)),
        "representation_indices": model.named_steps["representation"].indices_,
        "retained_indices": model.named_steps["observed_columns"].retained_indices_,
        "preprocessing": protocol["training"]["preprocessing"],
        "input_sha256": input_hashes,
        "source_sha256": source_sha256,
        "protocol_sha256": protocol_sha256,
        "versions": {
            **runtime_context()["versions"],
            candidate["estimator"]: importlib.metadata.version(candidate["estimator"]),
        },
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "controls.npz"),
        "validation_predictions_sha256": digest(directory / "validation-predictions.jsonl"),
        "validation_rows": len(scores),
    }
    write_json(directory / "manifest.json", manifest)
    expected_manifest_sha256 = digest(directory / "manifest.json")
    del model, matrix, scores, validation
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.issue9_models", "--verify", str(directory), expected_manifest_sha256],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    verification = json.loads(process.stdout)
    write_json(directory / "reload-verification.json", verification)
    return {
        **candidate,
        "validation": choice,
        "artifact": {
            "directory": directory.relative_to(output).as_posix(),
            "manifest_sha256": expected_manifest_sha256,
            "reload_verification_sha256": digest(directory / "reload-verification.json"),
        },
    }


def verify_new_candidate(directory, expected_manifest_sha256, protocol):
    """Check trusted local bytes and rerun saved controls in this process."""
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("manifest checksum mismatch")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["artifact_version"] != "issue9-model-comparison.v1":
        raise ValueError("unexpected artifact version")
    if manifest["protocol_sha256"] != digest(PROTOCOL):
        raise ValueError("protocol checksum mismatch")
    candidate = {
        key: manifest[key] for key in ("candidate_id", "condition", "representation", "feature_version", "estimator")
    }
    if candidate not in new_candidate_configs(protocol):
        raise ValueError("candidate contract mismatch")
    if manifest["feature_names"] != list(AUTH_FEATURE_NAMES):
        raise ValueError("feature schema mismatch")
    schema_hash = hashlib.sha256(json.dumps(manifest["feature_names"], separators=(",", ":")).encode()).hexdigest()
    if schema_hash != manifest["schema_sha256"]:
        raise ValueError("feature schema checksum mismatch")
    for path, expected_hash in manifest["source_sha256"].items():
        source = (ROOT / path).resolve()
        if not source.is_relative_to(ROOT) or digest(source) != expected_hash:
            raise ValueError(f"source checksum mismatch: {path}")
    for dataset_id, hashes in manifest["input_sha256"].items():
        matches = list((directory.parents[1] / "h3" / "datasets").glob(dataset_id))
        if len(matches) != 1:
            raise ValueError(f"missing frozen dataset: {dataset_id}")
        for name in ("matrix.npz", "schema.json"):
            if digest(matches[0] / name) != hashes[name]:
                raise ValueError(f"input checksum mismatch: {dataset_id}:{name}")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
        raise ValueError("pipeline checksum mismatch")
    if digest(directory / "controls.npz") != manifest["controls_sha256"]:
        raise ValueError("controls checksum mismatch")
    if digest(directory / "validation-predictions.jsonl") != manifest["validation_predictions_sha256"]:
        raise ValueError("validation predictions checksum mismatch")
    package = candidate["estimator"]
    if manifest["versions"] != {**runtime_context()["versions"], package: importlib.metadata.version(package)}:
        raise ValueError("runtime version mismatch")
    model = joblib.load(io.BytesIO((directory / "pipeline.joblib").read_bytes()))
    if not isinstance(model, Pipeline) or list(model.named_steps) != [
        "numeric",
        "representation",
        "observed_columns",
        "classifier",
    ]:
        raise ValueError("saved Pipeline contract mismatch")
    if model.named_steps["representation"].indices_ != manifest["representation_indices"]:
        raise ValueError("representation indices mismatch")
    if model.named_steps["observed_columns"].retained_indices_ != manifest["retained_indices"]:
        raise ValueError("retained indices mismatch")
    expected = build_new_pipeline(candidate, protocol).named_steps["classifier"]
    classifier = model.named_steps["classifier"]
    if (
        type(classifier) is not type(expected)
        or _json_safe_parameters(classifier.get_params(deep=False)) != manifest["actual_parameters"]
    ):
        raise ValueError("saved classifier parameters mismatch")
    if _json_safe_parameters(classifier.get_params(deep=False)) != _json_safe_parameters(
        expected.get_params(deep=False)
    ):
        raise ValueError("classifier differs from preregistered parameters")
    with np.load(directory / "controls.npz", allow_pickle=False) as controls:
        restored = model.predict_proba(controls["x"])[:, 1]
        if len(restored) != manifest["validation_rows"] or not np.isfinite(restored).all():
            raise ValueError("reload produced invalid control scores")
        np.testing.assert_allclose(restored, controls["scores"], atol=1e-12, rtol=0)
        return {
            "candidate_id": candidate["candidate_id"],
            "verified": True,
            "rows": len(restored),
            "max_abs_error": float(np.max(np.abs(restored - controls["scores"]))),
        }


def _json_safe_parameters(parameters):
    return {key: "NaN" if isinstance(value, float) and np.isnan(value) else value for key, value in parameters.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, required=True)
    parser.add_argument("manifest_sha256")
    args = parser.parse_args()
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    print(json.dumps(verify_new_candidate(args.verify, args.manifest_sha256, protocol), sort_keys=True))


if __name__ == "__main__":
    main()
