"""Fit five frozen cycle-5 candidates and enforce immutable evaluation inputs."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import catboost
import joblib
import numpy as np
import xgboost
from catboost import CatBoostClassifier
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, runtime_context, write_json
from safeflow.research_selection import (
    apply_operating_point,
    choose_grouped_operating_point,
    evaluate_acceptance,
)
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_cycle5 import PROTOCOL, ROOT, read_json, verify_preparation

CANDIDATES = {
    "baseline_61_xgb": {"columns": list(range(61)), "family": "xgb"},
    "confirmation_65_xgb": {"columns": list(range(65)), "family": "xgb"},
    "receiver_67_xgb": {"columns": [*range(61), *range(65, 71)], "family": "xgb"},
    "combined_71_xgb": {"columns": list(range(71)), "family": "xgb"},
    "combined_71_catboost": {"columns": list(range(71)), "family": "catboost"},
}
REQUIRED_STRESS = (
    "increased_mixed_use", "quarter_manager_device_rotation",
    "delayed_noisy_reports", "more_stolen_keys", "single_use_recipients",
)
DIAGNOSTIC_CONTROLS = (
    "pure_h3_role_exclusive", "all_receiver_devices_fresh",
    "all_reports_unavailable",
)


def verify_stress(output):
    output = Path(output).resolve()
    parent, records = verify_preparation(output)
    directory = output / "development-stress"
    registered = read_json(directory / "preregistration.json")
    if (registered["primary_preregistration_sha256"] != digest(output / "preregistration.json")
            or registered["protocol_sha256"] != parent["protocol_sha256"]
            or registered["source_sha256"] != parent["source_sha256"]):
        raise ValueError("cycle5 development stress registration changed")
    index = read_json(directory / "stress-index.json")
    if set(index) != set((*REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)):
        raise ValueError("cycle5 stress/control worlds incomplete")
    for kind, entry in index.items():
        root = directory / kind
        if digest(root / "datasets.json") != entry["datasets_index_sha256"]:
            raise ValueError(f"cycle5 stress index changed: {kind}")
        rows = read_json(root / "datasets.json")
        expected = 2 if kind == "single_use_recipients" else len(records)
        if len(rows) != expected or entry["groups"] != expected:
            raise ValueError(f"cycle5 stress group count changed: {kind}")
        for row in rows:
            if (digest(root / row["matrix"]) != row["matrix_sha256"]
                    or digest(root / row["audit"]) != row["audit_sha256"]):
                raise ValueError(f"cycle5 stress material changed: {kind}:{row['dataset_id']}")
            if "public" in row:
                public_dir = root / "public" / row["dataset_id"]
                if {name: digest(public_dir / name) for name in row["public"]} != row["public"]:
                    raise ValueError(f"cycle5 stress public stream changed: {kind}")
    return parent, records, index


def build_pipeline(candidate, protocol):
    entry = CANDIDATES[candidate]
    selected = ColumnTransformer(
        [("selected", "passthrough", entry["columns"])], remainder="drop",
    )
    parameters = protocol["model_comparison"][f"{entry['family']}_parameters"]
    classifier = (XGBClassifier(**parameters, missing=np.nan)
                  if entry["family"] == "xgb" else CatBoostClassifier(**parameters))
    return Pipeline([("public_columns", selected),
                     ("observed_columns", ObservedTrainingColumns()),
                     ("classifier", classifier)])


def _part(root, records, name):
    xs, labels, truth, groups, ids, cases = [], [], [], [], [], []
    for row in records:
        with np.load(root / row["matrix"], allow_pickle=False) as saved:
            mask = saved["part"] == name
            if not mask.any():
                raise ValueError(f"cycle5 {name} part empty: {row['dataset_id']}")
            xs.append(saved["X"][mask])
            labels.append(saved["observed_labels"][mask])
            truth.append(saved["is_fraud"][mask])
            groups.extend([row["dataset_id"]] * int(mask.sum()))
            ids.extend(saved["event_ids"][mask].tolist())
            cases.extend(saved["case_ids"][mask].tolist())
    return (np.concatenate(xs), np.concatenate(labels), np.concatenate(truth),
            np.asarray(groups), np.asarray(ids), np.asarray(cases))


def _controls(output, records, index, model):
    result = {"nominal": _scored(model, _part(output, records, "validation"))}
    for kind in (*REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
        root = output / "development-stress" / kind
        rows = read_json(root / "datasets.json")
        part = "stress" if kind == "single_use_recipients" else "validation"
        result[kind] = _scored(model, _part(root, rows, part))
    return result


def _scored(model, values):
    matrix, labels, truth, groups, ids, cases = values
    scores = np.asarray(model.predict_proba(matrix)[:, 1], dtype=np.float64)
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("candidate scores nonfinite or outside [0,1]")
    return {"scores": scores, "labels": labels, "truth": truth,
            "groups": groups, "event_ids": ids, "case_ids": cases}


def _evaluate(choice, control):
    decisions = apply_operating_point(choice, control["scores"].tolist())
    groups = control["groups"].tolist()
    truth = control["truth"].tolist()
    by_group = {}
    for group in sorted(set(groups)):
        indices = [index for index, value in enumerate(groups) if value == group]
        by_group[group] = evaluate_acceptance(
            [truth[index] for index in indices], [decisions[index] for index in indices],
            min_recall=0.60, max_fpr=0.005, min_precision=0.50,
        )
    return {"all_groups_passed": all(row["passed"] for row in by_group.values()),
            "by_group": by_group}


def _versions():
    return {**runtime_context()["versions"], "xgboost": xgboost.__version__,
            "catboost": catboost.__version__}


def freeze_fit(output):
    output = Path(output).resolve()
    parent, _, index = verify_stress(output)
    protocol = read_json(PROTOCOL)
    if (protocol["model_comparison"]["schedule"] != list(CANDIDATES)
            or protocol["development_stress"]["required_before_final"] != list(REQUIRED_STRESS)
            or protocol["model_comparison"]["maximum_completed_new_fits"] != 5
            or protocol["resources"]["maximum_completed_new_fits"] != 5):
        raise ValueError("cycle5 five-fit preregistration changed")
    target = output / "fit-preregistration.json"
    if target.exists():
        raise ValueError("cycle5 fit already registered")
    value = {"protocol_sha256": parent["protocol_sha256"],
             "source_sha256": parent["source_sha256"],
             "paired_index_sha256": digest(output / "paired-datasets.json"),
             "stress_index_sha256": digest(output / "development-stress/stress-index.json"),
             "stress_kinds": list(index), "fit_runner_sha256": digest(Path(__file__)),
             "versions": _versions(), "status": "registered_before_any_cycle5_fit"}
    write_json(target, value)
    return value


def _verify_fit_freeze(output):
    output = Path(output).resolve()
    parent, records, index = verify_stress(output)
    fit = read_json(output / "fit-preregistration.json")
    if (fit["protocol_sha256"] != parent["protocol_sha256"]
            or fit["source_sha256"] != parent["source_sha256"]
            or fit["paired_index_sha256"] != digest(output / "paired-datasets.json")
            or fit["stress_index_sha256"] != digest(output / "development-stress/stress-index.json")
            or fit["fit_runner_sha256"] != digest(Path(__file__))
            or fit["versions"] != _versions()
            or fit["stress_kinds"] != list(index)):
        raise ValueError("cycle5 fit freeze changed")
    return parent, records, index, fit


def fit_one(output, candidate):
    output = Path(output).resolve()
    parent, records, index, fit = _verify_fit_freeze(output)
    if candidate not in CANDIDATES:
        raise ValueError("candidate not registered")
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("cycle5 candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    protocol = read_json(PROTOCOL)
    train = _part(output, records, "train")
    if set(train[1].tolist()) != {0, 1}:
        raise ValueError("both observed training classes required")
    model = build_pipeline(candidate, protocol)
    model.fit(train[0], train[1])
    controls = _controls(output, records, index, model)
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(), nominal["scores"].tolist(), nominal["groups"].tolist(),
        max_fpr=0.005, min_precision=0.50,
    )
    evaluation = {name: _evaluate(choice, control) for name, control in controls.items()}
    eligible = (evaluation["nominal"]["all_groups_passed"]
                and all(evaluation[name]["all_groups_passed"] for name in REQUIRED_STRESS))
    joblib.dump(model, directory / "pipeline.joblib")
    flattened = {f"{name}_{field}": value for name, control in controls.items()
                 for field, value in control.items()}
    np.savez_compressed(directory / "validation-controls.npz", **flattened)
    manifest = {
        "candidate_id": candidate, "selected_indices": CANDIDATES[candidate]["columns"],
        "family": CANDIDATES[candidate]["family"],
        "parameters": protocol["model_comparison"][f"{CANDIDATES[candidate]['family']}_parameters"],
        "feature_names": parent["feature_names"],
        "protocol_sha256": parent["protocol_sha256"],
        "source_sha256": parent["source_sha256"],
        "stress_index_sha256": fit["stress_index_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "input_sha256": {row["dataset_id"]: row["matrix_sha256"] for row in records},
        "stress_input_sha256": {kind: {row["dataset_id"]: row["matrix_sha256"]
                                       for row in read_json(output / "development-stress" / kind /
                                                            "datasets.json")}
                                for kind in index},
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "evaluation": evaluation, "globally_eligible": eligible,
        "versions": fit["versions"],
    }
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle5_fit", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"cycle5 reload parity failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "globally_eligible": eligible,
            "nominal_min_recall": choice["min_recall"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_hash):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_hash:
        raise ValueError("cycle5 candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    output = directory.parents[1]
    parent, records, index, fit = _verify_fit_freeze(output)
    candidate = manifest["candidate_id"]
    if (candidate not in CANDIDATES
            or manifest["selected_indices"] != CANDIDATES[candidate]["columns"]
            or manifest["feature_names"] != parent["feature_names"]
            or manifest["protocol_sha256"] != parent["protocol_sha256"]
            or manifest["source_sha256"] != parent["source_sha256"]
            or manifest["stress_index_sha256"] != fit["stress_index_sha256"]
            or manifest["versions"] != fit["versions"]
            or manifest["input_sha256"] != {row["dataset_id"]: row["matrix_sha256"]
                                            for row in records}
            or digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]
            or digest(directory / "validation-controls.npz") != manifest["controls_sha256"]):
        raise ValueError("cycle5 candidate provenance changed")
    model = joblib.load(directory / "pipeline.joblib")
    if (not isinstance(model, Pipeline)
            or list(model.named_steps) != ["public_columns", "observed_columns", "classifier"]
            or model.named_steps["public_columns"].transformers_[0][2] != manifest["selected_indices"]):
        raise ValueError("cycle5 saved model input contract changed")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            if kind == "nominal":
                values = _part(output, records, "validation")
            else:
                root = output / "development-stress" / kind
                rows = read_json(root / "datasets.json")
                values = _part(root, rows, "stress" if kind == "single_use_recipients"
                               else "validation")
            scores = np.asarray(model.predict_proba(values[0])[:, 1], dtype=np.float64)
            if (saved[f"{kind}_event_ids"].tolist() != values[4].tolist()
                    or saved[f"{kind}_groups"].tolist() != values[3].tolist()
                    or not np.array_equal(saved[f"{kind}_scores"], scores)):
                raise ValueError(f"cycle5 {kind} reload score or row parity failed")
            parity[kind] = {"rows": len(scores), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def rank_eligible(manifests):
    eligible = [item for item in manifests if item["globally_eligible"]]
    return max(eligible, key=lambda item: (
        item["selection"]["min_recall"], -item["selection"]["max_fpr"],
        -list(CANDIDATES).index(item["candidate_id"]),
    )) if eligible else None


def select_candidate(output):
    output = Path(output).resolve()
    _verify_fit_freeze(output)
    if (output / "selection.json").exists():
        raise ValueError("cycle5 selection already frozen")
    manifests = []
    for name in CANDIDATES:
        directory = output / "candidates" / name
        if read_json(directory / "state.json") != {"status": "complete", "candidate_id": name}:
            raise ValueError("all five cycle5 fits must complete before selection")
        manifest = read_json(directory / "manifest.json")
        verify_candidate(directory, digest(directory / "manifest.json"))
        manifests.append(manifest)
    eligible = [item for item in manifests if item["globally_eligible"]]
    winner = rank_eligible(manifests)
    result = {"selected": winner["candidate_id"] if winner else None,
              "threshold": winner["selection"]["threshold"] if winner else None,
              "status": "development_gates_passed_final_still_closed" if winner else
                        "no_development_quality_candidate_final_closed",
              "globally_eligible": [item["candidate_id"] for item in eligible],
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
