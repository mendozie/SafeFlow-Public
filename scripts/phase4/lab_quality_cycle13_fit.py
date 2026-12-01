"""One fixed instruction-observation confirmation-head fit on frozen development worlds."""

import argparse
import gc
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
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
from scripts.phase4.lab_quality_cycle7_fit import augmented_train
from scripts.phase4.lab_quality_cycle8_fit import candidate_parameters
from scripts.phase4.lab_quality_cycle11_heads import GlobalContextHeadsClassifier
from scripts.phase4.lab_quality_cycle13 import (
    FEATURE_WIDTH,
    PROTOCOL,
    SOURCE_FILES,
    TRAINING_WORLDS,
    candidate_plan,
    source_hashes,
    verify_preparation,
)


def plans():
    return candidate_plan(read_json(PROTOCOL))


def freeze_fit(output):
    output = Path(output).resolve()
    registered, index = verify_preparation(output)
    target = output / "fit-preregistration.json"
    if target.exists() or (output / "candidates").exists():
        raise ValueError("cycle13 fit already registered or attempted")
    params = candidate_parameters("heads_85_xgb")
    baseline = Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
    if (
        params != read_json(CYCLE5_PROTOCOL)["model_comparison"]["xgb_parameters"]
        or digest(baseline) != read_json(PROTOCOL)["source"]["paired_cycle8_heads_xgb_manifest_sha256"]
        or set(index) != set(read_json(PROTOCOL)["worlds"])
    ):
        raise ValueError("cycle13 baseline recipe or public worlds changed")
    record = {
        "status": "registered_before_cycle13_fixed_outer_fits",
        "registration_sha256": digest(output / "registration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "worlds_index_sha256": digest(output / "worlds-index.json"),
        "cycle7_worlds_index_sha256": digest(Path(registered["cycle7_path"]) / "worlds-index.json"),
        "paired_cycle8_manifest_sha256": digest(baseline),
        "model_parameters": params,
        "feature_names": registered["feature_names"],
        "candidates": plans(),
        "primary_candidate": read_json(PROTOCOL)["primary_candidate"],
        "versions": _versions(),
        "fit_runner_sha256": digest(Path(__file__)),
        "training_worlds": list(TRAINING_WORLDS),
        "outer_fit_attempts": len(plans()),
        "inner_classifier_fits": 2 * len(plans()),
    }
    write_json(target, record)
    return record


def verify_fit_freeze(output):
    output = Path(output).resolve()
    registered, index = verify_preparation(output)
    frozen = read_json(output / "fit-preregistration.json")
    expected = {
        "registration_sha256": digest(output / "registration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "worlds_index_sha256": digest(output / "worlds-index.json"),
        "cycle7_worlds_index_sha256": digest(Path(registered["cycle7_path"]) / "worlds-index.json"),
        "paired_cycle8_manifest_sha256": digest(
            Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
        ),
        "model_parameters": candidate_parameters("heads_85_xgb"),
        "feature_names": registered["feature_names"],
        "candidates": plans(),
        "primary_candidate": read_json(PROTOCOL)["primary_candidate"],
        "versions": _versions(),
        "fit_runner_sha256": digest(Path(__file__)),
        "training_worlds": list(TRAINING_WORLDS),
        "outer_fit_attempts": len(plans()),
        "inner_classifier_fits": 2 * len(plans()),
    }
    if frozen != {"status": "registered_before_cycle13_fixed_outer_fits", **expected}:
        raise ValueError("cycle13 fit registration, recipe, data or runtime changed")
    if set(index) != set(read_json(PROTOCOL)["worlds"]):
        raise ValueError("cycle13 world index changed")
    for name in SOURCE_FILES:
        if digest(ROOT / name) != frozen["source_sha256"][name]:
            raise ValueError(f"cycle13 training source changed: {name}")
    return registered, frozen


def _control(model, output, kind):
    root = output / "worlds" / kind
    records = read_json(root / "datasets.json")
    part = "stress" if kind == "single_use_recipients" else "validation"
    return _scored(model, _part(root, records, part))


def fit_one(output, candidate):
    output = Path(output).resolve()
    registered, frozen = verify_fit_freeze(output)
    if candidate not in frozen["candidates"]:
        raise ValueError("cycle13 unregistered candidate")
    indices = frozen["candidates"][candidate]["selected_indices"]
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("cycle13 candidate already attempted")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    matrix, labels, weights = augmented_train(output)
    if (
        matrix.shape != (539970, FEATURE_WIDTH)
        or set(labels.tolist()) != {0, 1}
        or not np.allclose(weights, 0.2)
        or not np.isclose(weights.sum(), 107994)
    ):
        raise ValueError("cycle13 weighted five-world train stack changed")
    model = Pipeline(
        [
            ("columns", ColumnTransformer([("selected", "passthrough", indices)], remainder="drop")),
            (
                "heads",
                GlobalContextHeadsClassifier(
                    XGBClassifier(**frozen["model_parameters"], missing=np.nan), feature_count=len(indices)
                ),
            ),
        ]
    )
    model.fit(matrix, labels, heads__sample_weight=weights)
    del matrix, labels, weights
    gc.collect()
    controls = {kind: _control(model, output, kind) for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)}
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
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(
        directory / "validation-controls.npz",
        **{f"{kind}_{field}": values for kind, control in controls.items() for field, values in control.items()},
    )
    manifest = {
        "candidate_id": candidate,
        "family": "xgb",
        "construction": "public_confirmation_heads_plus_instruction_verification",
        "paired_cycle8_baseline": "heads_85_xgb",
        "paired_cycle8_manifest_sha256": frozen["paired_cycle8_manifest_sha256"],
        "parameters": frozen["model_parameters"],
        "feature_names": registered["feature_names"],
        "selected_indices": indices,
        "training_worlds": frozen["training_worlds"],
        "augmented_train_rows": 539970,
        "original_train_dataset_event_instances": 107994,
        "per_dataset_event_total_weight": 1.0,
        "outer_fit_attempts": 1,
        "inner_classifier_fits": 2,
        "protocol_sha256": frozen["protocol_sha256"],
        "source_sha256": frozen["source_sha256"],
        "worlds_index_sha256": frozen["worlds_index_sha256"],
        "fit_runner_sha256": frozen["fit_runner_sha256"],
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice,
        "evaluation": evaluation,
        "globally_eligible": eligible,
        "versions": frozen["versions"],
    }
    write_json(directory / "manifest.json", manifest)
    del model, controls
    gc.collect()
    reload = verify_candidate(directory, digest(directory / "manifest.json"))
    write_json(directory / "reload.json", reload)
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {
        "candidate_id": candidate,
        "globally_eligible": eligible,
        "nominal_min_recall": choice["min_recall"],
        "manifest_sha256": digest(directory / "manifest.json"),
    }


def verify_candidate(directory, manifest_sha):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != manifest_sha:
        raise ValueError("cycle13 candidate manifest changed")
    output = directory.parents[1]
    registered, frozen = verify_fit_freeze(output)
    saved = read_json(directory / "manifest.json")
    candidate = directory.name
    if candidate not in frozen["candidates"]:
        raise ValueError("cycle13 unregistered saved candidate")
    indices = frozen["candidates"][candidate]["selected_indices"]
    if (
        saved["candidate_id"] != candidate
        or saved["paired_cycle8_manifest_sha256"] != frozen["paired_cycle8_manifest_sha256"]
        or saved["parameters"] != frozen["model_parameters"]
        or saved["feature_names"] != registered["feature_names"]
        or saved["selected_indices"] != indices
        or saved["training_worlds"] != list(TRAINING_WORLDS)
        or saved["augmented_train_rows"] != 539970
        or saved["protocol_sha256"] != frozen["protocol_sha256"]
        or saved["source_sha256"] != frozen["source_sha256"]
        or saved["worlds_index_sha256"] != frozen["worlds_index_sha256"]
        or saved["fit_runner_sha256"] != digest(Path(__file__))
        or saved["pipeline_sha256"] != digest(directory / "pipeline.joblib")
        or saved["controls_sha256"] != digest(directory / "validation-controls.npz")
    ):
        raise ValueError("cycle13 saved candidate provenance changed")
    model = joblib.load(directory / "pipeline.joblib")
    if not isinstance(model, Pipeline) or list(model.named_steps) != ["columns", "heads"]:
        raise ValueError("cycle13 saved candidate pipeline changed")
    columns, heads = model.named_steps["columns"], model.named_steps["heads"]
    if (
        not isinstance(columns, ColumnTransformer)
        or columns.transformers != [("selected", "passthrough", indices)]
        or columns.remainder != "drop"
        or columns.transformers_[0][2] != indices
    ):
        raise ValueError("cycle13 saved column selection changed")
    actual_params = heads.base_estimator.get_params() if isinstance(heads, GlobalContextHeadsClassifier) else {}
    expected_params = XGBClassifier(**frozen["model_parameters"], missing=np.nan).get_params()
    if (
        not isinstance(heads, GlobalContextHeadsClassifier)
        or not isinstance(heads.base_estimator, XGBClassifier)
        or heads.n_features_in_ != len(indices)
        or heads.feature_count != len(indices)
        or model.n_features_in_ != FEATURE_WIDTH
        or not hasattr(heads, "verified_head_")
        or not hasattr(heads, "other_head_")
        or not np.isnan(actual_params.get("missing", None))
        or {key: value for key, value in actual_params.items() if key != "missing"}
        != {key: value for key, value in expected_params.items() if key != "missing"}
    ):
        raise ValueError("cycle13 reloaded public heads or base recipe changed")
    parity = {}
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as controls:
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            root = output / "worlds" / kind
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
                raise ValueError(f"cycle13 {kind} reload score or control parity failed")
            parity[kind] = {"rows": len(actual), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def primary_selection(candidates, primary):
    """Diagnostic successes cannot replace a failed predeclared primary."""
    result = candidates[primary]
    if not result["globally_eligible"]:
        return None, None
    threshold = result["threshold"]
    if type(threshold) not in (int, float) or not np.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("cycle13 eligible primary requires a finite threshold")
    return primary, threshold


def select_candidate(output):
    """Read back every fixed arm; never switch primary based on observed quality."""
    output = Path(output).resolve()
    if (output / "selection.json").exists():
        raise ValueError("cycle13 selection already frozen")
    registered, frozen = verify_fit_freeze(output)
    candidates = {}
    for candidate in frozen["candidates"]:
        directory = output / "candidates" / candidate
        if read_json(directory / "state.json") != {"status": "complete", "candidate_id": candidate}:
            raise ValueError("cycle13 candidate incomplete")
        if read_json(directory / "reload.json")["verified"] is not True:
            raise ValueError("cycle13 model reload not verified")
        # The supervisor launches selection in a separate process from every fit.
        fresh_reload = verify_candidate(directory, digest(directory / "manifest.json"))
        write_json(directory / "fresh-reload.json", fresh_reload)
        resource_path = output / f"resources-fit-{candidate}.json"
        resource = read_json(resource_path)
        if resource["stage"] != f"fit-{candidate}" or resource["status"] != "succeeded":
            raise ValueError("cycle13 fit resource report not successful")
        manifest = read_json(directory / "manifest.json")
        candidates[candidate] = {
            "globally_eligible": manifest["globally_eligible"],
            "threshold": manifest["selection"]["threshold"],
            "manifest_sha256": digest(directory / "manifest.json"),
            "fresh_reload_sha256": digest(directory / "fresh-reload.json"),
            "resource_report_sha256": digest(resource_path),
        }
    primary = frozen["primary_candidate"]
    selected, threshold = primary_selection(candidates, primary)
    eligible = selected is not None
    baseline = Path(registered["cycle8_path"]) / "candidates/heads_85_xgb/manifest.json"
    result = {
        "selected": selected,
        "threshold": threshold,
        "status": "development_gates_passed_sensitivity_and_final_still_closed"
        if eligible
        else "no_development_quality_candidate_final_closed",
        "scientifically_eligible": eligible,
        "operationally_eligible": True,
        "primary_candidate": primary,
        "candidates": candidates,
        "sensitivity_status": "required_not_evaluated",
        "final_generation_authorized": False,
        "paired_cycle8_manifest_sha256": digest(baseline),
        "paired_cycle8_nominal_min_recall": read_json(baseline)["selection"]["min_recall"],
        "worlds_index_sha256": frozen["worlds_index_sha256"],
        "protocol_sha256": frozen["protocol_sha256"],
    }
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--verify-freeze", type=Path)
    parser.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze_fit(args.freeze)
    elif args.verify_freeze:
        verify_fit_freeze(args.verify_freeze)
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
