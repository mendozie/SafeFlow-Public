"""Reproducible, bounded CatBoost/XGBoost comparison against frozen H3 controls."""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL_PATH = ROOT / "configs/phase4/issue9-model-comparison-v1.json"
H3_FINAL_TEMPLATE = ROOT / "configs/phase2/auth-holdout-v1.json"
EVIDENCE_PATH = ROOT / "docs/phase2/auth-development-evidence.json"


def final_holdout(protocol, h3_holdout):
    selected = protocol["new_final"]
    if (
        selected["condition"] != "capability"
        or selected["prevalences"] != h3_holdout["prevalences"]
        or selected["history_rows"] != h3_holdout["history_rows"]
        or selected["minimum_scored_rows_per_world_and_prevalence"]
        != h3_holdout["minimum_scored_rows_per_world_and_prevalence"]
        or [world["name"] for world in selected["worlds"]] != [world["name"] for world in h3_holdout["worlds"]]
        or [world["overrides"] for world in selected["worlds"]]
        != [world["overrides"] for world in h3_holdout["worlds"]]
        or len({world["seed"] for world in selected["worlds"]}) != 5
        or {world["seed"] for world in selected["worlds"]} & {world["seed"] for world in h3_holdout["worlds"]}
    ):
        raise ValueError("new final groups must preserve frozen H3 world definitions with fresh seeds")
    result = deepcopy(h3_holdout)
    result["worlds"] = deepcopy(selected["worlds"])
    result["unused_when"] = "none: generate all ten groups for preregistered diagnostics even if selection is null"
    return result


def frozen_development_records(records, protocol):
    source = protocol["source_h3"]
    expected = {
        (condition, prevalence, seed)
        for condition in source["conditions"]
        for prevalence in source["prevalences"]
        for seed in source["seeds"]
    }
    actual = [(row["condition"], row["prevalence"], row["seed"]) for row in records]
    if len(actual) != source["development_datasets"] or set(actual) != expected:
        raise ValueError("exactly twelve frozen development groups required")
    result = []
    for row in records:
        expected_path = f"datasets/dev-{row['condition']}-p{row['prevalence']}-seed{row['seed']}"
        if row["path"] != expected_path or not isinstance(row.get("file_hashes"), dict):
            raise ValueError("frozen dataset path or file hashes differ")
        result.append({**row, "path": f"h3/{expected_path}"})
    return result


def stage_label(name, candidate=None, dataset=None):
    label = name + ("-" + candidate if candidate else "") + ("-" + dataset if dataset else "")
    safe = label.replace(".", "_")
    if not safe or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in safe):
        raise ValueError("unsafe supervised stage identity")
    return safe


def require_pinned_file_hashes(protocol, root):
    root = Path(root).resolve()
    pinned = {
        "docs/phase2/auth-development-evidence.json": protocol["source_h3"]["evidence_sha256"],
        "configs/phase2/auth-development-v1.json": protocol["source_h3"]["development_config_sha256"],
        "configs/phase2/auth-holdout-v1.json": protocol["source_h3"]["final_template_sha256"],
        "requirements-phase0.lock": protocol["environment"]["base_lock_sha256"],
    }
    for name, expected in pinned.items():
        if digest(root / name) != expected:
            raise ValueError(f"pinned file checksum differs: {name}")


def validate_output_location(output, root):
    root = Path(root).resolve()
    output = Path(output).resolve()
    allowed_parent = (root / ".local/phase4/issue9").resolve()
    if (
        not allowed_parent.is_relative_to(root)
        or output.parent != allowed_parent
        or not output.name
        or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in output.name)
    ):
        raise ValueError("isolated issue9 output must be one child of this worktree")
    if output.exists():
        raise ValueError("new run output directory required")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def code_hashes():
    paths = [
        *sorted((ROOT / "safeflow").glob("*.py")),
        *sorted((ROOT / "scripts/phase2").glob("*.py")),
        *sorted((ROOT / "scripts/phase4").glob("*.py")),
        PROTOCOL_PATH,
        H3_FINAL_TEMPLATE,
        ROOT / "configs/phase2/auth-development-v1.json",
        ROOT / "requirements-phase0.lock",
        EVIDENCE_PATH,
    ]
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in paths}


def verify_code_hashes(preregistration):
    expected = preregistration["code_sha256"]
    if code_hashes() != expected:
        raise ValueError("source code or frozen configuration changed after preregistration")


def archive_inventory(root):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("H3 archive directory missing")
    entries = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("archive symlink is not a frozen input")
        if path.is_file():
            entries[path.relative_to(root).as_posix()] = {"sha256": digest(path), "bytes": path.stat().st_size}
    if not entries:
        raise ValueError("empty H3 archive")
    return entries


