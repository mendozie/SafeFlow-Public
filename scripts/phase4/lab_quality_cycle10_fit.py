"""One data-only confirmation-head fit with old development controls."""

import argparse
import gc
import json
from pathlib import Path

import joblib
import numpy as np
from xgboost import XGBClassifier

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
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
from scripts.phase4.lab_quality_cycle6 import stack_augmented_training
from scripts.phase4.lab_quality_cycle8_fit import build_model, candidate_parameters
from scripts.phase4.lab_quality_cycle10 import (
    PROTOCOL,
    SOURCE_FILES,
    TRAINING_WORLDS,
    source_hashes,
    verify_preparation,
)

CANDIDATE = "expanded_train_heads_85_xgb"


def _combined_part(old_root, old_rows, new_root, new_rows):
    old = _part(old_root, old_rows, "train")
    new = _part(new_root, new_rows, "train")
    if old[0].shape != (107994, 85) or new[0].shape != (120000, 85):
        raise ValueError("cycle10 old or new train matrix count/schema differs")
    if set(old[3].tolist()) & set(new[3].tolist()):
        raise ValueError("cycle10 old/new dataset namespace overlaps")
    return tuple(np.concatenate((left, right)) for left, right in zip(old, new, strict=True))


def expanded_train(cycle7, output):
    parts = []
    for world in TRAINING_WORLDS:
        old_root = cycle7 / "worlds" / world
        new_root = output / "worlds" / world
        parts.append(
            _combined_part(
                old_root,
                read_json(old_root / "datasets.json"),
                new_root,
                read_json(new_root / "datasets.json"),
            )
        )
    matrix, labels, weights = stack_augmented_training(parts)
    del parts
    gc.collect()
    if (
        matrix.shape != (1139970, 85)
        or set(labels.tolist()) != {0, 1}
        or not np.allclose(weights, 0.2)
        or not np.isclose(weights.sum(), 227994)
    ):
        raise ValueError("cycle10 weighted five-world train stack changed")
    return matrix, labels, weights


