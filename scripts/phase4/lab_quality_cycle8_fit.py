"""Four registered capacity and confirmation-head fits on frozen public data."""

import argparse
import json
import shutil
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
from scripts.phase4.lab_quality_confirmation_heads import ConfirmationHeadsClassifier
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
from scripts.phase4.lab_quality_cycle7 import PROTOCOL as CYCLE7_PROTOCOL
from scripts.phase4.lab_quality_cycle7_fit import (
    augmented_train,
)
from scripts.phase4.lab_quality_cycle7_fit import (
    verify_fit_freeze as verify_cycle7_fit_freeze,
)

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle8.json"
CANDIDATES = tuple(row["name"] for row in read_json(PROTOCOL)["candidates"])
SOURCE_FILES = (
    "scripts/phase4/lab_quality_cycle8_fit.py",
    "scripts/phase4/lab_quality_cycle8_supervise.py",
    "scripts/phase4/test_lab_quality_cycle8.py",
    "scripts/phase4/lab_quality_confirmation_heads.py",
    "scripts/phase4/lab_quality_cycle7_fit.py",
    "scripts/phase4/lab_quality_cycle7.py",
    "scripts/phase4/lab_quality_cycle6.py",
    "scripts/phase4/lab_quality_cycle5_fit.py",
    "scripts/phase4/issue9_supervisor.py",
)
EXPECTED_CANDIDATES = (
    "capacity_85_xgb", "capacity_85_catboost",
    "heads_85_xgb", "heads_85_catboost",
)


def _entry(candidate):
    entries = {row["name"]: row for row in read_json(PROTOCOL)["candidates"]}
    if candidate not in entries:
        raise ValueError("cycle8 candidate not registered")
    return entries[candidate]


def candidate_parameters(candidate):
    entry = _entry(candidate)
    base = read_json(CYCLE5_PROTOCOL)["model_comparison"][f"{entry['family']}_parameters"]
    return {**base, **entry["parameters_override"]}


def build_model(candidate):
    entry = _entry(candidate)
    parameters = candidate_parameters(candidate)
    classifier = (XGBClassifier(**parameters, missing=np.nan)
                  if entry["family"] == "xgb" else CatBoostClassifier(**parameters))
    if entry["construction"] == "public_confirmation_heads":
        return ConfirmationHeadsClassifier(classifier)
    if entry["construction"] != "single_regularized_capacity":
        raise ValueError("unknown cycle8 candidate construction")
    return Pipeline([
        ("public_columns", ColumnTransformer(
            [("selected", "passthrough", list(range(85)))], remainder="drop")),
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", classifier),
    ])


def choose_candidate(manifests, resources, schedule):
    eligible = [name for name in schedule
                if manifests[name]["globally_eligible"]
                and resources[name]["status"] == "succeeded"]
    return max(eligible, key=lambda name: (
        manifests[name]["selection"]["min_recall"],
        -manifests[name]["selection"]["max_fpr"],
        -schedule.index(name),
    )) if eligible else None


def _check_protocol(protocol):
    if (protocol["status"] != "prefit_frozen_before_fit"
            or tuple(row["name"] for row in protocol["candidates"]) != EXPECTED_CANDIDATES
            or protocol["maximum_new_outer_fit_attempts"] != 4
            or protocol["maximum_new_inner_classifier_fits"] != 6
            or sum(row["inner_classifier_fits"] for row in protocol["candidates"]) != 6
            or protocol["training_worlds"] != [
                "nominal", "increased_mixed_use", "quarter_manager_device_rotation",
                "delayed_noisy_reports", "more_stolen_keys",
            ]):
        raise ValueError("cycle8 schedule, training or attempt bound changed")
    for row in protocol["candidates"]:
        expected_family = "xgb" if row["name"].endswith("xgb") else "catboost"
        expected_kind = ("single_regularized_capacity" if row["name"].startswith("capacity")
                         else "public_confirmation_heads")
        expected_paired = "density_85_xgb" if expected_family == "xgb" else "density_85_catboost"
        if (row["family"] != expected_family or row["construction"] != expected_kind
                or row["paired_cycle7_baseline"] != expected_paired
                or row["inner_classifier_fits"] != (1 if expected_kind.startswith("single") else 2)
                or (expected_kind == "public_confirmation_heads" and row["parameters_override"] != {})):
            raise ValueError("cycle8 candidate lineage or head definition changed")


