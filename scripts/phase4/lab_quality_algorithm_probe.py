"""Bounded algorithm-only probe on frozen cycle-4 development matrices."""

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import catboost
import joblib
import numpy as np
import sklearn
import xgboost
from catboost import CatBoostClassifier
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, write_json
from safeflow.research_selection import (
    apply_operating_point,
    choose_grouped_operating_point,
    evaluate_acceptance,
)
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.issue9_supervisor import ResourceLimits, check_preflight, supervise_stage
from scripts.phase4.lab_quality_cycle4_fit import _slice_metrics, part, stress_part

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/phase4/lab-quality-algorithm-probe.json"
CONFIG_SHA256 = "c63ec67a791c28d07e55dc8c854f4d15be9427b4788de33a1cb41f774aa8c31a"
CONDITIONS = ("new_nominal", "new_lawful_rapid_attacker_slow", "new_matched_policy", "single_use")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def normalized_import_ast(path):
    """Represent adjacent imports from one module as one statement."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    body = []
    for node in tree.body:
        if (
            body
            and isinstance(body[-1], ast.ImportFrom)
            and isinstance(node, ast.ImportFrom)
            and body[-1].module == node.module
            and body[-1].level == node.level
        ):
            body[-1].names.extend(node.names)
        else:
            body.append(node)
    tree.body = body
    return ast.dump(tree)


def assess_frozen_scores(nominal, controls):
    """Select on nominal validation and evaluate the frozen decision elsewhere."""
    if not nominal:
        raise ValueError("nominal groups required")
    labels = []
    scores = []
    groups = []
    for group, rows in nominal.items():
        labels.extend(rows["labels"])
        scores.extend(rows["scores"])
        groups.extend([group] * len(rows["labels"]))
    choice = choose_grouped_operating_point(labels, scores, groups, max_fpr=0.005, min_precision=0.50)
    conditions = {"nominal": nominal, **controls}
    result = {}
    for name, grouped in conditions.items():
        by_group = {}
        for group, rows in grouped.items():
            by_group[group] = evaluate_acceptance(
                rows["truth"],
                apply_operating_point(choice, rows["scores"]),
                min_recall=0.60,
                max_fpr=0.005,
                min_precision=0.50,
            )
        result[name] = {
            "groups": by_group,
            "all_groups_passed": all(row["passed"] for row in by_group.values()),
        }
    return {"selection": choice, "conditions": result}


def _archive(config):
    archive = (ROOT / config["archive_root"]).resolve()
    _require(archive.is_relative_to(ROOT / ".local/phase4/lab-quality"), "archive outside task data")
    return archive


def verify_archive(config):
    """Verify exact archived inputs and the narrowly documented import drift."""
    _require(digest(CONFIG) == CONFIG_SHA256, "algorithm protocol changed")
    archive = _archive(config)
    lineage = config["archive_lineage"]
    parent = read_json(archive / "preregistration.json")
    fit_registration = read_json(archive / "fit-preregistration.json")
    stress_root = archive / "development-generated-stress"
    stress_registration = read_json(stress_root / "preregistration.json")
    _require(parent["protocol_sha256"] == lineage["cycle4_protocol_sha256"], "cycle4 protocol lineage changed")
    _require(parent["source_sha256"] == lineage["cycle4_source_sha256"], "cycle4 source lineage changed")
    _require(
        fit_registration["addendum_sha256"] == lineage["cycle4_fit_addendum_sha256"], "fit addendum lineage changed"
    )
    _require(
        fit_registration["fit_runner_snapshot_sha256"] == lineage["cycle4_fit_runner_snapshot_sha256"],
        "fit runner lineage changed",
    )
    _require(
        digest(stress_root / "preregistration.json") == lineage["cycle4_stress_preregistration_sha256"],
        "stress registration changed",
    )
    _require(
        stress_registration["source_sha256"] == lineage["cycle4_stress_source_sha256"], "stress source lineage changed"
    )
    _require(parent["h3_datasets_sha256"] == lineage["h3_datasets_sha256"], "H3 lineage changed")
    _require(
        parent["cycle3_paired_index_sha256"] == lineage["cycle3_paired_index_sha256"], "cycle3 paired lineage changed"
    )
    _require(
        parent["cycle3_preregistration_sha256"] == lineage["cycle3_preregistration_sha256"],
        "cycle3 registration lineage changed",
    )
    _require(digest(Path(parent["h3_source"]) / "datasets.json") == parent["h3_datasets_sha256"], "H3 index changed")
    _require(
        digest(Path(parent["cycle3_source"]) / "paired-datasets.json") == parent["cycle3_paired_index_sha256"],
        "cycle3 paired index changed",
    )
    _require(
        digest(Path(parent["cycle3_source"]) / "preregistration.json") == parent["cycle3_preregistration_sha256"],
        "cycle3 registration changed",
    )
    _require(
        digest(ROOT / "configs/phase4/lab-quality-cycle4.json") == parent["protocol_sha256"], "cycle4 protocol changed"
    )
    _require(
        digest(ROOT / "configs/phase4/lab-quality-cycle4-fit-addendum.json") == fit_registration["addendum_sha256"],
        "cycle4 addendum changed",
    )
    _require(digest(archive / "paired-datasets.json") == lineage["paired_index_sha256"], "paired index changed")
    _require(digest(stress_root / "stress-datasets.json") == lineage["stress_index_sha256"], "stress index changed")
    for name, sha in parent["source_sha256"].items():
        _require(digest(archive / "source-snapshot" / name) == sha, f"cycle4 frozen source changed: {name}")
        _require(digest(ROOT / name) == sha, f"cycle4 runtime source changed: {name}")
    for name, sha in stress_registration["source_sha256"].items():
        _require(digest(stress_root / "source-snapshot" / name) == sha, f"stress frozen source changed: {name}")
    drift = config["historical_import_format_exception"]
    exceptions = (
        ("cycle4_fit", archive / "source-snapshot/scripts/phase4/lab_quality_cycle4_fit.py"),
        ("cycle4_stress", stress_root / "source-snapshot/scripts/phase4/lab_quality_cycle4_stress.py"),
    )
    for name, frozen in exceptions:
        current = ROOT / f"scripts/phase4/lab_quality_{name}.py"
        _require(digest(current) == drift[f"{name}_current_sha256"], f"{name} runtime byte drift")
        _require(digest(frozen) == drift[f"{name}_frozen_sha256"], f"{name} frozen byte drift")
        _require(
            normalized_import_ast(current) == normalized_import_ast(frozen), f"{name} differs beyond adjacent imports"
        )
    records = read_json(archive / "paired-datasets.json")
    stress = read_json(stress_root / "stress-datasets.json")
    _require(len(records) == 6 and len(stress) == 2, "wrong development group count")
    _require(
        [r["dataset_id"] for r in records] == config["data_contract"]["train_group_ids"], "train group identity changed"
    )
    for row in records:
        declared = lineage["matrices"][row["dataset_id"]]
        _require(
            row["matrix"] == declared["matrix"] and row["matrix_sha256"] == declared["sha256"], "matrix index changed"
        )
        _require(digest(archive / row["matrix"]) == declared["sha256"], f"matrix bytes changed: {row['dataset_id']}")
    for row in stress:
        declared = lineage["stress_matrices"][row["name"]]
        _require(
            row["stress_matrix"] == declared["matrix"] and row["stress_matrix_sha256"] == declared["sha256"],
            "stress index changed",
        )
        _require(
            digest(stress_root / row["stress_matrix"]) == declared["sha256"],
            f"stress matrix bytes changed: {row['name']}",
        )
    _require(len(parent["feature_names"]) == 79, "public feature schema changed")
    baseline_dir = archive / "candidates/new_79"
    baseline = config["baseline"]
    _require(digest(baseline_dir / "manifest.json") == baseline["manifest_sha256"], "baseline manifest changed")
    _require(digest(baseline_dir / "pipeline.joblib") == baseline["pipeline_sha256"], "baseline pipeline changed")
    _require(
        digest(baseline_dir / "validation-controls.npz") == baseline["controls_sha256"], "baseline controls changed"
    )
    manifest = read_json(baseline_dir / "manifest.json")
    _require(manifest["source_sha256"] == parent["source_sha256"], "baseline source lineage changed")
    _require(manifest["selection"]["threshold"] == baseline["frozen_threshold"], "baseline threshold changed")
    _require(
        manifest["input_sha256"] == {r["dataset_id"]: r["matrix_sha256"] for r in records}, "baseline matrices differ"
    )
    _require(
        manifest["stress_input_sha256"] == {r["name"]: r["stress_matrix_sha256"] for r in stress},
        "baseline stress differs",
    )
    return archive, parent, records, stress, manifest


def verify_runtime(config):
    actual = {
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "xgboost": xgboost.__version__,
        "catboost": catboost.__version__,
        "scikit-learn": sklearn.__version__,
        "numpy": np.__version__,
    }
    _require(actual == config["versions"], f"runtime versions changed: {actual}")
    return actual


def _values(archive, records, stress, condition, split="validation"):
    if condition == "single_use":
        return stress_part(archive, stress)
    world, variant = condition.split("_", 1)
    return part(archive, records, world, variant, split)


def baseline_parity(config, archive, records, stress):
    """Reload the trusted baseline and reproduce saved scores on exact arrays."""
    baseline_dir = archive / "candidates/new_79"
    model = joblib.load(baseline_dir / "pipeline.joblib")
    _require(isinstance(model, Pipeline), "baseline is not a Pipeline")
    _require(
        list(model.named_steps) == ["public_columns", "observed_columns", "classifier"], "baseline pipeline changed"
    )
    _require(
        model.named_steps["public_columns"].transformers_[0][2] == list(range(79)), "baseline feature selector changed"
    )
    result = {}
    with np.load(baseline_dir / "validation-controls.npz", allow_pickle=False) as saved:
        for condition in config["baseline"]["score_conditions"]:
            x, labels, truth, groups, event_ids, case_ids = _values(archive, records, stress, condition)
            scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
            for field, actual in (
                ("scores", scores),
                ("labels", labels),
                ("truth", truth),
                ("groups", np.asarray(groups)),
                ("event_ids", np.asarray(event_ids)),
                ("case_ids", np.asarray(case_ids)),
            ):
                _require(
                    np.array_equal(actual, saved[f"{condition}_{field}"]), f"baseline {condition} {field} parity failed"
                )
            result[condition] = {"rows": len(scores), "max_abs_score_error": 0.0}
    return result


def _candidate(config, candidate_id):
    candidates = {row["id"]: row for row in config["candidate_schedule"]}
    _require(len(candidates) == 4 and candidate_id in candidates, "candidate not preregistered")
    return candidates[candidate_id]


def prepare(output):
    """Freeze a new output and verify the archived baseline before any fit."""
    output = Path(output).resolve()
    config = read_json(CONFIG)
    _require(output.is_relative_to(ROOT / ".local/phase4/lab-quality"), "output outside task data")
    _require(not output.exists(), "algorithm probe output already exists")
    _require(
        len(config["candidate_schedule"]) == config["resources"]["maximum_new_fit_attempts"] == 4,
        "fit schedule/attempt limit changed",
    )
    _require(config["resources"]["technical_retry_attempts"] == 0, "technical retries must be separately declared")
    versions = verify_runtime(config)
    archive, parent, records, stress, baseline = verify_archive(config)
    limits = ResourceLimits.from_protocol(config["resources"])
    check_preflight(output, limits)
    parity = baseline_parity(config, archive, records, stress)
    x, labels, _, groups, _, _ = _values(archive, records, stress, "new_nominal", "train")
    positive = int(np.sum(labels == 1))
    negative = int(np.sum(labels == 0))
    _require(x.shape == (positive + negative, 79), "train feature matrix changed")
    _require(
        positive == config["data_contract"]["train_pos"] and negative == config["data_contract"]["train_neg"],
        "observed train label counts changed",
    )
    _require(sorted(set(groups)) == sorted(config["data_contract"]["validation_group_ids"]), "train groups changed")
    output.mkdir(parents=True)
    snapshot = output / "source-snapshot"
    snapshot.mkdir()
    snapshots = {
        "configs/phase4/lab-quality-algorithm-probe.json": CONFIG,
        "scripts/phase4/lab_quality_algorithm_probe.py": Path(__file__),
        "scripts/phase2/access_development.py": ROOT / "scripts/phase2/access_development.py",
        "safeflow/research_selection.py": ROOT / "safeflow/research_selection.py",
        "scripts/phase4/lab_quality_cycle4_fit.py": ROOT / "scripts/phase4/lab_quality_cycle4_fit.py",
        "scripts/phase4/lab_quality_cycle4_stress.py": ROOT / "scripts/phase4/lab_quality_cycle4_stress.py",
    }
    source_hashes = {}
    for name, source in snapshots.items():
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        source_hashes[name] = digest(target)
        _require(source_hashes[name] == digest(source), f"snapshot copy changed: {name}")
    audit = {
        "status": "prefit_passed",
        "archive_root": str(archive),
        "archive_protocol_sha256": parent["protocol_sha256"],
        "baseline_manifest_sha256": config["baseline"]["manifest_sha256"],
        "baseline_same_array_parity": parity,
        "train_rows": len(labels),
        "train_observed_positive": positive,
        "train_observed_negative": negative,
        "train_group_ids": sorted(set(groups)),
        "source_exception": {
            "current_and_frozen_byte_hashes": config["historical_import_format_exception"],
            "normalized_import_ast_equal": True,
            "historical_verifier_called": False,
        },
        "versions": versions,
        "fresh_final_generated": False,
    }
    write_json(output / "prefit-audit.json", audit)
    registration = {
        "status": "registered_before_any_algorithm_probe_fit",
        "protocol_sha256": digest(CONFIG),
        "runner_sha256": digest(Path(__file__)),
        "source_snapshot_sha256": source_hashes,
        "prefit_audit_sha256": digest(output / "prefit-audit.json"),
        "archive_parent_preregistration_sha256": digest(archive / "preregistration.json"),
        "archive_baseline_manifest_sha256": config["baseline"]["manifest_sha256"],
        "candidate_schedule": [row["id"] for row in config["candidate_schedule"]],
        "maximum_new_fit_attempts": config["resources"]["maximum_new_fit_attempts"],
        "fresh_final_gate_open": False,
        "bank_activation_allowed": False,
    }
    write_json(output / "preregistration.json", registration)
    return {
        "output": str(output),
        "preregistration_sha256": digest(output / "preregistration.json"),
        "prefit_audit_sha256": digest(output / "prefit-audit.json"),
        "baseline_parity": parity,
    }


def registered(output):
    output = Path(output).resolve()
    config = read_json(CONFIG)
    registration = read_json(output / "preregistration.json")
    _require(
        registration["protocol_sha256"] == digest(CONFIG) == CONFIG_SHA256, "probe protocol changed after registration"
    )
    _require(registration["runner_sha256"] == digest(Path(__file__)), "probe runner changed after registration")
    for name, sha in registration["source_snapshot_sha256"].items():
        _require(
            digest(output / "source-snapshot" / name) == sha == digest(ROOT / name), f"probe source changed: {name}"
        )
    _require(registration["prefit_audit_sha256"] == digest(output / "prefit-audit.json"), "prefit audit changed")
    verify_runtime(config)
    archive, parent, records, stress, baseline = verify_archive(config)
    _require(
        registration["archive_parent_preregistration_sha256"] == digest(archive / "preregistration.json"),
        "archive registration changed",
    )
    return config, registration, archive, parent, records, stress, baseline


def build_pipeline(candidate):
    classifier = (
        XGBClassifier(**candidate["parameters"], missing=np.nan)
        if candidate["algorithm"] == "XGBClassifier"
        else CatBoostClassifier(**candidate["parameters"])
    )
    return Pipeline(
        [
            ("public_columns", ColumnTransformer([("selected", "passthrough", list(range(79)))], remainder="drop")),
            ("observed_columns", ObservedTrainingColumns()),
            ("classifier", classifier),
        ]
    )


def scored(model, values):
    x, labels, truth, groups, event_ids, case_ids = values
    scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
    _require(
        len(scores) == len(labels) and np.isfinite(scores).all() and np.all((0 <= scores) & (scores <= 1)),
        "invalid candidate scores",
    )
    return {
        "X": x,
        "labels": labels,
        "truth": truth,
        "scores": scores,
        "groups": np.asarray(groups),
        "event_ids": np.asarray(event_ids),
        "case_ids": np.asarray(case_ids),
    }


def grouped(control):
    result = {}
    for name in sorted(set(control["groups"].tolist())):
        mask = control["groups"] == name
        result[name] = {
            "labels": control["labels"][mask].tolist(),
            "truth": control["truth"][mask].tolist(),
            "scores": control["scores"][mask].tolist(),
        }
    return result


def fit_one(output, candidate_id):
    """One preregistered fit; caller must run this under the Windows supervisor."""
    _require(os.environ.get("SAFEFLOW_ALGORITHM_PROBE_SUPERVISED") == "1", "fit requires supervised worker")
    output = Path(output).resolve()
    config, registration, archive, parent, records, stress, _ = registered(output)
    candidate = _candidate(config, candidate_id)
    directory = output / "candidates" / candidate_id
    _require(not directory.exists(), "candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(
        directory / "state.json",
        {"status": "started", "candidate_id": candidate_id, "protocol_sha256": registration["protocol_sha256"]},
    )
    x, labels, _, _, _, _ = _values(archive, records, stress, "new_nominal", "train")
    _require(
        x.shape[1] == 79
        and int((labels == 1).sum()) == config["data_contract"]["train_pos"]
        and int((labels == 0).sum()) == config["data_contract"]["train_neg"],
        "train data changed",
    )
    model = build_pipeline(candidate)
    model.fit(x, labels)
    controls = {name: scored(model, _values(archive, records, stress, name)) for name in CONDITIONS}
    evaluated = assess_frozen_scores(
        grouped(controls["new_nominal"]),
        {name: grouped(controls[name]) for name in CONDITIONS if name != "new_nominal"},
    )
    slices = {name: _slice_metrics(evaluated["selection"], control) for name, control in controls.items()}
    joblib.dump(model, directory / "pipeline.joblib")
    packed = {}
    for name, control in controls.items():
        for field in ("scores", "labels", "truth", "groups", "event_ids", "case_ids"):
            packed[f"{name}_{field}"] = control[field]
    np.savez_compressed(directory / "controls.npz", **packed)
    classifier = model.named_steps["classifier"]
    effective = (
        json.loads(classifier.get_booster().save_config())
        if candidate["algorithm"] == "XGBClassifier"
        else classifier.get_all_params()
    )
    manifest = {
        "candidate_id": candidate_id,
        "algorithm": candidate["algorithm"],
        "requested_parameters": candidate["parameters"],
        "effective_parameters": effective,
        "selected_public_columns": list(range(79)),
        "retained_train_columns": model.named_steps["observed_columns"].retained_indices_,
        "protocol_sha256": registration["protocol_sha256"],
        "runner_sha256": registration["runner_sha256"],
        "archive_parent_preregistration_sha256": registration["archive_parent_preregistration_sha256"],
        "baseline_manifest_sha256": registration["archive_baseline_manifest_sha256"],
        "matrix_sha256": {r["dataset_id"]: r["matrix_sha256"] for r in records},
        "stress_matrix_sha256": {r["name"]: r["stress_matrix_sha256"] for r in stress},
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "controls.npz"),
        "selection_and_evaluation": evaluated,
        "error_slices": slices,
        "versions": verify_runtime(config),
        "fresh_final_generated": False,
        "bank_activation_allowed": False,
    }
    write_json(directory / "manifest.json", manifest)
    manifest_sha = digest(directory / "manifest.json")
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_algorithm_probe", "--verify", str(directory), manifest_sha],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    _require(process.returncode == 0, f"reload verification failed: {process.stderr[-1000:]}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(
        directory / "state.json", {"status": "complete", "candidate_id": candidate_id, "manifest_sha256": manifest_sha}
    )
    return {
        "candidate_id": candidate_id,
        "manifest_sha256": manifest_sha,
        "nominal_all_groups_passed": evaluated["conditions"]["nominal"]["all_groups_passed"],
        "required_stress_all_groups_passed": evaluated["conditions"]["new_lawful_rapid_attacker_slow"][
            "all_groups_passed"
        ]
        and evaluated["conditions"]["single_use"]["all_groups_passed"],
    }


def verify_candidate(directory, expected_manifest_sha):
    """New-process reload and exact score/identity parity on all four controls."""
    directory = Path(directory).resolve()
    output = directory.parents[1]
    config, registration, archive, parent, records, stress, _ = registered(output)
    _require(digest(directory / "manifest.json") == expected_manifest_sha, "candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    candidate = _candidate(config, manifest["candidate_id"])
    _require(
        directory.name == candidate["id"] and manifest["requested_parameters"] == candidate["parameters"],
        "candidate identity or parameters changed",
    )
    _require(
        manifest["protocol_sha256"] == registration["protocol_sha256"]
        and manifest["runner_sha256"] == registration["runner_sha256"],
        "candidate source/protocol changed",
    )
    _require(
        manifest["matrix_sha256"] == {r["dataset_id"]: r["matrix_sha256"] for r in records}
        and manifest["stress_matrix_sha256"] == {r["name"]: r["stress_matrix_sha256"] for r in stress},
        "candidate source matrices changed",
    )
    _require(digest(directory / "pipeline.joblib") == manifest["pipeline_sha256"], "candidate pipeline changed")
    _require(digest(directory / "controls.npz") == manifest["controls_sha256"], "candidate controls changed")
    model = joblib.load(directory / "pipeline.joblib")
    _require(
        isinstance(model, Pipeline) and list(model.named_steps) == ["public_columns", "observed_columns", "classifier"],
        "candidate Pipeline contract changed",
    )
    _require(model.named_steps["public_columns"].transformers_[0][2] == list(range(79)), "public selector changed")
    _require(
        model.named_steps["observed_columns"].retained_indices_ == manifest["retained_train_columns"],
        "train-only observed column selection changed",
    )
    parity = {}
    with np.load(directory / "controls.npz", allow_pickle=False) as saved:
        for name in CONDITIONS:
            x, labels, truth, groups, event_ids, case_ids = _values(archive, records, stress, name)
            scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
            for field, actual in (
                ("scores", scores),
                ("labels", labels),
                ("truth", truth),
                ("groups", np.asarray(groups)),
                ("event_ids", np.asarray(event_ids)),
                ("case_ids", np.asarray(case_ids)),
            ):
                _require(np.array_equal(actual, saved[f"{name}_{field}"]), f"candidate reload {name} {field} differs")
            parity[name] = {"rows": len(scores), "max_abs_score_error": 0.0}
    return {"verified": True, "manifest_sha256": expected_manifest_sha, "parity": parity}


def finalize(output, reports):
    output = Path(output).resolve()
    config, registration, archive, parent, records, stress, baseline = registered(output)
    candidates = []
    for index, item in enumerate(config["candidate_schedule"]):
        directory = output / "candidates" / item["id"]
        if not (directory / "state.json").exists():
            continue
        state = read_json(directory / "state.json")
        if state["status"] != "complete":
            candidates.append({"id": item["id"], "status": state["status"]})
            continue
        manifest_sha = state["manifest_sha256"]
        _require(digest(directory / "manifest.json") == manifest_sha, "candidate changed before selection")
        manifest = read_json(directory / "manifest.json")
        conditions = manifest["selection_and_evaluation"]["conditions"]
        nominal = conditions["nominal"]
        required = ("new_lawful_rapid_attacker_slow", "single_use")
        eligible = nominal["all_groups_passed"] and all(conditions[name]["all_groups_passed"] for name in required)
        nominal_groups = nominal["groups"]
        candidates.append(
            {
                "id": item["id"],
                "status": "complete",
                "eligible_development": eligible,
                "manifest_sha256": manifest_sha,
                "threshold": manifest["selection_and_evaluation"]["selection"]["threshold"],
                "min_nominal_recall": min(row["recall"] for row in nominal_groups.values()),
                "max_nominal_fpr": max(row["false_positive_rate"] for row in nominal_groups.values()),
                "nominal_all_groups_passed": nominal["all_groups_passed"],
                "rapid_all_groups_passed": conditions["new_lawful_rapid_attacker_slow"]["all_groups_passed"],
                "single_use_all_groups_passed": conditions["single_use"]["all_groups_passed"],
                "matched_policy_all_groups_passed": conditions["new_matched_policy"]["all_groups_passed"],
                "schedule_index": index,
            }
        )
    eligible = [r for r in candidates if r.get("eligible_development")]
    selected = (
        max(
            eligible,
            key=lambda r: (r["min_nominal_recall"], -r["max_nominal_fpr"], r["threshold"], -r["schedule_index"]),
        )
        if eligible
        else None
    )
    summary = {
        "status": "development_candidate" if selected else "no_development_quality_candidate",
        "selected_candidate": selected["id"] if selected else None,
        "selected_threshold": selected["threshold"] if selected else None,
        "candidates": candidates,
        "resource_reports": reports,
        "baseline_new79": {
            "manifest_sha256": config["baseline"]["manifest_sha256"],
            "selection": baseline["selection"],
            "nominal": baseline["validation_and_stress"]["new_nominal"],
            "rapid": baseline["validation_and_stress"]["new_lawful_rapid_attacker_slow"],
            "single_use": baseline["validation_and_stress"]["single_use"],
        },
        "protocol_sha256": registration["protocol_sha256"],
        "preregistration_sha256": digest(output / "preregistration.json"),
        "fresh_final_gate_open": False,
        "fresh_final_generated": False,
        "bank_activation_allowed": False,
    }
    write_json(output / "selection.json", summary)
    return summary


def run_all(output):
    output = Path(output).resolve()
    config, registration, archive, parent, records, stress, baseline = registered(output)
    _require(not (output / "supervision-summary.json").exists(), "supervised attempt already started")
    _require(not (output / "candidates").exists(), "candidate output already exists")
    _require(
        len(config["candidate_schedule"]) == config["resources"]["maximum_new_fit_attempts"] == 4,
        "fit attempt budget changed",
    )
    limits = ResourceLimits.from_protocol(config["resources"])
    started = time.monotonic()
    reports = []
    os.environ["SAFEFLOW_ALGORITHM_PROBE_SUPERVISED"] = "1"
    write_json(output / "supervision-summary.json", {"status": "started", "reports": [], "maximum_new_fit_attempts": 4})
    for candidate in config["candidate_schedule"]:
        name = candidate["id"]
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.lab_quality_algorithm_probe", "--fit", str(output), name],
            limits=limits,
            stage=f"fit-{name}",
            total_started=started,
            is_fit=True,
        )
        reports.append(report)
        write_json(
            output / "supervision-summary.json",
            {
                "status": "running" if report["status"] == "succeeded" else "incomplete",
                "reports": reports,
                "maximum_new_fit_attempts": 4,
                "completed": sum(r["status"] == "succeeded" for r in reports),
            },
        )
        if report["status"] != "succeeded":
            raise RuntimeError(f"fit {name} incomplete: {report['reason']}")
        print(json.dumps({"candidate": name, "resource_report": report}, ensure_ascii=False), flush=True)
    summary = finalize(output, reports)
    write_json(
        output / "supervision-summary.json",
        {
            "status": "complete",
            "reports": reports,
            "maximum_new_fit_attempts": 4,
            "completed": len(reports),
            "selection_sha256": digest(output / "selection.json"),
        },
    )
    return {
        "status": summary["status"],
        "selected_candidate": summary["selected_candidate"],
        "selection_sha256": digest(output / "selection.json"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", type=Path)
    action.add_argument("--run", type=Path)
    action.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    action.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    args = parser.parse_args()
    if args.prepare:
        result = prepare(args.prepare)
    elif args.run:
        result = run_all(args.run)
    elif args.fit:
        result = fit_one(args.fit[0], args.fit[1])
    else:
        result = verify_candidate(args.verify[0], args.verify[1])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