def copy_h3(output, source_archive):
    output = Path(output).resolve()
    source_archive = Path(source_archive).resolve()
    destination = output / "h3"
    if destination.exists() or output.is_relative_to(source_archive) or source_archive.is_relative_to(output):
        raise ValueError("H3 archive destination must be separate and new")
    source_inventory = archive_inventory(source_archive)
    write_json(output / "h3-source-inventory.json", source_inventory)
    shutil.copytree(source_archive, destination)
    if archive_inventory(destination) != source_inventory:
        raise ValueError("copied H3 archive differs from source bytes")
    write_json(
        output / "h3-copy.json",
        {
            "files": len(source_inventory),
            "bytes": sum(row["bytes"] for row in source_inventory.values()),
            "verified": True,
        },
    )


def prefit_gate(output, preregistration):
    """Read back all frozen inputs and eight trusted controls before any fit."""
    from scripts.phase2.auth_training import verify_candidate

    verify_code_hashes(preregistration)
    protocol = preregistration["protocol"]
    h3 = Path(output) / "h3"
    inventory = read_json(Path(output) / "h3-source-inventory.json")
    if archive_inventory(h3) != inventory:
        raise ValueError("H3 input inventory changed after copy")
    evidence = read_json(EVIDENCE_PATH)
    for name in ("datasets.json", "candidates.json", "frozen.json"):
        if digest(h3 / name) != evidence["artifact_sha256"][name]:
            raise ValueError(f"H3 {name} does not match published evidence")
    historical = read_json(h3 / "candidates.json")
    if len(historical) != protocol["source_h3"]["historical_control_fits"]:
        raise ValueError("exactly eight historical controls required")
    records = frozen_development_records(read_json(h3 / "datasets.json"), protocol)
    for record in records:
        directory = (Path(output) / record["path"]).resolve()
        if not directory.is_relative_to(h3.resolve()):
            raise ValueError("development data escaped copied H3 archive")
        for name, expected in record["file_hashes"].items():
            if digest(directory / name) != expected:
                raise ValueError("frozen development dataset checksum mismatch")
    controls = [
        verify_candidate(h3 / row["artifact"]["directory"], row["artifact"]["manifest_sha256"]) for row in historical
    ]
    if sum(item["rows"] for item in controls) != 287344 or any(item["max_abs_error"] != 0 for item in controls):
        raise ValueError("historical control reload parity differs")
    write_json(Path(output) / "development-records.json", records)
    write_json(Path(output) / "historical-controls.json", historical)
    write_json(
        Path(output) / "prefit-gate.json",
        {
            "status": "passed",
            "h3_files": len(inventory),
            "development_datasets": len(records),
            "control_reload": controls,
        },
    )


def rule_flags_for_matrix(matrix, rule_config):
    """Evaluate unchanged rules.v2 on public features only."""
    import numpy as np

    from safeflow.auth_features import AUTH_FEATURE_NAMES
    from safeflow.rules import evaluate_rules

    required = (
        "recipient_new",
        "device_changed",
        "amount_rub",
        "count_1h",
        "night",
        "recipient_unknown",
        "device_unknown",
    )
    indices = {name: AUTH_FEATURE_NAMES.index(name) for name in required}
    if matrix.ndim != 2 or matrix.shape[1] != len(AUTH_FEATURE_NAMES):
        raise ValueError("rules require the complete H3 public feature schema")
    return [
        bool(evaluate_rules({name: float(row[index]) for name, index in indices.items()}, rule_config)["flagged"])
        for row in np.asarray(matrix)
    ]


