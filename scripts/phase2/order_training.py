"""Fitting, frozen audit and trusted local reload for preregistered E0."""

# ruff: noqa: E402 - direct CLI execution needs the repository root.
import argparse
import hashlib
import io
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer
from threadpoolctl import threadpool_limits

from safeflow.evaluation import classification_metrics
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from safeflow.quality_metrics import supplemental_metrics
from safeflow.research_selection import apply_operating_point, choose_grouped_operating_point
from safeflow.sequence_features import SEQUENCE_FEATURE_NAMES
from scripts.phase2.access_development import ObservedTrainingColumns, as_float_matrix


def select_candidates(records):
    """Choose one feasible candidate per condition using exact worst-group ratios."""
    selected, keys = {}, {}
    for ordinal, record in enumerate(records):
        condition = record["condition"]
        selected.setdefault(condition, None)
        choice = record["validation"]
        if not choice["feasible"]:
            continue
        recalls, fprs = [], []
        for metrics in choice["by_group"].values():
            (tn, fp), (fn, tp) = metrics["confusion_matrix"]
            recalls.append(Fraction(tp, tp + fn))
            fprs.append(Fraction(fp, fp + tn))
        key = (min(recalls), -max(fprs), choice["threshold"], -ordinal)
        if condition not in keys or key > keys[condition]:
            keys[condition], selected[condition] = key, record["candidate_id"]
    return selected


def build_pipeline(estimator):
    classifier = (
        HistGradientBoostingClassifier(
            max_iter=250,
            max_leaf_nodes=15,
            learning_rate=0.05,
            l2_regularization=1,
            early_stopping=False,
            class_weight=None,
            random_state=42,
        )
        if estimator == "hgb"
        else RandomForestClassifier(
            n_estimators=100, max_depth=8, min_samples_leaf=5, n_jobs=1, random_state=42, class_weight=None
        )
    )
    if estimator not in ("hgb", "rf"):
        raise ValueError("unknown preregistered estimator")
    return Pipeline(
        [
            ("numeric", FunctionTransformer(as_float_matrix, validate=False)),
            ("observed_columns", ObservedTrainingColumns()),
            ("classifier", classifier),
        ]
    )


def source_hashes():
    paths = (
        "scripts/phase2/order_training.py",
        "scripts/phase2/access_development.py",
        "safeflow/research_selection.py",
        "safeflow/evaluation.py",
        "safeflow/quality_metrics.py",
        "safeflow/sequence_features.py",
    )
    return {path: digest(ROOT / path) for path in paths}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_candidate(directory, model, config, choice, names, matrix, scores):
    directory.mkdir(parents=True)
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "controls.npz", x=matrix, scores=scores)
    manifest = {
        "artifact_version": "order-development.v1",
        **config,
        "feature_names": list(names),
        "schema_sha256": hashlib.sha256(json.dumps(list(names), separators=(",", ":")).encode()).hexdigest(),
        "validation": choice,
        "parameters": model.named_steps["classifier"].get_params(deep=False),
        "retained_indices": model.named_steps["observed_columns"].retained_indices_,
        "versions": runtime_context()["versions"],
        "source_sha256": source_hashes(),
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "controls.npz"),
        "preprocessing": "float64; train-only all-NaN column exclusion; no value imputation",
    }
    frozen = directory.parents[1] / "frozen.json"
    if frozen.exists():
        manifest["frozen_sha256"] = digest(frozen)
    write_json(directory / "manifest.json", manifest)
    return {
        "directory": directory.relative_to(directory.parents[1]).as_posix(),
        "manifest_sha256": digest(directory / "manifest.json"),
    }