def freeze_fit(output):
    output = Path(output).resolve()
    registered, index = verify_preparation(output)
    path = output / "fit-preregistration.json"
    if path.exists() or (output / "candidates" / CANDIDATE).exists():
        raise ValueError("cycle10 fit already registered or attempted")
    baseline = Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
    params = candidate_parameters("heads_85_xgb")
    if (
        digest(baseline) != read_json(PROTOCOL)["source"]["paired_cycle8_heads_xgb_manifest_sha256"]
        or params != read_json(CYCLE5_PROTOCOL)["model_comparison"]["xgb_parameters"]
        or set(index) != set(TRAINING_WORLDS)
    ):
        raise ValueError("cycle10 baseline recipe or train worlds changed")
    result = {
        "status": "registered_before_one_cycle10_outer_fit",
        "registration_sha256": digest(output / "registration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "worlds_index_sha256": digest(output / "worlds-index.json"),
        "generation_freeze_sha256": digest(output / "generation-freeze.json"),
        "identity_audit_sha256": digest(output / "h3/identity-audit.json"),
        "cycle7_worlds_index_sha256": digest(Path(registered["cycle7_path"]) / "worlds-index.json"),
        "paired_cycle8_manifest_sha256": digest(baseline),
        "model_parameters": params,
        "selected_indices": list(range(85)),
        "versions": _versions(),
        "fit_runner_sha256": digest(Path(__file__)),
        "training_worlds": list(TRAINING_WORLDS),
        "outer_fit_attempts": 1,
        "inner_classifier_fits": 2,
    }
    write_json(path, result)
    return result


def verify_fit_freeze(output):
    output = Path(output).resolve()
    registered, index = verify_preparation(output)
    frozen = read_json(output / "fit-preregistration.json")
    expected = {
        "registration_sha256": digest(output / "registration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "worlds_index_sha256": digest(output / "worlds-index.json"),
        "generation_freeze_sha256": digest(output / "generation-freeze.json"),
        "identity_audit_sha256": digest(output / "h3/identity-audit.json"),
        "cycle7_worlds_index_sha256": digest(Path(registered["cycle7_path"]) / "worlds-index.json"),
        "paired_cycle8_manifest_sha256": digest(
            Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
        ),
        "model_parameters": candidate_parameters("heads_85_xgb"),
        "selected_indices": list(range(85)),
        "versions": _versions(),
        "fit_runner_sha256": digest(Path(__file__)),
        "training_worlds": list(TRAINING_WORLDS),
        "outer_fit_attempts": 1,
        "inner_classifier_fits": 2,
    }
    if frozen != {"status": "registered_before_one_cycle10_outer_fit", **expected}:
        raise ValueError("cycle10 fit registration, data, code or recipe changed")
    if set(index) != set(TRAINING_WORLDS):
        raise ValueError("cycle10 five train worlds changed")
    for name in SOURCE_FILES:
        if digest(ROOT / name) != frozen["source_sha256"][name]:
            raise ValueError(f"cycle10 training source changed: {name}")
    return registered, frozen


def _control(model, cycle7, kind):
    root = cycle7 / "worlds" / kind
    records = read_json(root / "datasets.json")
    part = "stress" if kind == "single_use_recipients" else "validation"
    return _scored(model, _part(root, records, part))


def fit_one(output):
    output = Path(output).resolve()
    registered, frozen = verify_fit_freeze(output)
    candidate = output / "candidates" / CANDIDATE
    if candidate.exists():
        raise ValueError("cycle10 candidate already attempted")
    candidate.mkdir(parents=True)
    write_json(candidate / "state.json", {"status": "started", "candidate_id": CANDIDATE})
    cycle7 = Path(registered["cycle7_path"])
    matrix, labels, weights = expanded_train(cycle7, output)
    model = build_model("heads_85_xgb")
    model.fit(matrix, labels, sample_weight=weights)
    del matrix, labels, weights
    gc.collect()
    controls = {kind: _control(model, cycle7, kind) for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)}
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(),
        nominal["scores"].tolist(),
        nominal["groups"].tolist(),
        max_fpr=0.005,
        min_precision=0.50,
    )
    evaluation = {name: _evaluate(choice, value) for name, value in controls.items()}
    eligible = evaluation["nominal"]["all_groups_passed"] and all(
        evaluation[name]["all_groups_passed"] for name in REQUIRED_STRESS
    )
    joblib.dump(model, candidate / "pipeline.joblib")
    np.savez_compressed(
        candidate / "validation-controls.npz",
        **{f"{kind}_{field}": values for kind, control in controls.items() for field, values in control.items()},
    )
    manifest = {
        "candidate_id": CANDIDATE,
        "family": "xgb",
        "construction": "public_confirmation_heads",
        "paired_cycle8_baseline": "heads_85_xgb",
        "paired_cycle8_manifest_sha256": frozen["paired_cycle8_manifest_sha256"],
        "parameters": frozen["model_parameters"],
        "feature_names": registered["feature_names"],
        "selected_indices": frozen["selected_indices"],
        "training_worlds": frozen["training_worlds"],
        "augmented_train_rows": 1139970,
        "old_train_dataset_event_instances": 107994,
        "new_train_dataset_event_instances": 120000,
        "total_dataset_event_instances": 227994,
        "per_dataset_event_total_weight": 1.0,
        "outer_fit_attempts": 1,
        "inner_classifier_fits": 2,
        "protocol_sha256": frozen["protocol_sha256"],
        "source_sha256": frozen["source_sha256"],
        "worlds_index_sha256": frozen["worlds_index_sha256"],
        "identity_audit_sha256": frozen["identity_audit_sha256"],
        "fit_runner_sha256": frozen["fit_runner_sha256"],
        "pipeline_sha256": digest(candidate / "pipeline.joblib"),
        "controls_sha256": digest(candidate / "validation-controls.npz"),
        "selection": choice,
        "evaluation": evaluation,
        "globally_eligible": eligible,
        "versions": frozen["versions"],
    }
    write_json(candidate / "manifest.json", manifest)
    del model, controls
    gc.collect()
    reload = verify_candidate(candidate, digest(candidate / "manifest.json"))
    write_json(candidate / "reload.json", reload)
    write_json(candidate / "state.json", {"status": "complete", "candidate_id": CANDIDATE})
    return {
        "candidate_id": CANDIDATE,
        "globally_eligible": eligible,
        "nominal_min_recall": choice["min_recall"],
        "manifest_sha256": digest(candidate / "manifest.json"),
    }


