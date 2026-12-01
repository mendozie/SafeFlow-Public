"""Bounded four-arm recipient-flow fits with immutable input and reload checks."""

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
from safeflow.research_selection import (
    apply_operating_point,
    choose_grouped_operating_point,
    evaluate_acceptance,
)
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_cycle3 import read_json
from scripts.phase4.lab_quality_cycle4 import PROTOCOL, ROOT, source_hashes
from scripts.phase4.lab_quality_cycle4_stress import ADDENDUM
from scripts.phase4.lab_quality_cycle4_stress import source_hashes as stress_source_hashes

CANDIDATES = {
    "old_70": {"world": "old", "columns": list(range(70))},
    "old_79": {"world": "old", "columns": list(range(79))},
    "new_70": {"world": "new", "columns": list(range(70))},
    "new_79": {"world": "new", "columns": list(range(79))},
}
VARIANTS = ("nominal", "matched_policy", "lawful_rapid_attacker_slow")


def build_pipeline(candidate, parameters):
    if candidate not in CANDIDATES:
        raise ValueError("candidate not preregistered")
    return Pipeline([
        ("public_columns", ColumnTransformer(
            [("selected", "passthrough", CANDIDATES[candidate]["columns"])], remainder="drop")),
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", XGBClassifier(**parameters, missing=np.nan)),
    ])


def verify_preparation(output):
    output = Path(output).resolve()
    protocol = read_json(PROTOCOL)
    addendum = read_json(ADDENDUM)
    if protocol["model_comparison"]["schedule"] != list(CANDIDATES) or addendum["fit_schedule"] != list(CANDIDATES):
        raise ValueError("candidate schedule differs from prefit registration")
    parent = read_json(output / "preregistration.json")
    if digest(PROTOCOL) != parent["protocol_sha256"] or source_hashes() != parent["source_sha256"]:
        raise ValueError("cycle4 paired source or protocol changed")
    for name, expected in parent["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError("cycle4 paired source snapshot changed")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle4.json") != parent["protocol_sha256"]:
        raise ValueError("cycle4 base protocol snapshot changed")
    cycle3 = Path(parent["cycle3_source"])
    h3 = Path(parent["h3_source"])
    if (digest(cycle3 / "preregistration.json") != parent["cycle3_preregistration_sha256"]
            or digest(cycle3 / "paired-datasets.json") != parent["cycle3_paired_index_sha256"]
            or digest(h3 / "datasets.json") != parent["h3_datasets_sha256"]):
        raise ValueError("archive lineage changed")
    records = read_json(output / "paired-datasets.json")
    if len(records) != 6:
        raise ValueError("six paired groups required")
    for row in records:
        if (digest(output / row["matrix"]) != row["matrix_sha256"]
                or digest(output / row["audit"]) != row["audit_sha256"]):
            raise ValueError("paired development material changed")
    stress = output / "development-generated-stress"
    stress_frozen = read_json(stress / "preregistration.json")
    if (stress_frozen["protocol_sha256"] != parent["protocol_sha256"]
            or stress_frozen["addendum_sha256"] != digest(ADDENDUM)
            or stress_source_hashes() != stress_frozen["source_sha256"]):
        raise ValueError("single-use stress source or protocol changed")
    for name, expected in stress_frozen["source_sha256"].items():
        if digest(stress / "source-snapshot" / name) != expected:
            raise ValueError("single-use source snapshot changed")
    stress_records = read_json(stress / "stress-datasets.json")
    if len(stress_records) != 2 or {row["name"] for row in stress_records} != {
        row["name"] for row in protocol["development_generated_stress"]["groups"]
    }:
        raise ValueError("two fixed single-use stress groups required")
    for row in stress_records:
        if (digest(stress / row["stress_matrix"]) != row["stress_matrix_sha256"]
                or digest(stress / row["audit"]) != row["audit_sha256"]):
            raise ValueError("single-use stress material changed")
    if parent["feature_names"][-9:] != protocol["features"] or len(parent["feature_names"]) != 79:
        raise ValueError("public feature schema changed")
    return parent, records, stress_records


def freeze_fit(output):
    output = Path(output).resolve()
    verify_preparation(output)
    target = output / "fit-preregistration.json"
    if target.exists():
        raise ValueError("fit already registered")
    if xgboost.__version__ != "3.4.1":
        raise ValueError("XGBoost version differs from predeclared 3.4.1")
    runner_snapshot = output / "source-snapshot/scripts/phase4/lab_quality_cycle4_fit.py"
    addendum_snapshot = output / "source-snapshot/configs/phase4/lab-quality-cycle4-fit-addendum.json"
    runner_snapshot.parent.mkdir(parents=True, exist_ok=True)
    addendum_snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(__file__, runner_snapshot)
    shutil.copyfile(ADDENDUM, addendum_snapshot)
    write_json(target, {
        "fit_runner_sha256": digest(Path(__file__)),
        "fit_runner_snapshot_sha256": digest(runner_snapshot),
        "addendum_sha256": digest(ADDENDUM),
        "addendum_snapshot_sha256": digest(addendum_snapshot),
        "xgboost_version": xgboost.__version__,
        "status": "registered_before_any_cycle4_fit",
    })
    return read_json(target)