def verify_candidate(directory, expected_manifest_sha256):
    """Verify trusted local bytes before deserialization, then frozen score parity."""
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("manifest checksum mismatch")
    manifest = read_json(directory / "manifest.json")
    if manifest["artifact_version"] != "order-development.v1" or manifest["versions"] != runtime_context()["versions"]:
        raise ValueError("incompatible artifact/runtime")
    if manifest["source_sha256"] != source_hashes():
        raise ValueError("artifact source mismatch")
    schema_hash = hashlib.sha256(json.dumps(manifest["feature_names"], separators=(",", ":")).encode()).hexdigest()
    if schema_hash != manifest["schema_sha256"]:
        raise ValueError("feature schema checksum mismatch")
    if "frozen_sha256" in manifest and digest(directory.parents[1] / "frozen.json") != manifest["frozen_sha256"]:
        raise ValueError("frozen configuration checksum mismatch")
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != manifest["pipeline_sha256"]:
        raise ValueError("pipeline checksum mismatch")
    if digest(directory / "controls.npz") != manifest["controls_sha256"]:
        raise ValueError("controls checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    if not isinstance(model, Pipeline) or list(model.named_steps) != ["numeric", "observed_columns", "classifier"]:
        raise ValueError("unexpected pipeline")
    numeric, columns, classifier = (model.named_steps[n] for n in ("numeric", "observed_columns", "classifier"))
    expected = build_pipeline(manifest["estimator"]).named_steps["classifier"]
    if (
        not isinstance(numeric, FunctionTransformer)
        or numeric.func is not as_float_matrix
        or numeric.validate
        or not isinstance(columns, ObservedTrainingColumns)
        or columns.retained_indices_ != manifest["retained_indices"]
        or columns.n_features_in_ != len(manifest["feature_names"])
        or type(classifier) is not type(expected)
        or classifier.get_params(deep=False) != manifest["parameters"]
        or classifier.get_params(deep=False) != expected.get_params(deep=False)
    ):
        raise ValueError("saved pipeline contract differs")
    with np.load(directory / "controls.npz", allow_pickle=False) as controls:
        restored = model.predict_proba(controls["x"])[:, 1]
        np.testing.assert_allclose(restored, controls["scores"], atol=1e-12, rtol=0)
        return {
            "candidate_id": manifest["candidate_id"],
            "verified": True,
            "rows": len(restored),
            "max_abs_error": float(np.max(np.abs(restored - controls["scores"]))),
        }


def load_part(output, records, part, width):
    """Load only one frozen part, preserving group and event identity outside X."""
    chunks, names = [], None
    for record in records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output.resolve()):
            raise ValueError("dataset must be inside experiment output")
        schema = read_json(directory / "schema.json")["feature_names"]
        if names is not None and names != schema[:width]:
            raise ValueError("dataset schemas differ")
        names = schema[:width]
        if schema != list(SEQUENCE_FEATURE_NAMES) or len(names) != width:
            raise ValueError("expected frozen 259-column sequence schema")
        with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
            mask = saved["part"] == part
            chunk = {key: saved[key][mask] for key in ("observed_labels", "event_ids", "case_ids")}
            chunk["labels"] = saved["is_fraud"][mask]
            chunk["x"] = saved["X"][mask, :width]
        if not len(chunk["x"]) or set(chunk["observed_labels"].tolist()) != {0, 1}:
            raise ValueError("nonempty part with both observed label classes required")
        chunk["group"] = f"{record['prevalence']}:{record['seed']}"
        chunk["record"] = record
        chunks.append(chunk)
    if not chunks:
        raise ValueError("no matching dataset parts")
    return chunks, names


def fit_validation(output, config, records):
    width = 51 if config["feature_version"] == "features.v5" else 259
    training = [r for r in records if r["prevalence"] == config["training_prevalence"]]
    train, names = load_part(output, training, "train", width)
    model = build_pipeline(config["estimator"])
    model.fit(np.concatenate([c["x"] for c in train]), np.concatenate([c["observed_labels"] for c in train]))
    del train
    validation, _ = load_part(output, records, "validation", width)
    matrix = np.concatenate([c["x"] for c in validation])
    scores = model.predict_proba(matrix)[:, 1]
    labels = np.concatenate([c["observed_labels"] for c in validation]).tolist()
    groups = [c["group"] for c in validation for _ in c["x"]]
    choice = choose_grouped_operating_point(labels, scores.tolist(), groups)
    directory = output / "candidates" / config["candidate_id"]
    inputs = {
        record["dataset_id"]: record.get("file_hashes")
        or {name: digest(output / record["path"] / name) for name in ("matrix.npz", "schema.json")}
        for record in records
    }
    artifact = save_candidate(directory, model, {**config, "input_sha256": inputs}, choice, names, matrix, scores)
    ids = np.concatenate([c["event_ids"] for c in validation]).tolist()
    write_jsonl(
        directory / "validation-predictions.jsonl",
        [
            dict(event_id=eid, group=group, **decision)
            for eid, group, decision in zip(ids, groups, apply_operating_point(choice, scores.tolist()), strict=True)
        ],
    )
    return {**config, "validation": choice, "artifact": artifact}