def validation_selection(output, preregistration):
    """Freeze sixteen validation thresholds, two winners and eligible hybrids."""
    import numpy as np

    from safeflow.rules import RULES_VERSION, RuleConfig
    from scripts.phase2.auth_training import load_part
    from scripts.phase4.issue9_models import new_candidate_configs, verify_new_candidate
    from scripts.phase4.issue9_selection import select_validation

    output = Path(output)
    verify_code_hashes(preregistration)
    protocol = preregistration["protocol"]
    if RULES_VERSION != protocol["rules_and_hybrid"]["rules_version"]:
        raise ValueError("fixed rules version differs")
    records = read_json(output / "development-records.json")
    historical = read_json(output / "historical-controls.json")
    new = [
        read_json(output / f"candidate-{candidate['candidate_id']}.json")
        for candidate in new_candidate_configs(protocol)
    ]
    if len(new) != 8 or len(historical) != 8:
        raise ValueError("sixteen fixed candidates required")
    all_candidates = historical + new
    rule_config = RuleConfig(**protocol["rules_and_hybrid"]["rules_config"])
    validation_rows = []
    for condition in protocol["source_h3"]["conditions"]:
        condition_records = [row for row in records if row["condition"] == condition]
        chunks, _ = load_part(output, condition_records, "validation", 61)
        matrix = np.concatenate([chunk["x"] for chunk in chunks])
        labels = np.concatenate([chunk["observed_labels"] for chunk in chunks]).tolist()
        groups = [chunk["group"] for chunk in chunks for _ in chunk["x"]]
        flags = rule_flags_for_matrix(matrix, rule_config)
        for candidate in (row for row in all_candidates if row["condition"] == condition):
            is_new = candidate["estimator"] in ("catboost", "xgboost")
            directory = output / ("" if is_new else "h3") / candidate["artifact"]["directory"]
            if is_new:
                verified = verify_new_candidate(directory, candidate["artifact"]["manifest_sha256"], protocol)
                if not verified["verified"]:
                    raise ValueError("new candidate reload failed")
            with np.load(directory / "controls.npz", allow_pickle=False) as controls:
                np.testing.assert_allclose(controls["x"], matrix, rtol=0, atol=0, equal_nan=True)
                scores = controls["scores"].tolist()
            validation_rows.append(
                {
                    "candidate_id": candidate["candidate_id"],
                    "condition": condition,
                    "labels": labels,
                    "scores": scores,
                    "groups": groups,
                    "rule_flags": flags,
                }
            )
    suffixes = protocol["selection"]["candidate_order_within_condition"]
    expected = {f"{condition}-{suffix}" for condition in protocol["source_h3"]["conditions"] for suffix in suffixes}
    if len(validation_rows) != 16 or {row["candidate_id"] for row in validation_rows} != expected:
        raise ValueError("candidate identities differ from fixed comparison")
    result = select_validation(validation_rows, suffixes)
    for candidate in all_candidates:
        choice = result[candidate["condition"]]["candidates"][candidate["candidate_id"]]
        if (choice["feasible"], choice["threshold"]) != (
            candidate["validation"]["feasible"],
            candidate["validation"]["threshold"],
        ):
            raise ValueError("candidate validation choice changed from frozen controls")
    selection = {
        "protocol_sha256": preregistration["protocol_sha256"],
        "development_records_sha256": digest(output / "development-records.json"),
        "historical_selection_sha256": digest(output / "h3/selection.json"),
        "rules_source_sha256": digest(ROOT / "safeflow/rules.py"),
        "candidate_manifest_sha256": {
            row["candidate_id"]: row["artifact"]["manifest_sha256"] for row in all_candidates
        },
        "validation_only": True,
        "conditions": result,
    }
    if (output / "selection.json").exists():
        raise ValueError("validation selection already frozen")
    write_json(output / "selection.json", selection)
    write_json(output / "selection-freeze.json", {"selection_sha256": digest(output / "selection.json")})


def verify_frozen_selection(output, preregistration):
    output = Path(output)
    selection = read_json(output / "selection.json")
    freeze = read_json(output / "selection-freeze.json")
    if (
        digest(output / "selection.json") != freeze["selection_sha256"]
        or selection["protocol_sha256"] != preregistration["protocol_sha256"]
        or selection["development_records_sha256"] != digest(output / "development-records.json")
        or selection["rules_source_sha256"] != digest(ROOT / "safeflow/rules.py")
        or not selection["validation_only"]
    ):
        raise ValueError("validation selection changed before final")
    return selection


def generate_final(output, preregistration):
    from scripts.phase2.auth_datasets import prepare_datasets

    verify_code_hashes(preregistration)
    verify_frozen_selection(output, preregistration)
    holdout = final_holdout(preregistration["protocol"], read_json(H3_FINAL_TEMPLATE))
    if (Path(output) / "final-datasets.json").exists():
        raise ValueError("final worlds already generated")
    write_json(Path(output) / "final-configuration.json", holdout)
    records = prepare_datasets(output, holdout, final=True)
    expected = {(prevalence, world["seed"]) for world in holdout["worlds"] for prevalence in holdout["prevalences"]}
    if len(records) != 10 or {(row["prevalence"], row["seed"]) for row in records} != expected:
        raise ValueError("ten preregistered final groups required")
    write_json(
        Path(output) / "final-configuration-freeze.json", {"sha256": digest(Path(output) / "final-configuration.json")}
    )