def verify_candidate(candidate, manifest_sha):
    candidate = Path(candidate).resolve()
    if digest(candidate / "manifest.json") != manifest_sha:
        raise ValueError("cycle10 candidate manifest changed")
    output = candidate.parents[1]
    registered, frozen = verify_fit_freeze(output)
    saved = read_json(candidate / "manifest.json")
    if (
        saved["candidate_id"] != CANDIDATE
        or saved["paired_cycle8_manifest_sha256"] != frozen["paired_cycle8_manifest_sha256"]
        or saved["parameters"] != frozen["model_parameters"]
        or saved["feature_names"] != registered["feature_names"]
        or saved["selected_indices"] != list(range(85))
        or saved["training_worlds"] != list(TRAINING_WORLDS)
        or saved["augmented_train_rows"] != 1139970
        or saved["identity_audit_sha256"] != frozen["identity_audit_sha256"]
        or saved["worlds_index_sha256"] != frozen["worlds_index_sha256"]
        or saved["protocol_sha256"] != frozen["protocol_sha256"]
        or saved["source_sha256"] != frozen["source_sha256"]
        or saved["fit_runner_sha256"] != digest(Path(__file__))
        or saved["pipeline_sha256"] != digest(candidate / "pipeline.joblib")
        or saved["controls_sha256"] != digest(candidate / "validation-controls.npz")
    ):
        raise ValueError("cycle10 saved candidate provenance changed")
    model = joblib.load(candidate / "pipeline.joblib")
    actual_params = model.base_estimator.get_params() if isinstance(model, ConfirmationHeadsClassifier) else {}
    expected_params = XGBClassifier(**frozen["model_parameters"], missing=np.nan).get_params()
    if (
        not isinstance(model, ConfirmationHeadsClassifier)
        or not isinstance(model.base_estimator, XGBClassifier)
        or model.n_features_in_ != 85
        or not hasattr(model, "verified_head_")
        or not hasattr(model, "other_head_")
        or not np.isnan(actual_params.get("missing", None))
        or {key: value for key, value in actual_params.items() if key != "missing"}
        != {key: value for key, value in expected_params.items() if key != "missing"}
    ):
        raise ValueError("cycle10 reloaded public heads or base recipe changed")
    parity = {}
    cycle7 = Path(registered["cycle7_path"])
    with np.load(candidate / "validation-controls.npz", allow_pickle=False) as controls:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            root = cycle7 / "worlds" / kind
            part = "stress" if kind == "single_use_recipients" else "validation"
            values = _part(root, read_json(root / "datasets.json"), part)
            actual = np.asarray(model.predict_proba(values[0])[:, 1], dtype=np.float64)
            if (
                not np.array_equal(controls[f"{kind}_scores"], actual)
                or not np.array_equal(controls[f"{kind}_labels"], values[1])
                or not np.array_equal(controls[f"{kind}_truth"], values[2])
                or not np.array_equal(controls[f"{kind}_groups"], values[3])
                or not np.array_equal(controls[f"{kind}_event_ids"], values[4])
                or not np.array_equal(controls[f"{kind}_case_ids"], values[5])
            ):
                raise ValueError(f"cycle10 {kind} reload score or control parity failed")
            parity[kind] = {"rows": len(actual), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def select_candidate(output):
    output = Path(output).resolve()
    if (output / "selection.json").exists():
        raise ValueError("cycle10 selection already frozen")
    registered, frozen = verify_fit_freeze(output)
    candidate = output / "candidates" / CANDIDATE
    if read_json(candidate / "state.json") != {"status": "complete", "candidate_id": CANDIDATE}:
        raise ValueError("cycle10 candidate incomplete")
    if read_json(candidate / "reload.json")["verified"] is not True:
        raise ValueError("cycle10 model reload not verified")
    manifest = read_json(candidate / "manifest.json")
    resource = read_json(output / "resources-fit.json")
    if resource["stage"] != "fit" or resource["status"] not in ("succeeded", "incomplete"):
        raise ValueError("cycle10 fit resource report missing")
    selected = CANDIDATE if manifest["globally_eligible"] and resource["status"] == "succeeded" else None
    baseline_path = Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
    result = {
        "selected": selected,
        "threshold": manifest["selection"]["threshold"] if selected else None,
        "status": "development_gates_passed_final_still_closed"
        if selected
        else "no_development_quality_and_operational_candidate_final_closed",
        "scientifically_eligible": manifest["globally_eligible"],
        "operationally_eligible": resource["status"] == "succeeded",
        "candidate_manifest_sha256": digest(candidate / "manifest.json"),
        "candidate_reload_sha256": digest(candidate / "reload.json"),
        "resource_report_sha256": digest(output / "resources-fit.json"),
        "paired_cycle8_manifest_sha256": digest(baseline_path),
        "paired_cycle8_nominal_min_recall": read_json(baseline_path)["selection"]["min_recall"],
        "identity_audit_sha256": frozen["identity_audit_sha256"],
        "protocol_sha256": frozen["protocol_sha256"],
    }
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--verify-freeze", type=Path)
    parser.add_argument("--fit", type=Path)
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze_fit(args.freeze)
    elif args.verify_freeze:
        verify_fit_freeze(args.verify_freeze)
        result = {"verified": True}
    elif args.fit:
        result = fit_one(args.fit)
    elif args.verify:
        result = verify_candidate(Path(args.verify[0]), args.verify[1])
    elif args.select:
        result = select_candidate(args.select)
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
