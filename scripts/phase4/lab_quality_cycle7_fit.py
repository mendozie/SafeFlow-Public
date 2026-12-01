"""Two paired public-density fits with frozen development score controls."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from catboost import CatBoostClassifier
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle5_fit import (
    DIAGNOSTIC_CONTROLS,
    REQUIRED_STRESS,
    _evaluate,
    _part,
    _scored,
    _versions,
)
from scripts.phase4.lab_quality_cycle6 import stack_augmented_training
from scripts.phase4.lab_quality_cycle7 import PROTOCOL, verify_preparation

CANDIDATES = {
    "density_85_xgb": {"family": "xgb", "paired": "augmented_71_xgb"},
    "density_85_catboost": {"family": "catboost", "paired": "augmented_71_catboost"},
}


def _world(output, kind):
    root = Path(output) / "worlds" / kind
    return root, read_json(root / "datasets.json")


def _control(model, output, kind):
    root, records = _world(output, kind)
    part = "stress" if kind == "single_use_recipients" else "validation"
    return _scored(model, _part(root, records, part))


def augmented_train(output):
    protocol = read_json(PROTOCOL)
    parts = []
    for kind in protocol["training_worlds"]:
        root, records = _world(output, kind)
        parts.append(_part(root, records, "train"))
    return stack_augmented_training(parts)


def build_pipeline(candidate):
    entry = CANDIDATES[candidate]
    parameters = read_json(CYCLE5_PROTOCOL)["model_comparison"][f"{entry['family']}_parameters"]
    classifier = (XGBClassifier(**parameters, missing=np.nan)
                  if entry["family"] == "xgb" else CatBoostClassifier(**parameters))
    return Pipeline([
        ("public_columns", ColumnTransformer(
            [("selected", "passthrough", list(range(85)))], remainder="drop")),
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", classifier),
    ])


def freeze_fit(output):
    output = Path(output).resolve()
    frozen, index = verify_preparation(output)
    protocol = read_json(PROTOCOL)
    if (protocol["maximum_new_fit_attempts"] != 2
            or [row["name"] for row in protocol["candidates"]] != list(CANDIDATES)
            or protocol["training_worlds"] != ["nominal", "increased_mixed_use",
                                               "quarter_manager_device_rotation",
                                               "delayed_noisy_reports", "more_stolen_keys"]):
        raise ValueError("cycle7 candidate schedule or train worlds changed")
    target = output / "fit-preregistration.json"
    if target.exists():
        raise ValueError("cycle7 fit already registered")
    result = {"protocol_sha256": frozen["protocol_sha256"],
              "source_sha256": frozen["source_sha256"],
              "worlds_index_sha256": digest(output / "worlds-index.json"),
              "world_kinds": list(index), "versions": _versions(),
              "fit_runner_sha256": digest(Path(__file__)),
              "status": "registered_before_any_cycle7_fit"}
    write_json(target, result)
    return result


def verify_fit_freeze(output):
    output = Path(output).resolve()
    frozen, index = verify_preparation(output)
    fit = read_json(output / "fit-preregistration.json")
    if (fit["protocol_sha256"] != frozen["protocol_sha256"]
            or fit["source_sha256"] != frozen["source_sha256"]
            or fit["worlds_index_sha256"] != digest(output / "worlds-index.json")
            or fit["world_kinds"] != list(index)
            or fit["fit_runner_sha256"] != digest(Path(__file__))
            or fit["versions"] != _versions()):
        raise ValueError("cycle7 fit source, inputs or runtime changed")
    return frozen, index, fit


def fit_one(output, candidate):
    output = Path(output).resolve()
    frozen, index, fit = verify_fit_freeze(output)
    if candidate not in CANDIDATES:
        raise ValueError("cycle7 candidate not registered")
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("cycle7 candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    matrix, labels, weights = augmented_train(output)
    if set(labels.tolist()) != {0, 1} or not np.isclose(weights.sum(), len(labels) / 5):
        raise ValueError("cycle7 train labels or original event weights differ")
    model = build_pipeline(candidate)
    model.fit(matrix, labels, classifier__sample_weight=weights)
    controls = {kind: _control(model, output, kind)
                for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)}
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(), nominal["scores"].tolist(), nominal["groups"].tolist(),
        max_fpr=0.005, min_precision=0.50,
    )
    evaluation = {name: _evaluate(choice, value) for name, value in controls.items()}
    eligible = (evaluation["nominal"]["all_groups_passed"]
                and all(evaluation[kind]["all_groups_passed"] for kind in REQUIRED_STRESS))
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz",
                        **{f"{name}_{field}": values for name, control in controls.items()
                           for field, values in control.items()})
    paired = CANDIDATES[candidate]["paired"]
    cycle6 = Path(frozen["cycle6_path"])
    paired_manifest_path = cycle6 / "candidates" / paired / "manifest.json"
    paired_manifest = read_json(paired_manifest_path)
    parameters = read_json(CYCLE5_PROTOCOL)["model_comparison"][f"{CANDIDATES[candidate]['family']}_parameters"]
    expected_older = "combined_71_xgb" if candidate == "density_85_xgb" else "combined_71_catboost"
    if paired_manifest["paired_cycle5_baseline"] != expected_older:
        raise ValueError("cycle7 paired cycle6 model lineage differs")
    manifest = {
        "candidate_id": candidate, "paired_cycle6_baseline": paired,
        "paired_cycle6_manifest_sha256": digest(paired_manifest_path),
        "same_model_parameters": True, "parameters": parameters,
        "feature_names": frozen["feature_names"], "selected_indices": list(range(85)),
        "training_worlds": read_json(PROTOCOL)["training_worlds"],
        "augmented_train_rows": len(matrix), "unique_train_events": len(matrix) // 5,
        "per_original_event_total_weight": 1.0,
        "protocol_sha256": frozen["protocol_sha256"],
        "source_sha256": frozen["source_sha256"],
        "worlds_index_sha256": fit["worlds_index_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "evaluation": evaluation,
        "globally_eligible": eligible, "versions": fit["versions"],
    }
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle7_fit", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"cycle7 reload parity failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "globally_eligible": eligible,
            "nominal_min_recall": choice["min_recall"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_sha256):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("cycle7 candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    output = directory.parents[1]
    frozen, index, fit = verify_fit_freeze(output)
    candidate = manifest["candidate_id"]
    if (candidate not in CANDIDATES
            or manifest["paired_cycle6_baseline"] != CANDIDATES[candidate]["paired"]
            or manifest["paired_cycle6_manifest_sha256"] != digest(
                Path(frozen["cycle6_path"]) / "candidates" /
                CANDIDATES[candidate]["paired"] / "manifest.json")
            or manifest["protocol_sha256"] != frozen["protocol_sha256"]
            or manifest["source_sha256"] != frozen["source_sha256"]
            or manifest["worlds_index_sha256"] != fit["worlds_index_sha256"]
            or manifest["versions"] != fit["versions"]
            or manifest["feature_names"] != frozen["feature_names"]
            or manifest["selected_indices"] != list(range(85))
            or manifest["parameters"] != read_json(CYCLE5_PROTOCOL)["model_comparison"]
            [f"{CANDIDATES[candidate]['family']}_parameters"]
            or digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]
            or digest(directory / "validation-controls.npz") != manifest["controls_sha256"]):
        raise ValueError("cycle7 candidate provenance changed")
    model = joblib.load(directory / "pipeline.joblib")
    if (not isinstance(model, Pipeline)
            or list(model.named_steps) != ["public_columns", "observed_columns", "classifier"]
            or model.named_steps["public_columns"].transformers_[0][2] != list(range(85))):
        raise ValueError("cycle7 saved model input contract changed")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            root, records = _world(output, kind)
            part = "stress" if kind == "single_use_recipients" else "validation"
            values = _part(root, records, part)
            actual = np.asarray(model.predict_proba(values[0])[:, 1], dtype=np.float64)
            if (saved[f"{kind}_event_ids"].tolist() != values[4].tolist()
                    or saved[f"{kind}_groups"].tolist() != values[3].tolist()
                    or not np.array_equal(saved[f"{kind}_scores"], actual)):
                raise ValueError(f"cycle7 {kind} reload parity failed")
            parity[kind] = {"rows": len(actual), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def select_candidate(output):
    output = Path(output).resolve()
    verify_fit_freeze(output)
    if (output / "selection.json").exists():
        raise ValueError("cycle7 selection already frozen")
    manifests = []
    for candidate in CANDIDATES:
        directory = output / "candidates" / candidate
        if read_json(directory / "state.json") != {"status": "complete", "candidate_id": candidate}:
            raise ValueError("both cycle7 fits must complete")
        verify_candidate(directory, digest(directory / "manifest.json"))
        manifests.append(read_json(directory / "manifest.json"))
    eligible = [item for item in manifests if item["globally_eligible"]]
    winner = max(eligible, key=lambda item: (
        item["selection"]["min_recall"], -item["selection"]["max_fpr"],
        -list(CANDIDATES).index(item["candidate_id"]),
    )) if eligible else None
    cycle6 = Path(read_json(output / "preregistration.json")["cycle6_path"])
    paired = {name: {"nominal_min_recall": read_json(cycle6 / "candidates" /
                                                     entry["paired"] / "manifest.json")
                                                     ["selection"]["min_recall"],
                     "manifest_sha256": digest(cycle6 / "candidates" /
                                               entry["paired"] / "manifest.json")}
              for name, entry in CANDIDATES.items()}
    result = {"selected": winner["candidate_id"] if winner else None,
              "threshold": winner["selection"]["threshold"] if winner else None,
              "status": "development_gates_passed_final_still_closed" if winner else
                        "no_development_quality_candidate_final_closed",
              "eligible": [item["candidate_id"] for item in eligible],
              "paired_cycle6_baselines": paired,
              "candidate_manifest_sha256": {name: digest(output / "candidates" / name /
                                                        "manifest.json") for name in CANDIDATES}}
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze_fit(args.freeze)
    elif args.fit:
        result = fit_one(Path(args.fit[0]), args.fit[1])
    elif args.verify:
        result = verify_candidate(Path(args.verify[0]), args.verify[1])
    elif args.select:
        result = select_candidate(args.select)
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