def _read_jsonl_by_id(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
    result = {row["event_id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("duplicate event IDs in final source")
    return result


def _model_for_score(output, candidate, protocol, selection):
    import io

    import joblib

    from scripts.phase2.auth_training import verify_candidate
    from scripts.phase4.issue9_models import verify_new_candidate

    is_new = candidate["estimator"] in ("catboost", "xgboost")
    directory = Path(output) / ("" if is_new else "h3") / candidate["artifact"]["directory"]
    expected_manifest = selection["candidate_manifest_sha256"][candidate["candidate_id"]]
    if candidate["artifact"]["manifest_sha256"] != expected_manifest:
        raise ValueError("candidate manifest differs from frozen selection")
    if is_new:
        verify_new_candidate(directory, expected_manifest, protocol)
    else:
        verify_candidate(directory, expected_manifest)
    manifest = read_json(directory / "manifest.json")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
        raise ValueError("pipeline changed before final score")
    return joblib.load(io.BytesIO((directory / "pipeline.joblib").read_bytes()))


def _metric_bundle(labels, scores, flags, ids, events, truth, cases):
    from safeflow.evaluation import classification_metrics
    from safeflow.quality_metrics import supplemental_metrics
    from safeflow.research_selection import evaluate_acceptance
    from scripts.phase2.order_development import case_uncertainty

    decisions = [
        {"event_id": event_id, "score": float(score), "flagged": bool(flag)}
        for event_id, score, flag in zip(ids, scores, flags, strict=True)
    ]
    return {
        "metrics": classification_metrics(labels, decisions),
        "acceptance": evaluate_acceptance(labels, decisions),
        "supplemental": supplemental_metrics(events, truth, decisions),
        "uncertainty": case_uncertainty(cases, labels, flags, repeats=500),
    }


def no_continuous_ranking(bundle):
    result = deepcopy(bundle)
    for key in ("metrics", "acceptance"):
        result[key]["average_precision"] = None
        result[key]["roc_auc"] = None
        result[key]["ranking_note"] = "fixed decision policy has no preregistered continuous ranking score"
    return result


def _paired_bundle(cases, labels, first, second, first_id, second_id):
    import numpy as np

    cases, labels, first, second = list(cases), list(labels), list(first), list(second)
    if not cases or len({len(cases), len(labels), len(first), len(second)}) != 1:
        raise ValueError("aligned nonempty paired observations required")
    rows = {}
    discordance = {key: 0 for key in ("first_only_error", "second_only_error", "both_error", "neither_error")}
    for case, label, a, b in zip(cases, labels, first, second, strict=True):
        if label not in (0, 1) or a not in (0, 1) or b not in (0, 1):
            raise ValueError("paired labels and decisions must be binary")
        counts = rows.setdefault(case, np.zeros(8, dtype=np.int64))
        counts[2 * int(label) + int(a)] += 1
        counts[4 + 2 * int(label) + int(b)] += 1
        first_error, second_error = bool(a) != bool(label), bool(b) != bool(label)
        key = (
            "both_error"
            if first_error and second_error
            else "first_only_error"
            if first_error
            else "second_only_error"
            if second_error
            else "neither_error"
        )
        discordance[key] += 1
    matrix = np.asarray(list(rows.values()), dtype=np.int64)
    totals = matrix.sum(axis=0)
    rng = np.random.default_rng(6060)

    def ratio(counts, metric, offset):
        tn, fp, fn, tp = counts[..., offset : offset + 4].T
        numerator, denominator = {
            "recall": (tp, tp + fn),
            "false_positive_rate": (fp, fp + tn),
            "precision": (tp, tp + fp),
        }[metric]
        return numerator, denominator

    result = {
        "direction": f"{first_id} minus {second_id}",
        "clusters": len(matrix),
        "sampling_unit": "same case draws for both models within one synthetic world",
        "repeats": 500,
        "seed": 6060,
        "discordance": discordance,
    }
    sampled = {metric: [] for metric in ("recall", "false_positive_rate", "precision")}
    for start in range(0, 500, 25):
        draws = rng.integers(len(matrix), size=(min(25, 500 - start), len(matrix)))
        sample = matrix[draws].sum(axis=1)
        for metric in sampled:
            left, left_n = ratio(sample, metric, 0)
            right, right_n = ratio(sample, metric, 4)
            valid = (left_n > 0) & (right_n > 0)
            sampled[metric].extend((left[valid] / left_n[valid] - right[valid] / right_n[valid]).tolist())
    for metric, values in sampled.items():
        left, left_n = ratio(totals, metric, 0)
        right, right_n = ratio(totals, metric, 4)
        result[metric] = {
            "difference": float(left / left_n - right / right_n) if left_n and right_n else None,
            "interval": np.quantile(values, [0.025, 0.975]).tolist() if values else None,
            "valid_repeats": len(values),
        }
    result["limitation"] = "conditional percentile case bootstrap; not an across-world or real-bank guarantee"
    return result


def score_final_group(output, preregistration, dataset_id):
    """Apply frozen decisions on one fresh world without any fitting or tuning."""
    import numpy as np

    from safeflow.rules import RuleConfig
    from scripts.phase2.auth_training import load_part
    from scripts.phase4.issue9_models import new_candidate_configs
    from scripts.phase4.issue9_selection import apply_frozen_selection

    output = Path(output)
    verify_code_hashes(preregistration)
    selection = verify_frozen_selection(output, preregistration)
    protocol = preregistration["protocol"]
    if digest(output / "final-configuration.json") != read_json(output / "final-configuration-freeze.json")["sha256"]:
        raise ValueError("final configuration changed after generation")
    records = read_json(output / "final-datasets.json")
    expected = {
        (prevalence, world["seed"])
        for world in protocol["new_final"]["worlds"]
        for prevalence in protocol["new_final"]["prevalences"]
    }
    if len(records) != 10 or {(row["prevalence"], row["seed"]) for row in records} != expected:
        raise ValueError("final dataset identities changed")
    selected = [row for row in records if row["dataset_id"] == dataset_id]
    if len(selected) != 1 or selected[0]["condition"] != "capability":
        raise ValueError("unknown final capability group")
    record = selected[0]
    directory = output / record["path"]
    for name, expected_hash in record["file_hashes"].items():
        if digest(directory / name) != expected_hash:
            raise ValueError("final dataset checksum mismatch")
    chunks, _ = load_part(output, [record], "test", 61)
    chunk = chunks[0]
    matrix, ids = chunk["x"], chunk["event_ids"].tolist()
    labels, cases = chunk["labels"].tolist(), chunk["case_ids"].tolist()
    if len(ids) < protocol["new_final"]["minimum_scored_rows_per_world_and_prevalence"]:
        raise ValueError("final group below preregistered minimum")
    events_by_id = _read_jsonl_by_id(directory / "events.jsonl")
    truth_by_id = _read_jsonl_by_id(directory / "truth.jsonl")
    events, truth = [events_by_id[event_id] for event_id in ids], [truth_by_id[event_id] for event_id in ids]
    if any(int(row["is_fraud"]) != int(label) for row, label in zip(truth, labels, strict=True)):
        raise ValueError("private truth and saved matrix disagree")
    rule_config = RuleConfig(**protocol["rules_and_hybrid"]["rules_config"])
    rule_flags = rule_flags_for_matrix(matrix, rule_config)
    cell = selection["conditions"]["capability"]
    historical = [row for row in read_json(output / "historical-controls.json") if row["condition"] == "capability"]
    new = [
        read_json(output / f"candidate-{config['candidate_id']}.json")
        for config in new_candidate_configs(protocol)
        if config["condition"] == "capability"
    ]
    candidates = historical + new
    if len(candidates) != 8:
        raise ValueError("all eight fixed capability candidates required")
    metrics = {
        "rules.v2": no_continuous_ranking(
            _metric_bundle(labels, [float(flag) for flag in rule_flags], rule_flags, ids, events, truth, cases)
        )
    }
    arrays = {
        "event_ids": np.asarray(ids),
        "truth": np.asarray(labels, dtype=np.uint8),
        "rules_flags": np.asarray(rule_flags, dtype=np.uint8),
    }
    decisions_by_id = {}
    scores_by_id = {}
    errors = []
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        model = _model_for_score(output, candidate, protocol, selection)
        scores = np.asarray(model.predict_proba(matrix)[:, 1], dtype=np.float64)
        if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
            raise ValueError("non-finite or out-of-range final score")
        choice = cell["candidates"][candidate_id]
        flags = apply_frozen_selection(choice, scores.tolist())
        metrics[candidate_id] = _metric_bundle(labels, scores.tolist(), flags, ids, events, truth, cases)
        arrays[f"score__{candidate_id}"] = scores
        arrays[f"flag__{candidate_id}"] = np.asarray(flags, dtype=np.uint8)
        scores_by_id[candidate_id] = scores
        decisions_by_id[candidate_id] = flags
        errors.extend(
            {
                "candidate_id": candidate_id,
                "event_id": event_id,
                "case_id": case_id,
                "is_fraud": bool(label),
                "score": float(score),
                "flagged": bool(flag),
                "scenario": target["scenario"],
                "legitimate_kind": target["legitimate_kind"],
            }
            for event_id, case_id, label, score, flag, target in zip(
                ids, cases, labels, scores, flags, truth, strict=True
            )
            if bool(label) != bool(flag)
        )
        del model
    winner = cell["selected_candidate_id"]
    if winner is not None and cell["hybrid"] is not None and cell["hybrid"]["feasible"]:
        hybrid_choice = cell["hybrid"]
        hybrid_flags = apply_frozen_selection(hybrid_choice, scores_by_id[winner].tolist(), rule_flags)
        metrics["hybrid.v2"] = no_continuous_ranking(
            _metric_bundle(labels, scores_by_id[winner].tolist(), hybrid_flags, ids, events, truth, cases)
        )
        arrays["hybrid_flags"] = np.asarray(hybrid_flags, dtype=np.uint8)
    pairs = {}
    for estimator in ("hgb", "rf", "catboost", "xgboost"):
        first_id = f"capability-fullauth-{estimator}"
        second_id = f"capability-networkonly-{estimator}"
        pairs[f"{first_id}__vs__{second_id}"] = _paired_bundle(
            cases, labels, decisions_by_id[first_id], decisions_by_id[second_id], first_id, second_id
        )
    for representation in ("fullauth", "networkonly"):
        for challenger in ("catboost", "xgboost"):
            for control in ("hgb", "rf"):
                first_id = f"capability-{representation}-{challenger}"
                second_id = f"capability-{representation}-{control}"
                pairs[f"{first_id}__vs__{second_id}"] = _paired_bundle(
                    cases, labels, decisions_by_id[first_id], decisions_by_id[second_id], first_id, second_id
                )
    score_dir = output / "final-scores"
    score_dir.mkdir(exist_ok=True)
    np.savez_compressed(score_dir / f"{dataset_id}.npz", **arrays)
    from safeflow.experiment import write_jsonl

    write_jsonl(score_dir / f"{dataset_id}.errors.jsonl", errors)
    write_json(
        score_dir / f"{dataset_id}.json",
        {
            "dataset_id": dataset_id,
            "rows": len(ids),
            "input_sha256": record["file_hashes"],
            "selection_sha256": digest(output / "selection.json"),
            "metrics": metrics,
            "paired_recall": pairs,
            "hybrid_status": cell["hybrid"]
            if cell["hybrid"] is None or not cell["hybrid"]["feasible"]
            else {
                "feasible": True,
                "threshold": cell["hybrid"]["threshold"],
                "degenerate_rules_only": cell["hybrid"]["degenerate_rules_only"],
            },
            "scores_sha256": digest(score_dir / f"{dataset_id}.npz"),
            "errors_sha256": digest(score_dir / f"{dataset_id}.errors.jsonl"),
        },
    )


def environment_gate(output, preregistration):
    """Check the actual isolated interpreter and all pinned requirements."""
    import importlib.metadata as metadata
    import platform

    import catboost
    import xgboost

    del catboost, xgboost
    verify_code_hashes(preregistration)
    protocol = preregistration["protocol"]
    if platform.python_version() != "3.14.7" or sys.platform != "win32":
        raise ValueError("approved CPython 3.14.7 Windows runtime required")
    lock = {
        name.lower(): version.strip()
        for line in (ROOT / "requirements-phase0.lock").read_text(encoding="utf-8").splitlines()
        if "==" in line
        for name, version in [line.split("==", 1)]
    }
    mismatches = {
        name: {"expected": version, "actual": metadata.version(name)}
        for name, version in lock.items()
        if metadata.version(name) != version
    }
    extras = protocol["environment"]["additional_pins"]
    mismatches.update(
        {
            name: {"expected": version, "actual": metadata.version(name)}
            for name, version in extras.items()
            if metadata.version(name) != version
        }
    )
    if mismatches:
        raise ValueError(f"pinned environment differs: {mismatches}")
    check = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, check=False)
    if check.returncode != 0:
        raise ValueError(f"pip check failed: {check.stdout} {check.stderr}")
    wheel_dir = ROOT / ".local/phase4/issue9-wheels"
    for package, expected in (
        ("catboost", protocol["environment"]["catboost_win_amd64_cp314_wheel_sha256"]),
        ("xgboost", protocol["environment"]["xgboost_win_amd64_wheel_sha256"]),
    ):
        wheels = list(wheel_dir.glob(f"{package}-*.whl"))
        if len(wheels) != 1 or digest(wheels[0]) != expected:
            raise ValueError(f"{package} wheel checksum differs")
    installed = sorted(
        (distribution.metadata["Name"], distribution.version) for distribution in metadata.distributions()
    )
    actual_lock = Path(output) / "requirements-actual.lock"
    actual_lock.write_text(
        "".join(f"{name}=={version}\n" for name, version in installed), encoding="utf-8", newline="\n"
    )
    write_json(
        Path(output) / "environment-gate.json",
        {
            "status": "passed",
            "python": platform.python_version(),
            "base_lock_packages": len(lock),
            "additional_pins": extras,
            "actual_lock_packages": len(installed),
            "actual_lock_sha256": digest(actual_lock),
            "pip_check": check.stdout.strip(),
            "runtime": runtime_context(),
            "executable": sys.executable,
        },
    )


def _fit_worker(output, preregistration, candidate_id):
    from scripts.phase4.issue9_models import fit_one, new_candidate_configs

    verify_code_hashes(preregistration)
    if read_json(Path(output) / "prefit-gate.json")["status"] != "passed":
        raise ValueError("pre-fit control gate missing")
    if read_json(Path(output) / "environment-gate.json")["status"] != "passed":
        raise ValueError("isolated environment gate missing")
    protocol = preregistration["protocol"]
    chosen = [candidate for candidate in new_candidate_configs(protocol) if candidate["candidate_id"] == candidate_id]
    if len(chosen) != 1:
        raise ValueError("candidate absent from fixed fit order")
    if (Path(output) / f"candidate-{candidate_id}.json").exists():
        raise ValueError("candidate already fitted")
    records = [
        row
        for row in read_json(Path(output) / "development-records.json")
        if row["condition"] == chosen[0]["condition"]
    ]
    result = fit_one(
        output,
        chosen[0],
        records,
        protocol,
        source_sha256=preregistration["code_sha256"],
        protocol_sha256=preregistration["protocol_sha256"],
    )
    write_json(Path(output) / f"candidate-{candidate_id}.json", result)


def finish_report(output, preregistration):
    """Read back the complete frozen run and summarize every final group."""
    from scripts.phase4.issue9_models import new_candidate_configs, verify_new_candidate

    output = Path(output)
    verify_code_hashes(preregistration)
    selection = verify_frozen_selection(output, preregistration)
    if archive_inventory(preregistration["source_archive"]) != read_json(output / "h3-source-inventory.json"):
        raise ValueError("original H3 archive changed during run")
    if archive_inventory(output / "h3") != read_json(output / "h3-source-inventory.json"):
        raise ValueError("copied H3 archive changed during run")
    records = read_json(output / "final-datasets.json")
    if len(records) != 10:
        raise ValueError("incomplete fresh final groups")
    group_reports = {}
    for record in records:
        directory = output / record["path"]
        for name, expected in record["file_hashes"].items():
            if digest(directory / name) != expected:
                raise ValueError("final dataset changed during evaluation")
        report_path = output / "final-scores" / f"{record['dataset_id']}.json"
        group = read_json(report_path)
        if group["selection_sha256"] != digest(output / "selection.json"):
            raise ValueError("final group used another validation selection")
        for suffix, hash_key in ((".npz", "scores_sha256"), (".errors.jsonl", "errors_sha256")):
            if digest(output / "final-scores" / f"{record['dataset_id']}{suffix}") != group[hash_key]:
                raise ValueError("final group scores or errors changed")
        group_reports[record["dataset_id"]] = {"sha256": digest(report_path), "rows": group["rows"]}
    new = [
        read_json(output / f"candidate-{config['candidate_id']}.json")
        for config in new_candidate_configs(preregistration["protocol"])
    ]
    if len(new) != preregistration["protocol"]["training"]["new_fits"]:
        raise ValueError("fewer than eight new fits")
    reload = [
        verify_new_candidate(
            output / row["artifact"]["directory"], row["artifact"]["manifest_sha256"], preregistration["protocol"]
        )
        for row in new
    ]
    passing = {}
    for candidate_id in selection["conditions"]["capability"]["candidates"]:
        passing[candidate_id] = all(
            read_json(output / "final-scores" / f"{record['dataset_id']}.json")["metrics"][candidate_id]["acceptance"][
                "passed"
            ]
            for record in records
        )
    winner = selection["conditions"]["capability"]["selected_candidate_id"]
    result = {
        "status": "completed",
        "role": "synthetic research comparison only; no banking activation",
        "new_fits": len(new),
        "control_refits": 0,
        "final_groups": len(records),
        "selected_capability_candidate": winner,
        "selected_candidate_quality_gate": passing[winner] if winner else False,
        "candidate_quality_gates": passing,
        "selection_sha256": digest(output / "selection.json"),
        "input_inventory_sha256": digest(output / "h3-source-inventory.json"),
        "group_reports": group_reports,
        "new_reload": reload,
        "accepted_bank_main_sha": preregistration["protocol"]["accepted_bank_main_sha"],
        "synthetic_population_limitation": "new generator seeds do not prove real-bank effectiveness",
    }
    write_json(output / "result.json", result)


def run_worker(output, stage, candidate_id=None, dataset_id=None):
    output = Path(output).resolve()
    require_supervised_stage(output, stage_label(stage, candidate_id, dataset_id))
    preregistration = read_json(output / "preregistration.json")
    if digest(PROTOCOL_PATH) != preregistration["protocol_sha256"]:
        raise ValueError("protocol changed after preregistration")
    require_pinned_file_hashes(preregistration["protocol"], ROOT)
    if stage == "environment":
        environment_gate(output, preregistration)
    elif stage == "copy":
        verify_code_hashes(preregistration)
        copy_h3(output, preregistration["source_archive"])
    elif stage == "prefit":
        prefit_gate(output, preregistration)
    elif stage == "fit":
        _fit_worker(output, preregistration, candidate_id)
    elif stage == "selection":
        validation_selection(output, preregistration)
    elif stage == "final_generation":
        generate_final(output, preregistration)
    elif stage == "final_score":
        score_final_group(output, preregistration, dataset_id)
    elif stage == "report":
        finish_report(output, preregistration)
    else:
        raise ValueError("unknown supervised stage")


def require_supervised_stage(output, label):
    """Reject accidental direct worker invocation outside its owned parent stage."""
    import psutil

    try:
        auth = read_json(Path(output) / "stage-authorization.json")
        token = os.environ["SAFEFLOW_ISSUE9_STAGE_TOKEN"]
        # Windows may insert a launcher between Popen and the Python worker.
        # Bind the short-lived token to the owning orchestrator in the ancestry.
        owner_in_ancestry = any(
            parent.pid == auth.get("parent_pid") and parent.create_time() == auth.get("parent_create_time")
            for parent in psutil.Process().parents()
        )
        valid = (
            auth.get("stage") == label
            and owner_in_ancestry
            and not auth.get("expired", False)
            and secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), auth.get("token_sha256", ""))
        )
    except FileNotFoundError, KeyError, ValueError, psutil.Error:
        valid = False
    if not valid:
        raise ValueError("supervised stage authorization required")


