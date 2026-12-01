"""Bounded train-only five-world augmentation of frozen cycle-5 public features."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.pipeline import Pipeline

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle5_fit import CANDIDATES as CYCLE5_CANDIDATES
from scripts.phase4.lab_quality_cycle5_fit import (
    DIAGNOSTIC_CONTROLS,
    REQUIRED_STRESS,
    _controls,
    _evaluate,
    _part,
    _verify_fit_freeze,
    _versions,
    build_pipeline,
)

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle6.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle6.py",
    "scripts/phase4/lab_quality_cycle6_supervise.py",
    "scripts/phase4/test_lab_quality_cycle6.py",
)
CANDIDATES = {
    "augmented_71_xgb": "combined_71_xgb",
    "augmented_71_catboost": "combined_71_catboost",
}


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def stack_augmented_training(parts):
    """Require the same original train events in every observable world."""
    if len(parts) < 2:
        raise ValueError("at least two aligned training worlds required")
    reference = parts[0]
    if not len(reference[0]):
        raise ValueError("training part is empty")
    for current in parts[1:]:
        if any(not np.array_equal(first, second)
               for first, second in zip(reference[1:], current[1:], strict=True)):
            raise ValueError("augmented training changes labels, identity, case or group")
        if current[0].shape != reference[0].shape:
            raise ValueError("augmented training feature width or rows differ")
    matrix = np.concatenate([part[0] for part in parts], axis=0)
    labels = np.tile(reference[1], len(parts))
    weights = np.full(len(matrix), 1.0 / len(parts), dtype=np.float64)
    group_event_keys = list(zip(reference[3].tolist(), reference[4].tolist(), strict=True))
    if len(set(group_event_keys)) != len(group_event_keys):
        raise ValueError("original training group-event identity repeats")
    if np.isnan(matrix).all(axis=0).all():
        raise ValueError("augmented training has no observed features")
    return matrix, labels, weights


def _parent(output):
    protocol = read_json(PROTOCOL)
    parent = Path(output).resolve()
    cycle5, records, index, fit = _verify_fit_freeze(parent)
    source = protocol["source"]
    if (source["cycle5_protocol_sha256"] != cycle5["protocol_sha256"]
            or source["cycle5_primary_index_sha256"] != digest(parent / "paired-datasets.json")
            or source["cycle5_stress_index_sha256"] != digest(parent /
                                                               "development-stress/stress-index.json")):
        raise ValueError("cycle6 frozen cycle5 source differs")
    selection = read_json(parent / "selection.json")
    if selection["status"] != source["cycle5_selection"] or selection["selected"] is not None:
        raise ValueError("cycle6 requires the exact negative cycle5 development result")
    if (protocol["training_worlds"] != ["nominal", "increased_mixed_use",
                                        "quarter_manager_device_rotation",
                                        "delayed_noisy_reports", "more_stolen_keys"]
            or protocol["required_stress"] != list(REQUIRED_STRESS)
            or [item["name"] for item in protocol["candidates"]] != list(CANDIDATES)
            or any(item["paired_cycle5_baseline"] != CANDIDATES[item["name"]]
                   for item in protocol["candidates"])):
        raise ValueError("cycle6 train worlds, stress or schedule differs")
    for baseline, expected in source["baseline_candidate_manifest_sha256"].items():
        if (baseline not in CANDIDATES.values()
                or digest(parent / "candidates" / baseline / "manifest.json") != expected):
            raise ValueError("cycle6 paired cycle5 baseline changed")
    return parent, protocol, records, index, fit


def freeze(output, cycle5):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle6 output must be fresh before any fit")
    parent, protocol, records, index, fit = _parent(cycle5)
    if protocol["maximum_new_fit_attempts"] != 2 or not protocol["resources_from_cycle5"]:
        raise ValueError("cycle6 bound differs from two identical-parameter fits")
    output.mkdir(parents=True)
    (output / "source-snapshot").mkdir()
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle6.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    value = {
        "protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
        "cycle5_path": str(parent),
        "cycle5_fit_preregistration_sha256": digest(parent / "fit-preregistration.json"),
        "cycle5_selection_sha256": digest(parent / "selection.json"),
        "cycle5_primary_index_sha256": digest(parent / "paired-datasets.json"),
        "cycle5_stress_index_sha256": digest(parent / "development-stress/stress-index.json"),
        "cycle5_input_sha256": {row["dataset_id"]: row["matrix_sha256"] for row in records},
        "cycle5_stress_kinds": list(index), "versions": _versions(),
        "status": "registered_before_any_cycle6_fit",
    }
    write_json(output / "preregistration.json", value)
    return value


def verify_freeze(output):
    output = Path(output).resolve()
    frozen = read_json(output / "preregistration.json")
    if (frozen["protocol_sha256"] != digest(PROTOCOL)
            or frozen["source_sha256"] != source_hashes()
            or frozen["versions"] != _versions()):
        raise ValueError("cycle6 protocol, runner or runtime changed after freeze")
    for name, expected in frozen["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError("cycle6 source snapshot changed")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle6.json") != frozen["protocol_sha256"]:
        raise ValueError("cycle6 protocol snapshot changed")
    parent, protocol, records, index, fit = _parent(frozen["cycle5_path"])
    if (digest(parent / "fit-preregistration.json") != frozen["cycle5_fit_preregistration_sha256"]
            or digest(parent / "selection.json") != frozen["cycle5_selection_sha256"]
            or digest(parent / "paired-datasets.json") != frozen["cycle5_primary_index_sha256"]
            or digest(parent / "development-stress/stress-index.json") != frozen["cycle5_stress_index_sha256"]
            or {row["dataset_id"]: row["matrix_sha256"] for row in records} !=
            frozen["cycle5_input_sha256"]
            or list(index) != frozen["cycle5_stress_kinds"]):
        raise ValueError("cycle6 source input changed after freeze")
    return parent, protocol, records, index, fit, frozen


def augmented_train(parent, protocol, records):
    parts = []
    for world in protocol["training_worlds"]:
        if world == "nominal":
            parts.append(_part(parent, records, "train"))
        else:
            root = parent / "development-stress" / world
            rows = read_json(root / "datasets.json")
            parts.append(_part(root, rows, "train"))
    return stack_augmented_training(parts)


def _flatten_controls(controls):
    return {f"{name}_{field}": values for name, control in controls.items()
            for field, values in control.items()}


def fit_one(output, candidate):
    output = Path(output).resolve()
    parent, protocol, records, index, fit, frozen = verify_freeze(output)
    if candidate not in CANDIDATES:
        raise ValueError("cycle6 candidate not preregistered")
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("cycle6 candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    matrix, labels, weights = augmented_train(parent, protocol, records)
    if set(labels.tolist()) != {0, 1} or not np.isclose(weights.sum(), len(labels) / 5):
        raise ValueError("cycle6 weighted training classes or event mass differ")
    base_name = CANDIDATES[candidate]
    model = build_pipeline(base_name, read_json(parent / "source-snapshot/configs/phase4/lab-quality-cycle5.json"))
    model.fit(matrix, labels, classifier__sample_weight=weights)
    controls = _controls(parent, records, index, model)
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(), nominal["scores"].tolist(), nominal["groups"].tolist(),
        max_fpr=0.005, min_precision=0.50,
    )
    evaluation = {name: _evaluate(choice, control) for name, control in controls.items()}
    eligible = (evaluation["nominal"]["all_groups_passed"]
                and all(evaluation[name]["all_groups_passed"] for name in REQUIRED_STRESS))
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz", **_flatten_controls(controls))
    baseline = read_json(parent / "candidates" / base_name / "manifest.json")
    manifest = {
        "candidate_id": candidate, "paired_cycle5_baseline": base_name,
        "paired_baseline_manifest_sha256": digest(parent / "candidates" / base_name /
                                                  "manifest.json"),
        "same_parameters": baseline["parameters"] ==
                           read_json(parent / "source-snapshot/configs/phase4/lab-quality-cycle5.json")
                           ["model_comparison"][f"{CYCLE5_CANDIDATES[base_name]['family']}_parameters"],
        "selected_indices": CYCLE5_CANDIDATES[base_name]["columns"],
        "training_worlds": protocol["training_worlds"], "per_event_total_weight": 1.0,
        "augmented_train_rows": len(matrix), "unique_train_events": len(matrix) // 5,
        "protocol_sha256": frozen["protocol_sha256"],
        "source_sha256": frozen["source_sha256"],
        "cycle5_primary_index_sha256": frozen["cycle5_primary_index_sha256"],
        "cycle5_stress_index_sha256": frozen["cycle5_stress_index_sha256"],
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "evaluation": evaluation, "globally_eligible": eligible,
        "versions": frozen["versions"],
    }
    if not manifest["same_parameters"]:
        raise ValueError("cycle6 classifier parameters differ from paired cycle5 baseline")
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle6", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"cycle6 model reload parity failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "globally_eligible": eligible,
            "nominal_min_recall": choice["min_recall"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_hash):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_hash:
        raise ValueError("cycle6 candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    output = directory.parents[1]
    parent, protocol, records, index, fit, frozen = verify_freeze(output)
    candidate = manifest["candidate_id"]
    if (candidate not in CANDIDATES
            or manifest["paired_cycle5_baseline"] != CANDIDATES[candidate]
            or manifest["protocol_sha256"] != frozen["protocol_sha256"]
            or manifest["source_sha256"] != frozen["source_sha256"]
            or manifest["cycle5_primary_index_sha256"] != frozen["cycle5_primary_index_sha256"]
            or manifest["cycle5_stress_index_sha256"] != frozen["cycle5_stress_index_sha256"]
            or manifest["versions"] != frozen["versions"]
            or manifest["selected_indices"] != CYCLE5_CANDIDATES[CANDIDATES[candidate]]["columns"]
            or manifest["training_worlds"] != protocol["training_worlds"]
            or digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]
            or digest(directory / "validation-controls.npz") != manifest["controls_sha256"]):
        raise ValueError("cycle6 candidate provenance changed")
    model = joblib.load(directory / "pipeline.joblib")
    if (not isinstance(model, Pipeline)
            or list(model.named_steps) != ["public_columns", "observed_columns", "classifier"]
            or model.named_steps["public_columns"].transformers_[0][2] != manifest["selected_indices"]):
        raise ValueError("cycle6 saved model input contract changed")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            if kind == "nominal":
                values = _part(parent, records, "validation")
            else:
                root = parent / "development-stress" / kind
                rows = read_json(root / "datasets.json")
                values = _part(root, rows, "stress" if kind == "single_use_recipients"
                               else "validation")
            scores = np.asarray(model.predict_proba(values[0])[:, 1], dtype=np.float64)
            if (saved[f"{kind}_event_ids"].tolist() != values[4].tolist()
                    or saved[f"{kind}_groups"].tolist() != values[3].tolist()
                    or not np.array_equal(saved[f"{kind}_scores"], scores)):
                raise ValueError(f"cycle6 {kind} reload score or row parity failed")
            parity[kind] = {"rows": len(scores), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def select_candidate(output):
    output = Path(output).resolve()
    verify_freeze(output)
    if (output / "selection.json").exists():
        raise ValueError("cycle6 selection already frozen")
    manifests = []
    for candidate in CANDIDATES:
        directory = output / "candidates" / candidate
        if read_json(directory / "state.json") != {"status": "complete", "candidate_id": candidate}:
            raise ValueError("both cycle6 candidates must complete")
        verify_candidate(directory, digest(directory / "manifest.json"))
        manifests.append(read_json(directory / "manifest.json"))
    eligible = [item for item in manifests if item["globally_eligible"]]
    winner = max(eligible, key=lambda item: (
        item["selection"]["min_recall"], -item["selection"]["max_fpr"],
        -list(CANDIDATES).index(item["candidate_id"]),
    )) if eligible else None
    parent = Path(read_json(output / "preregistration.json")["cycle5_path"])
    baselines = {candidate: {"nominal_min_recall": read_json(parent / "candidates" / baseline /
                                                            "manifest.json")["selection"]["min_recall"],
                             "manifest_sha256": digest(parent / "candidates" / baseline /
                                                        "manifest.json")}
                 for candidate, baseline in CANDIDATES.items()}
    result = {"selected": winner["candidate_id"] if winner else None,
              "threshold": winner["selection"]["threshold"] if winner else None,
              "status": "development_gates_passed_final_still_closed" if winner else
                        "no_development_quality_candidate_final_closed",
              "eligible": [item["candidate_id"] for item in eligible],
              "paired_cycle5_baselines": baselines,
              "candidate_manifest_sha256": {name: digest(output / "candidates" / name /
                                                        "manifest.json") for name in CANDIDATES}}
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", nargs=2, metavar=("CYCLE6_OUTPUT", "CYCLE5_SOURCE"))
    parser.add_argument("--fit", nargs=2, metavar=("CYCLE6_OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze(Path(args.freeze[0]), Path(args.freeze[1]))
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