def _source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def _parent(parent, protocol):
    parent = Path(parent).resolve()
    frozen7, index7, fit7 = verify_cycle7_fit_freeze(parent)
    source = protocol["source"]
    expected = {
        "cycle7_protocol_sha256": digest(CYCLE7_PROTOCOL),
        "cycle7_preregistration_sha256": digest(parent / "preregistration.json"),
        "cycle7_fit_preregistration_sha256": digest(parent / "fit-preregistration.json"),
        "cycle7_worlds_index_sha256": digest(parent / "worlds-index.json"),
        "cycle7_selection_sha256": digest(parent / "selection.json"),
    }
    if any(source[name] != value for name, value in expected.items()):
        raise ValueError("cycle8 frozen cycle7 parent changed")
    selection = read_json(parent / "selection.json")
    if (selection["selected"] is not None
            or selection["status"] != "no_development_quality_candidate_final_closed"):
        raise ValueError("cycle8 requires negative cycle7 selection")
    for candidate in ("density_85_xgb", "density_85_catboost"):
        manifest = parent / "candidates" / candidate / "manifest.json"
        resource = parent / f"resources-fit-{candidate}.json"
        if (source["cycle7_baseline_manifests_sha256"][candidate] != digest(manifest)
                or source["cycle7_resource_reports_sha256"][candidate] != digest(resource)):
            raise ValueError("cycle8 baseline result changed")
    first = read_json(parent / "resources-fit-density_85_xgb.json")
    second = read_json(parent / "resources-fit-density_85_catboost.json")
    if (first["status"] != "incomplete" or first["reason"] != "descendants_after_worker_exit"
            or first["descendants_after_cleanup"] is not False or first["returncode"] != 0
            or second["status"] != "succeeded"):
        raise ValueError("cycle8 operational baseline disclosure changed")
    if (len(frozen7["feature_names"]) != 85
            or set(index7) != set(read_json(CYCLE7_PROTOCOL)["worlds"])
            or fit7["worlds_index_sha256"] != source["cycle7_worlds_index_sha256"]):
        raise ValueError("cycle8 85-column source world changed")
    return parent, frozen7