def run(output, source_root):
    """Execute one sequential, pre-registered run; stop on the first failed stage."""
    from scripts.phase4.issue9_models import new_candidate_configs

    output = Path(output).resolve()
    source_root = Path(source_root).resolve()
    protocol = read_json(PROTOCOL_PATH)
    if protocol["status"] != "approved_for_one_bounded_run":
        raise ValueError("one complete run was not approved")
    require_pinned_file_hashes(protocol, ROOT)
    validate_output_location(output, ROOT)
    source_archive = (source_root / protocol["source_h3"]["archive"]).resolve()
    if not source_archive.is_relative_to(source_root) or not source_archive.is_dir() or source_root == ROOT:
        raise ValueError("trusted original H3 archive required outside this worktree")
    output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    git_head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    preregistration = {
        "protocol": protocol,
        "protocol_sha256": digest(PROTOCOL_PATH),
        "code_sha256": code_hashes(),
        "source_archive": str(source_archive),
        "source_git_head": git_head,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "accepted_bank_main_sha": protocol["accepted_bank_main_sha"],
        "run_output": str(output),
    }
    write_json(output / "preregistration.json", preregistration)
    limits = ResourceLimits.from_protocol(protocol["resources"])
    state = {
        "status": "running",
        "completed_stages": [],
        "fit_attempts": [],
        "fit_completed": [],
        "started_utc": preregistration["started_utc"],
    }
    write_json(output / "run-state.json", state)

    def stage(name, *, candidate=None, dataset=None, is_fit=False):
        cmd = [sys.executable, "-B", "-m", "scripts.phase4.issue9_run", "--worker-stage", name, "--output", str(output)]
        if candidate:
            cmd.extend(["--candidate", candidate])
        if dataset:
            cmd.extend(["--dataset", dataset])
        label = stage_label(name, candidate, dataset)
        if is_fit:
            if len(state["fit_attempts"]) >= protocol["resources"]["maximum_fit_attempts"]:
                raise ValueError("fit attempt cap reached")
            state["fit_attempts"].append(candidate)
            write_json(output / "run-state.json", state)
        import psutil

        token = secrets.token_hex(32)
        write_json(
            output / "stage-authorization.json",
            {
                "stage": label,
                "parent_pid": os.getpid(),
                "parent_create_time": psutil.Process().create_time(),
                "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                "expired": False,
            },
        )
        previous = os.environ.get("SAFEFLOW_ISSUE9_STAGE_TOKEN")
        os.environ["SAFEFLOW_ISSUE9_STAGE_TOKEN"] = token
        try:
            report = supervise_stage(output, cmd, limits=limits, stage=label, total_started=started, is_fit=is_fit)
        finally:
            if previous is None:
                os.environ.pop("SAFEFLOW_ISSUE9_STAGE_TOKEN", None)
            else:
                os.environ["SAFEFLOW_ISSUE9_STAGE_TOKEN"] = previous
            write_json(output / "stage-authorization.json", {"stage": label, "expired": True})
        if report["status"] != "succeeded":
            raise RuntimeError(f"{label}: {report['reason']}")
        state["completed_stages"].append(label)
        if is_fit:
            state["fit_completed"].append(candidate)
        write_json(output / "run-state.json", state)

    try:
        stage("environment")
        stage("copy")
        stage("prefit")
        for candidate in new_candidate_configs(protocol):
            stage("fit", candidate=candidate["candidate_id"], is_fit=True)
        if len(state["fit_completed"]) != protocol["resources"]["maximum_completed_new_fits"]:
            raise ValueError("eight complete fits required before selection")
        stage("selection")
        stage("final_generation")
        records = read_json(output / "final-datasets.json")
        for record in records:
            stage("final_score", dataset=record["dataset_id"])
        stage("report")
        state["status"] = "completed"
        state["elapsed_seconds"] = time.monotonic() - started
        write_json(output / "run-state.json", state)
        return 0
    except BaseException as exc:
        state["status"] = "incomplete"
        state["reason"] = f"{type(exc).__name__}: {exc}"
        state["elapsed_seconds"] = time.monotonic() - started
        write_json(output / "run-state.json", state)
        write_json(output / "incomplete.json", state)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument(
        "--worker-stage",
        choices=("environment", "copy", "prefit", "fit", "selection", "final_generation", "final_score", "report"),
    )
    parser.add_argument("--candidate")
    parser.add_argument("--dataset")
    args = parser.parse_args()
    if args.worker_stage:
        run_worker(args.output, args.worker_stage, args.candidate, args.dataset)
        return 0
    if args.source_root is None:
        parser.error("--source-root required for a complete run")
    return run(args.output, args.source_root)


if __name__ == "__main__":
    raise SystemExit(main())