def _verify_fit_freeze(output):
    parent, records, stress_records = verify_preparation(output)
    fit = read_json(Path(output) / "fit-preregistration.json")
    if (fit["fit_runner_sha256"] != digest(Path(__file__))
            or fit["fit_runner_snapshot_sha256"] != digest(Path(output) / "source-snapshot/scripts/phase4/lab_quality_cycle4_fit.py")
            or fit["addendum_sha256"] != digest(ADDENDUM)
            or fit["addendum_snapshot_sha256"] != digest(Path(output) / "source-snapshot/configs/phase4/lab-quality-cycle4-fit-addendum.json")
            or fit["xgboost_version"] != xgboost.__version__):
        raise ValueError("cycle4 fit source/protocol changed")
    return parent, records, stress_records, fit


def part(output, records, world, variant, part_name):
    xs, ys, truths, groups, ids, cases = [], [], [], [], [], []
    for row in records:
        with np.load(Path(output) / row["matrix"], allow_pickle=False) as data:
            mask = data["part"] == part_name
            xs.append(data[f"{world}_{variant}"][mask])
            ys.append(data["observed_labels"][mask])
            truths.append(data["is_fraud"][mask])
            groups.extend([f"{row['prevalence']}:{row['seed']}"] * int(mask.sum()))
            ids.extend(data["event_ids"][mask].tolist())
            cases.extend(data["case_ids"][mask].tolist())
    if not xs or any(len(x) == 0 for x in xs):
        raise ValueError("empty preregistered part")
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(truths), groups, ids, cases


def stress_part(output, records):
    root = Path(output) / "development-generated-stress"
    xs, ys, truths, groups, ids, cases = [], [], [], [], [], []
    for row in records:
        with np.load(root / row["stress_matrix"], allow_pickle=False) as data:
            mask = data["part"] == "stress"
            xs.append(data["X"][mask])
            ys.append(data["observed_labels"][mask])
            truths.append(data["is_fraud"][mask])
            groups.extend([row["name"]] * int(mask.sum()))
            ids.extend(data["event_ids"][mask].tolist())
            cases.extend(data["case_ids"][mask].tolist())
    if not xs or any(len(x) == 0 for x in xs):
        raise ValueError("empty single-use stress part")
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(truths), groups, ids, cases


def _group_metrics(choice, control, protocol):
    decisions = apply_operating_point(choice, control["scores"].tolist())
    labels = control["truth"].tolist()
    groups = control["groups"].tolist()
    by_group = {}
    for group in sorted(set(groups)):
        mask = [index for index, value in enumerate(groups) if value == group]
        by_group[group] = evaluate_acceptance(
            [labels[index] for index in mask], [decisions[index] for index in mask],
            min_recall=0.60, max_fpr=0.005, min_precision=0.50,
        )
    return {"by_group": by_group, "all_groups_passed": all(row["passed"] for row in by_group.values()),
            "threshold": choice["threshold"], "threshold_origin": protocol}


def _slice_metrics(choice, control):
    decisions = np.asarray(
        [decision["flagged"] for decision in apply_operating_point(choice, control["scores"].tolist())],
        dtype=bool,
    )
    labels = control["truth"].astype(bool)
    cases = control["case_ids"]
    groups = control["groups"]
    first_case = np.zeros(len(labels), dtype=bool)
    seen = set()
    for index, (group, case) in enumerate(zip(groups, cases, strict=True)):
        key = group, case
        if key not in seen:
            first_case[index] = True
            seen.add(key)
    definitions = {
        "first_case_attempt": first_case,
        "recipient_no_prior_incoming_30d": control["X"][:, 70] == 0,
        "recipient_no_prior_outflow_30d": control["X"][:, 72] == 0,
    }
    report = {}
    for name, mask in definitions.items():
        tp = int(np.sum(decisions[mask] & labels[mask]))
        fp = int(np.sum(decisions[mask] & ~labels[mask]))
        fraud = int(labels[mask].sum())
        lawful = int((~labels[mask]).sum())
        report[name] = {
            "rows": int(mask.sum()), "fraud_rows": fraud, "tp": tp, "fp": fp,
            "recall": tp / fraud if fraud else None,
            "false_positive_rate": fp / lawful if lawful else None,
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "no_positive_predictions": tp + fp == 0,
        }
    return report


def _control(model, values):
    x, y, truth, groups, ids, cases = values
    scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("nonfinite or out-of-range candidate scores")
    return {"X": x, "labels": y, "truth": truth, "scores": scores,
            "groups": np.asarray(groups), "event_ids": np.asarray(ids),
            "case_ids": np.asarray(cases)}