def audit_candidate(output, candidate, records, uncertainty):
    directory = output / candidate["artifact"]["directory"]
    verify_candidate(directory, candidate["artifact"]["manifest_sha256"])
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != read_json(directory / "manifest.json")["pipeline_sha256"]:
        raise ValueError("pipeline checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    width = 51 if candidate["feature_version"] == "features.v5" else 259
    chunks, _ = load_part(output, records, "test", width)
    grouped, all_labels, all_decisions, errors = {}, [], [], []
    for chunk in chunks:
        scores = model.predict_proba(chunk["x"])[:, 1].tolist()
        decisions = [
            dict(event_id=eid, group=chunk["group"], **d)
            for eid, d in zip(
                chunk["event_ids"].tolist(), apply_operating_point(candidate["validation"], scores), strict=True
            )
        ]
        source = output / chunk["record"]["path"]
        events = {
            r["event_id"]: r
            for r in map(json.loads, (source / "events.jsonl").read_text(encoding="utf-8").splitlines())
        }
        truth = {
            r["event_id"]: r for r in map(json.loads, (source / "truth.jsonl").read_text(encoding="utf-8").splitlines())
        }
        ids = chunk["event_ids"].tolist()
        labels = chunk["labels"].tolist()
        grouped[chunk["group"]] = {
            "metrics": classification_metrics(labels, decisions),
            "supplemental": supplemental_metrics([events[eid] for eid in ids], [truth[eid] for eid in ids], decisions),
            "uncertainty": uncertainty(
                chunk["case_ids"].tolist(), labels, [d["flagged"] for d in decisions], repeats=500
            ),
        }
        errors.extend(
            dict(**d, is_fraud=bool(label), case_id=case)
            for d, label, case in zip(decisions, labels, chunk["case_ids"].tolist(), strict=True)
            if d["flagged"] != bool(label)
        )
        all_labels.extend(labels)
        all_decisions.extend(decisions)
    audit = {
        "candidate_id": candidate["candidate_id"],
        "role": "synthetic E0 development; not final acceptance",
        "metrics": classification_metrics(all_labels, all_decisions),
        "by_group": grouped,
    }
    audit_dir = output / "audits"
    audit_dir.mkdir(exist_ok=True)
    path = audit_dir / (candidate["candidate_id"] + ".json")
    write_json(path, audit)
    write_jsonl(path.with_suffix(".predictions.jsonl"), all_decisions)
    write_jsonl(path.with_suffix(".errors.jsonl"), errors)
    return {
        "candidate_id": candidate["candidate_id"],
        "path": path.relative_to(output).as_posix(),
        "sha256": digest(path),
        "metrics": audit["metrics"],
        "by_group": grouped,
    }


def verify_run(output):
    records = read_json(output / "candidates.json")
    with threadpool_limits(limits=1):
        results = [
            verify_candidate(output / r["artifact"]["directory"], r["artifact"]["manifest_sha256"]) for r in records
        ]
    return {"verified": True, "fresh_process": True, "candidates": results}


def run_training(output: Path, dataset_records: list[dict]) -> dict:
    from scripts.phase2.order_development import CONDITIONS, PREVALENCES, SEEDS, candidate_configs, case_uncertainty

    output = Path(output)
    expected_worlds = {(condition, rate, seed) for condition in CONDITIONS for rate in PREVALENCES for seed in SEEDS}
    actual_worlds = [(r["condition"], r["prevalence"], r["seed"]) for r in dataset_records]
    if len(actual_worlds) != len(expected_worlds) or set(actual_worlds) != expected_worlds:
        raise ValueError("exactly the eighteen preregistered condition/prevalence/seed datasets required")
    for record in dataset_records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output.resolve()):
            raise ValueError("dataset must be inside experiment output")
        for name, expected_hash in record["file_hashes"].items():
            path = (directory / name).resolve()
            if path.parent != directory or digest(path) != expected_hash:
                raise ValueError("frozen dataset checksum mismatch")
    candidates = []
    with threadpool_limits(limits=1):
        for config in candidate_configs():
            records = [r for r in dataset_records if r["condition"] == config["condition"]]
            candidates.append(fit_validation(output, config, records))
            write_json(output / "candidates.json", candidates)
        selection = {
            "basis": "validation groups only; exact worst recall, worst FPR, threshold, fixed ordinal",
            "selected": select_candidates(candidates),
        }
        by_id = {record["candidate_id"]: record for record in candidates}
        selection["operating_points"] = {
            condition: (
                {
                    "candidate_id": candidate_id,
                    "threshold": by_id[candidate_id]["validation"]["threshold"],
                    "feasible": by_id[candidate_id]["validation"]["feasible"],
                    "manifest_sha256": by_id[candidate_id]["artifact"]["manifest_sha256"],
                }
                if candidate_id is not None
                else None
            )
            for condition, candidate_id in selection["selected"].items()
        }
        selection["candidates_sha256"] = digest(output / "candidates.json")
        write_json(output / "selection.json", selection)
        selection_hash = digest(output / "selection.json")
        audits = [
            audit_candidate(
                output,
                candidate,
                [r for r in dataset_records if r["condition"] == candidate["condition"]],
                case_uncertainty,
            )
            for candidate in candidates
        ]
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase2.order_training", "--verify", str(output)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    verification = json.loads(process.stdout)
    write_json(output / "reload-verification.json", verification)
    if digest(output / "selection.json") != selection_hash:
        raise ValueError("frozen selection changed during test audit")
    summary = {
        "status": "completed",
        "role": "synthetic E0 development; not final acceptance",
        "fits": len(candidates),
        "selection": selection,
        "selection_sha256": selection_hash,
        "candidates": candidates,
        "audits": audits,
        "reload": verification,
    }
    write_json(output / "training-summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify_run(args.verify), allow_nan=False))
