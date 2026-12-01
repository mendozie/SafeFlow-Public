"""Bounded cycle-3 paired-world candidate fits and reload verification."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
import xgboost
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, runtime_context, write_json
from safeflow.research_selection import apply_operating_point, choose_grouped_operating_point, evaluate_acceptance
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_cycle3 import PROTOCOL, ROOT, read_json, source_hashes

ADDENDUM = ROOT / "configs/phase4/lab-quality-cycle3-fit-addendum.json"

CANDIDATES = {
    "old_world_61": {"world": "old", "columns": list(range(61))},
    "old_world_financial_70": {"world": "old", "columns": list(range(70))},
    "new_world_61": {"world": "new", "columns": list(range(61))},
    "new_world_financial_70": {"world": "new", "columns": list(range(70))},
}


def build_pipeline(candidate, parameters):
    if candidate not in CANDIDATES:
        raise ValueError("unknown candidate")
    return Pipeline([
        ("public_columns", ColumnTransformer(
            [("selected", "passthrough", CANDIDATES[candidate]["columns"])], remainder="drop")),
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", XGBClassifier(**parameters, missing=np.nan)),
    ])


def verify_preparation(output):
    frozen = read_json(output / "preregistration.json")
    if digest(PROTOCOL) != frozen["protocol_sha256"] or source_hashes() != frozen["source_sha256"]:
        raise ValueError("cycle3 protocol or source changed after preregistration")
    if digest(Path(frozen["h3_source"]) / "datasets.json") != frozen["h3_datasets_sha256"]:
        raise ValueError("H3 dataset index changed")
    for name, expected in frozen["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError("source snapshot differs from registration")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle3.json") != frozen["protocol_sha256"]:
        raise ValueError("protocol snapshot differs from registration")
    records = read_json(output / "paired-datasets.json")
    if len(records) != 6:
        raise ValueError("six paired development groups required")
    for row in records:
        if digest(output / row["matrix"]) != row["matrix_sha256"]:
            raise ValueError("paired matrix changed")
        if digest(output / row["audit"]) != row["audit_sha256"]:
            raise ValueError("paired audit changed")
    return frozen, records


def freeze_fit(output):
    verify_preparation(output)
    target = output / "fit-preregistration.json"
    if target.exists():
        raise ValueError("fit already registered")
    protocol = read_json(ADDENDUM)
    if protocol["fit_schedule"] != list(CANDIDATES) or len(CANDIDATES) != protocol["resources"]["maximum_completed_new_fits"]:
        raise ValueError("fit schedule does not match preregistration")
    if xgboost.__version__ != read_json(PROTOCOL)["model"]["version"]:
        raise ValueError("XGBoost version differs from preregistration")
    own_hash = digest(Path(__file__))
    snapshot = output / "source-snapshot/scripts/phase4/lab_quality_cycle3_fit.py"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(__file__, snapshot)
    addendum_snapshot = output / "source-snapshot/configs/phase4/lab-quality-cycle3-fit-addendum.json"
    addendum_snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ADDENDUM, addendum_snapshot)
    write_json(target, {"fit_runner_sha256": own_hash, "fit_runner_snapshot_sha256": digest(snapshot),
                        "protocol_sha256": digest(PROTOCOL), "addendum_sha256": digest(ADDENDUM),
                        "addendum_snapshot_sha256": digest(addendum_snapshot),
                        "xgboost_version": xgboost.__version__,
                        "status": "registered_before_any_fit"})
    return read_json(target)


def _verify_fit_freeze(output):
    frozen, records = verify_preparation(output)
    fit = read_json(output / "fit-preregistration.json")
    if fit["fit_runner_sha256"] != digest(Path(__file__)) or fit["fit_runner_snapshot_sha256"] != digest(
        output / "source-snapshot/scripts/phase4/lab_quality_cycle3_fit.py"
    ) or fit["protocol_sha256"] != frozen["protocol_sha256"] or fit["addendum_sha256"] != digest(
        ADDENDUM
    ) or fit["addendum_snapshot_sha256"] != digest(
        output / "source-snapshot/configs/phase4/lab-quality-cycle3-fit-addendum.json"
    ) or fit["xgboost_version"] != xgboost.__version__:
        raise ValueError("fit runner/protocol source changed")
    return frozen, records, fit


def _part(output, records, world, part):
    xs, ys, groups, ids = [], [], [], []
    for row in records:
        with np.load(output / row["matrix"], allow_pickle=False) as data:
            mask = data["part"] == part
            xs.append(data[world][mask])
            ys.append(data["observed_labels"][mask])
            ids.extend(data["event_ids"][mask].tolist())
            groups.extend([f"{row['prevalence']}:{row['seed']}"] * int(mask.sum()))
    return np.concatenate(xs), np.concatenate(ys), groups, ids


def fit_one(output, candidate):
    frozen, records, fit = _verify_fit_freeze(output)
    if candidate not in CANDIDATES:
        raise ValueError("unknown candidate")
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    protocol = read_json(PROTOCOL)
    world = CANDIDATES[candidate]["world"]
    train_x, train_y, _, _ = _part(output, records, world, "train")
    if set(train_y.tolist()) != {0, 1}:
        raise ValueError("both observed training classes required")
    model = build_pipeline(candidate, protocol["model"]["parameters"])
    model.fit(train_x, train_y)
    controls = {}
    choices = {}
    for tested_world in ("old", "new"):
        x, y, groups, ids = _part(output, records, tested_world, "validation")
        scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
        if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
            raise ValueError("invalid validation scores")
        choices[tested_world] = choose_grouped_operating_point(
            y.tolist(), scores.tolist(), groups,
            max_fpr=protocol["selection"]["max_fpr"],
            min_precision=protocol["selection"]["min_precision"],
        )
        controls[tested_world] = {"X": x, "scores": scores, "labels": y,
                                  "groups": np.asarray(groups), "event_ids": np.asarray(ids)}
    trained_choice = choices[world]
    frozen_transfer = {}
    for tested_world, values in controls.items():
        labels = values["labels"].tolist()
        scores = values["scores"].tolist()
        groups = values["groups"].tolist()
        decisions = apply_operating_point(trained_choice, scores)
        by_group = {}
        for group in sorted(set(groups)):
            indices = [index for index, value in enumerate(groups) if value == group]
            by_group[group] = evaluate_acceptance(
                [labels[index] for index in indices], [decisions[index] for index in indices],
                min_recall=protocol["selection"]["min_recall"],
                max_fpr=protocol["selection"]["max_fpr"],
                min_precision=protocol["selection"]["min_precision"],
            )
        frozen_transfer[tested_world] = {
            "threshold_origin": world, "threshold": trained_choice["threshold"],
            "feasible_at_origin": trained_choice["feasible"], "by_group": by_group,
            "all_groups_passed": all(row["passed"] for row in by_group.values()),
        }
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz", **{
        f"{world}_{name}": value for world, values in controls.items() for name, value in values.items()
    })
    manifest = {
        "candidate_id": candidate, "trained_world": world,
        "selected_indices": CANDIDATES[candidate]["columns"],
        "feature_names": frozen["feature_names"],
        "parameters": protocol["model"]["parameters"],
        "protocol_sha256": frozen["protocol_sha256"],
        "addendum_sha256": fit["addendum_sha256"],
        "source_sha256": frozen["source_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "input_sha256": {row["dataset_id"]: row["matrix_sha256"] for row in records},
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "validation_adapted_by_world": choices,
        "validation_frozen_threshold_transfer": frozen_transfer,
        "versions": {**runtime_context()["versions"], "xgboost": xgboost.__version__},
    }
    write_json(directory / "manifest.json", manifest)
    result = subprocess.run([sys.executable, "-m", "scripts.phase4.lab_quality_cycle3_fit",
                             "--verify", str(directory), digest(directory / "manifest.json")],
                            cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"reload verification failed: {result.stderr}")
    write_json(directory / "reload.json", json.loads(result.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "validation": choices,
            "frozen_transfer": frozen_transfer,
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_hash):
    if digest(directory / "manifest.json") != expected_manifest_hash:
        raise ValueError("manifest changed")
    manifest = read_json(directory / "manifest.json")
    output = directory.parents[1]
    frozen, records, fit = _verify_fit_freeze(output)
    if manifest["protocol_sha256"] != frozen["protocol_sha256"] or manifest["source_sha256"] != frozen[
        "source_sha256"
    ] or manifest["fit_runner_sha256"] != fit["fit_runner_sha256"] or manifest[
        "addendum_sha256"
    ] != fit["addendum_sha256"]:
        raise ValueError("candidate provenance mismatch")
    if manifest["input_sha256"] != {row["dataset_id"]: row["matrix_sha256"] for row in records}:
        raise ValueError("candidate input matrix hashes differ")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"] or digest(
        directory / "validation-controls.npz"
    ) != manifest["controls_sha256"]:
        raise ValueError("candidate artifact changed")
    if {**runtime_context()["versions"], "xgboost": xgboost.__version__} != manifest["versions"]:
        raise ValueError("runtime version mismatch")
    model = joblib.load(directory / "pipeline.joblib")
    if not isinstance(model, Pipeline) or list(model.named_steps) != [
        "public_columns", "observed_columns", "classifier"
    ] or model.named_steps["public_columns"].transformers_[0][2] != manifest["selected_indices"]:
        raise ValueError("Pipeline contract or feature selector mismatch")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as data:
        for world in ("old", "new"):
            restored = model.predict_proba(data[f"{world}_X"])[:, 1]
            error = float(np.max(np.abs(restored - data[f"{world}_scores"])))
            if error != 0:
                raise ValueError("reload score parity failed")
            parity[world] = {"rows": len(restored), "max_abs_error": error}
    return {"verified": True, "parity": parity}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    args = parser.parse_args()
    if args.freeze:
        result = freeze_fit(args.freeze)
    elif args.fit:
        result = fit_one(Path(args.fit[0]), args.fit[1])
    elif args.verify:
        result = verify_candidate(Path(args.verify[0]), args.verify[1])
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