def freeze(parent, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle8 output must be fresh before any fit")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    parent, frozen7 = _parent(parent, protocol)
    output.mkdir(parents=True)
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle8.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    record = {
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": _source_hashes(),
        "cycle7_path": str(parent),
        "cycle7_selection_sha256": digest(parent / "selection.json"),
        "cycle7_worlds_index_sha256": digest(parent / "worlds-index.json"),
        "cycle7_fit_preregistration_sha256": digest(parent / "fit-preregistration.json"),
        "feature_names": frozen7["feature_names"],
        "versions": _versions(),
        "status": "registered_before_any_cycle8_fit",
    }
    write_json(output / "fit-preregistration.json", record)
    return record


def verify_freeze(output):
    output = Path(output).resolve()
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    frozen = read_json(output / "fit-preregistration.json")
    parent, frozen7 = _parent(frozen["cycle7_path"], protocol)
    if (frozen["protocol_sha256"] != digest(PROTOCOL)
            or frozen["source_sha256"] != _source_hashes()
            or frozen["cycle7_selection_sha256"] != digest(parent / "selection.json")
            or frozen["cycle7_worlds_index_sha256"] != digest(parent / "worlds-index.json")
            or frozen["cycle7_fit_preregistration_sha256"] != digest(parent / "fit-preregistration.json")
            or frozen["feature_names"] != frozen7["feature_names"]
            or frozen["versions"] != _versions()):
        raise ValueError("cycle8 source, parent, feature schema or runtime changed")
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle8.json"):
        if digest(ROOT / name) != digest(output / "source-snapshot" / name):
            raise ValueError(f"cycle8 source snapshot changed: {name}")
    return parent, frozen, protocol


def _control(model, parent, kind):
    root = parent / "worlds" / kind
    records = read_json(root / "datasets.json")
    part = "stress" if kind == "single_use_recipients" else "validation"
    return _scored(model, _part(root, records, part))


def fit_one(output, candidate):
    output = Path(output).resolve()
    parent, frozen, protocol = verify_freeze(output)
    entry = _entry(candidate)
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("cycle8 candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    matrix, labels, weights = augmented_train(parent)
    if (matrix.shape[1] != 85 or set(labels.tolist()) != {0, 1}
            or not np.isclose(weights.sum(), len(labels) / 5)):
        raise ValueError("cycle8 train feature width, labels or event weights differ")
    model = build_model(candidate)
    if entry["construction"] == "public_confirmation_heads":
        model.fit(matrix, labels, sample_weight=weights)
    else:
        model.fit(matrix, labels, classifier__sample_weight=weights)
    controls = {kind: _control(model, parent, kind)
                for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)}
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(), nominal["scores"].tolist(),
        nominal["groups"].tolist(), max_fpr=0.005, min_precision=0.50,
    )
    evaluation = {kind: _evaluate(choice, value) for kind, value in controls.items()}
    eligible = (evaluation["nominal"]["all_groups_passed"]
                and all(evaluation[kind]["all_groups_passed"] for kind in REQUIRED_STRESS))
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz",
                        **{f"{kind}_{field}": values for kind, control in controls.items()
                           for field, values in control.items()})
    paired_path = parent / "candidates" / entry["paired_cycle7_baseline"] / "manifest.json"
    manifest = {
        "candidate_id": candidate,
        "paired_cycle7_baseline": entry["paired_cycle7_baseline"],
        "paired_cycle7_manifest_sha256": digest(paired_path),
        "construction": entry["construction"], "family": entry["family"],
        "inner_classifier_fits": entry["inner_classifier_fits"],
        "parameters": candidate_parameters(candidate),
        "feature_names": frozen["feature_names"], "selected_indices": list(range(85)),
        "training_worlds": protocol["training_worlds"],
        "augmented_train_rows": len(matrix), "unique_train_events": len(matrix) // 5,
        "per_original_event_total_weight": 1.0,
        "protocol_sha256": frozen["protocol_sha256"],
        "source_sha256": frozen["source_sha256"],
        "cycle7_worlds_index_sha256": frozen["cycle7_worlds_index_sha256"],
        "fit_runner_sha256": digest(Path(__file__)),
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "evaluation": evaluation,
        "globally_eligible": eligible, "versions": frozen["versions"],
    }
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle8_fit", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"cycle8 reload parity failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "globally_eligible": eligible,
            "nominal_min_recall": choice["min_recall"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_sha256):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("cycle8 candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    parent, frozen, protocol = verify_freeze(directory.parents[1])
    candidate = manifest["candidate_id"]
    entry = _entry(candidate)
    if (manifest["paired_cycle7_baseline"] != entry["paired_cycle7_baseline"]
            or manifest["paired_cycle7_manifest_sha256"] != digest(
                parent / "candidates" / entry["paired_cycle7_baseline"] / "manifest.json")
            or manifest["construction"] != entry["construction"]
            or manifest["family"] != entry["family"]
            or manifest["inner_classifier_fits"] != entry["inner_classifier_fits"]
            or manifest["parameters"] != candidate_parameters(candidate)
            or manifest["feature_names"] != frozen["feature_names"]
            or manifest["selected_indices"] != list(range(85))
            or manifest["training_worlds"] != protocol["training_worlds"]
            or manifest["augmented_train_rows"] != 539970
            or manifest["unique_train_events"] != 107994
            or manifest["per_original_event_total_weight"] != 1.0
            or manifest["protocol_sha256"] != frozen["protocol_sha256"]
            or manifest["source_sha256"] != frozen["source_sha256"]
            or manifest["cycle7_worlds_index_sha256"] != frozen["cycle7_worlds_index_sha256"]
            or manifest["fit_runner_sha256"] != digest(Path(__file__))
            or manifest["versions"] != frozen["versions"]
            or manifest["pipeline_sha256"] != digest(directory / "pipeline.joblib")
            or manifest["controls_sha256"] != digest(directory / "validation-controls.npz")):
        raise ValueError("cycle8 candidate provenance changed")
    model = joblib.load(directory / "pipeline.joblib")
    if entry["construction"] == "public_confirmation_heads":
        if (not isinstance(model, ConfirmationHeadsClassifier)
                or model.n_features_in_ != 85
                or not hasattr(model, "verified_head_")
                or not hasattr(model, "other_head_")):
            raise ValueError("cycle8 public-head model contract changed")
    elif (not isinstance(model, Pipeline)
          or list(model.named_steps) != ["public_columns", "observed_columns", "classifier"]
          or model.named_steps["public_columns"].transformers_[0][2] != list(range(85))):
        raise ValueError("cycle8 capacity model input contract changed")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            root = parent / "worlds" / kind
            records = read_json(root / "datasets.json")
            part = "stress" if kind == "single_use_recipients" else "validation"
            values = _part(root, records, part)
            actual = np.asarray(model.predict_proba(values[0])[:, 1], dtype=np.float64)
            if (saved[f"{kind}_event_ids"].tolist() != values[4].tolist()
                    or saved[f"{kind}_groups"].tolist() != values[3].tolist()
                    or saved[f"{kind}_case_ids"].tolist() != values[5].tolist()
                    or not np.array_equal(saved[f"{kind}_labels"], values[1])
                    or not np.array_equal(saved[f"{kind}_truth"], values[2])
                    or not np.array_equal(saved[f"{kind}_scores"], actual)):
                raise ValueError(f"cycle8 {kind} reload parity failed")
            parity[kind] = {"rows": len(actual), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def select_candidate(output):
    output = Path(output).resolve()
    parent, frozen, protocol = verify_freeze(output)
    if (output / "selection.json").exists():
        raise ValueError("cycle8 selection already frozen")
    manifests, resources = {}, {}
    for candidate in CANDIDATES:
        directory = output / "candidates" / candidate
        if read_json(directory / "state.json") != {"status": "complete", "candidate_id": candidate}:
            raise ValueError("cycle8 candidate did not save a complete model")
        verify_candidate(directory, digest(directory / "manifest.json"))
        manifests[candidate] = read_json(directory / "manifest.json")
        resources[candidate] = read_json(output / f"resources-fit-{candidate}.json")
        if resources[candidate]["stage"] != f"fit-{candidate}":
            raise ValueError("cycle8 resource report stage changed")
    winner = choose_candidate(manifests, resources, CANDIDATES)
    paired = {candidate: {
        "nominal_min_recall": read_json(parent / "candidates" /
                                        _entry(candidate)["paired_cycle7_baseline"] /
                                        "manifest.json")["selection"]["min_recall"],
        "manifest_sha256": digest(parent / "candidates" /
                                  _entry(candidate)["paired_cycle7_baseline"] / "manifest.json"),
    } for candidate in CANDIDATES}
    result = {
        "selected": winner,
        "threshold": manifests[winner]["selection"]["threshold"] if winner else None,
        "status": "development_gates_passed_final_still_closed" if winner else
                  "no_development_quality_and_operational_candidate_final_closed",
        "scientifically_eligible": [name for name in CANDIDATES
                                   if manifests[name]["globally_eligible"]],
        "operationally_eligible": [name for name in CANDIDATES
                                    if resources[name]["status"] == "succeeded"],
        "paired_cycle7_baselines": paired,
        "candidate_manifest_sha256": {
            name: digest(output / "candidates" / name / "manifest.json") for name in CANDIDATES},
        "resource_report_sha256": {
            name: digest(output / f"resources-fit-{name}.json") for name in CANDIDATES},
        "protocol_sha256": frozen["protocol_sha256"],
    }
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", nargs=2, metavar=("CYCLE7", "OUTPUT"))
    parser.add_argument("--verify-freeze", type=Path)
    parser.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze(*(Path(value) for value in args.freeze))
    elif args.verify_freeze:
        verify_freeze(args.verify_freeze)
        result = {"verified": True}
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