def fit_one(output, candidate):
    output = Path(output).resolve()
    parent, records, stress_records, fit = _verify_fit_freeze(output)
    if candidate not in CANDIDATES:
        raise ValueError("unregistered candidate")
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    protocol = read_json(PROTOCOL)
    origin = CANDIDATES[candidate]["world"]
    x, y, _, _, _, _ = part(output, records, origin, "nominal", "train")
    if set(y.tolist()) != {0, 1}:
        raise ValueError("both observed training classes required")
    model = build_pipeline(candidate, protocol["model_comparison"]["parameters"])
    model.fit(x, y)
    controls = {}
    for world in ("old", "new"):
        for variant in VARIANTS:
            controls[f"{world}_{variant}"] = _control(
                model, part(output, records, world, variant, "validation"),
            )
    controls["single_use"] = _control(model, stress_part(output, stress_records))
    selected = controls[f"{origin}_nominal"]
    choice = choose_grouped_operating_point(
        selected["labels"].tolist(), selected["scores"].tolist(), selected["groups"].tolist(),
        max_fpr=0.005, min_precision=0.50,
    )
    evaluated = {name: _group_metrics(choice, control, origin) for name, control in controls.items()}
    slices = {name: _slice_metrics(choice, control) for name, control in controls.items()}
    joblib.dump(model, directory / "pipeline.joblib")
    saved_controls = {}
    for name, control in controls.items():
        for field in ("scores", "labels", "truth", "groups", "event_ids", "case_ids"):
            saved_controls[f"{name}_{field}"] = control[field]
    np.savez_compressed(directory / "validation-controls.npz", **saved_controls)
    manifest = {
        "candidate_id": candidate, "trained_world": origin,
        "final_eligible_world": origin == "new",
        "selected_indices": CANDIDATES[candidate]["columns"],
        "feature_names": parent["feature_names"],
        "parameters": protocol["model_comparison"]["parameters"],
        "protocol_sha256": parent["protocol_sha256"],
        "addendum_sha256": fit["addendum_sha256"],
        "source_sha256": parent["source_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "input_sha256": {row["dataset_id"]: row["matrix_sha256"] for row in records},
        "stress_input_sha256": {row["name"]: row["stress_matrix_sha256"] for row in stress_records},
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "validation_and_stress": evaluated,
        "error_slices": slices,
        "versions": {**runtime_context()["versions"], "xgboost": xgboost.__version__},
    }
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle4_fit", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"reload verification failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "selection": choice,
            "origin_nominal_passed": evaluated[f"{origin}_nominal"]["all_groups_passed"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_hash):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_hash:
        raise ValueError("candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    output = directory.parents[1]
    parent, records, stress_records, fit = _verify_fit_freeze(output)
    if (manifest["protocol_sha256"] != parent["protocol_sha256"]
            or manifest["addendum_sha256"] != fit["addendum_sha256"]
            or manifest["source_sha256"] != parent["source_sha256"]
            or manifest["fit_runner_sha256"] != fit["fit_runner_sha256"]
            or manifest["input_sha256"] != {row["dataset_id"]: row["matrix_sha256"] for row in records}
            or manifest["stress_input_sha256"] != {row["name"]: row["stress_matrix_sha256"] for row in stress_records}):
        raise ValueError("candidate provenance mismatch")
    if (digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]
            or digest(directory / "validation-controls.npz") != manifest["controls_sha256"]):
        raise ValueError("candidate artifact changed")
    if manifest["versions"] != {**runtime_context()["versions"], "xgboost": xgboost.__version__}:
        raise ValueError("runtime version mismatch")
    model = joblib.load(directory / "pipeline.joblib")
    if (not isinstance(model, Pipeline)
            or list(model.named_steps) != ["public_columns", "observed_columns", "classifier"]
            or model.named_steps["public_columns"].transformers_[0][2] != manifest["selected_indices"]):
        raise ValueError("saved Pipeline contract or feature selector differs")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
        for world in ("old", "new"):
            for variant in VARIANTS:
                name = f"{world}_{variant}"
                values = part(output, records, world, variant, "validation")
                actual = model.predict_proba(values[0])[:, 1]
                if (saved[f"{name}_event_ids"].tolist() != values[4]
                        or saved[f"{name}_groups"].tolist() != values[3]):
                    raise ValueError("reload control row identity/order differs")
                error = float(np.max(np.abs(actual - saved[f"{name}_scores"])))
                if error != 0:
                    raise ValueError("reload score parity failed")
                parity[name] = {"rows": len(actual), "max_abs_error": error}
        values = stress_part(output, stress_records)
        actual = model.predict_proba(values[0])[:, 1]
        if (saved["single_use_event_ids"].tolist() != values[4]
                or saved["single_use_groups"].tolist() != values[3]):
            raise ValueError("single-use reload row order differs")
        error = float(np.max(np.abs(actual - saved["single_use_scores"])))
        if error != 0:
            raise ValueError("single-use reload score parity failed")
        parity["single_use"] = {"rows": len(actual), "max_abs_error": error}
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
