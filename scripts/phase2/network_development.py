"""Reproducible comparison on already exposed development worlds; never a final acceptance run."""

# ruff: noqa: E402 - direct CLI execution needs the repository root before local imports.

import argparse
import hashlib
import io
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.pipeline import Pipeline
from threadpoolctl import threadpool_limits

from safeflow.context_features import CONTEXT_FEATURE_NAMES, CONTEXT_FEATURE_VERSION, context_feature_rows
from safeflow.contracts import ObservedEvent, Truth
from safeflow.evaluation import classification_metrics
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from safeflow.features import feature_rows
from safeflow.network_features import NETWORK_FEATURE_NAMES, NETWORK_FEATURE_VERSION, network_feature_rows
from safeflow.quality_metrics import supplemental_metrics
from safeflow.research_selection import apply_operating_point, choose_operating_point

SEEDS = (42, 43, 44)
BASE = ROOT / ".local/phase2/models/final-13-09-2026"
FEATURE_SETS = {CONTEXT_FEATURE_VERSION: CONTEXT_FEATURE_NAMES, NETWORK_FEATURE_VERSION: NETWORK_FEATURE_NAMES}
SOURCES = (
    Path(__file__).resolve(),
    *(
        ROOT / "safeflow" / name
        for name in (
            "contracts.py",
            "features.py",
            "context_features.py",
            "network_features.py",
            "quality_metrics.py",
            "evaluation.py",
            "experiment.py",
            "research_selection.py",
        )
    ),
)


def candidate_configs():
    """Six frozen paired configurations; no tuning against the exposed audit."""
    estimators = (
        (
            "rf",
            "random_forest",
            RandomForestClassifier(n_estimators=100, max_depth=8, min_samples_leaf=5, random_state=42, n_jobs=1),
        ),
        (
            "hgb-small",
            "hgb",
            HistGradientBoostingClassifier(
                max_iter=250,
                learning_rate=0.05,
                max_leaf_nodes=15,
                l2_regularization=1,
                early_stopping=False,
                random_state=42,
            ),
        ),
        (
            "hgb-regularized",
            "hgb",
            HistGradientBoostingClassifier(
                max_iter=250,
                learning_rate=0.05,
                max_leaf_nodes=31,
                l2_regularization=10,
                early_stopping=False,
                random_state=42,
            ),
        ),
    )
    return [
        {
            "candidate_id": f"{version}-{suffix}",
            "feature_version": version,
            "feature_names": list(names),
            "estimator": kind,
            "parameters": estimator.get_params(deep=False),
        }
        for version, names in FEATURE_SETS.items()
        for suffix, kind, estimator in estimators
    ]


def make_estimator(config):
    classes = {"random_forest": RandomForestClassifier, "hgb": HistGradientBoostingClassifier}
    return classes[config["estimator"]](**config["parameters"])


def source_hashes():
    return {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}


def load_audit_context(base):
    """Read matching exposed test rows only after validation selection is saved."""
    events, truth = {}, {}
    for seed in SEEDS:
        folder = Path(base) / f"n30000-seed{seed}" / "dataset"
        selected = set(read_json(folder / "split.json")["parts"]["test"])
        for row in read_jsonl(folder / "events.jsonl"):
            if row["event_id"] in selected:
                events[row["event_id"]] = ObservedEvent.model_validate(row)
        for row in read_jsonl(folder / "truth.jsonl"):
            if row["event_id"] in selected:
                truth[row["event_id"]] = Truth.model_validate(row)
    return events, truth


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def select_candidate(records):
    feasible = [record for record in records if record["validation"]["feasible"]]
    if not feasible:
        return None

    def key(record):
        validation = record["validation"]
        counts = validation["metrics"]["confusion_matrix"]
        return counts[1][1], -counts[0][1], validation["threshold"]

    return max(feasible, key=key)["candidate_id"]


def labelled_partition(ids, features, truth, names):
    known = [eid for eid in ids if truth[eid]["observed_label"] is not None]
    labels = [truth[eid]["observed_label"] for eid in known]
    if any(type(label) is not bool for label in labels):
        raise ValueError("observed labels must be strict boolean or missing")
    return {
        "event_ids": known,
        "x": [[features[eid][name] for name in names] for eid in known],
        "labels": labels,
        "omitted_missing_labels": [eid for eid in ids if truth[eid]["observed_label"] is None],
    }


def load_development(base):
    """Read only the three named, already exposed snapshots; never generate a world."""
    parts = {
        version: {
            part: {"x": [], "labels": [], "event_ids": [], "omitted_missing_labels": []}
            for part in ("train", "validation", "test")
        }
        for version in FEATURE_SETS
    }
    provenance = []
    seen = set()
    for seed in SEEDS:
        folder = Path(base) / f"n30000-seed{seed}" / "dataset"
        manifest = read_json(folder / "manifest.json")
        config = manifest["config"]["generator"]
        if config["seed"] != seed or config["n"] != 30000:
            raise ValueError("only exposed n30000 development seeds 42/43/44 are permitted")
        files = ("events.jsonl", "truth.jsonl", "features.jsonl", "split.json")
        hashes = {name: digest(folder / name) for name in files}
        if any(hashes[name] != manifest["content_hashes"].get(name) for name in files):
            raise ValueError("saved development snapshot checksum mismatch")
        events = [ObservedEvent.model_validate(row) for row in read_jsonl(folder / "events.jsonl")]
        ids = [str(event.event_id) for event in events]
        if len(events) != 30000 or len(set(ids)) != len(ids) or seen.intersection(ids):
            raise ValueError("development snapshots require 30000 unique, disjoint event IDs")
        seen.update(ids)
        truth_rows = [Truth.model_validate(row).model_dump(mode="json") for row in read_jsonl(folder / "truth.jsonl")]
        if [row["event_id"] for row in truth_rows] != ids:
            raise ValueError("truth must align with observed events")
        truth = {row["event_id"]: row for row in truth_rows}
        split = read_json(folder / "split.json")
        split_ids = [eid for part in ("train", "validation", "test") for eid in split["parts"][part]]
        if len(set(split_ids)) != len(split_ids) or not set(split_ids).issubset(ids):
            raise ValueError("saved split IDs overlap or refer to unknown events")
        timezone = config["timezone_offset_minutes"]
        v2 = feature_rows(events, timezone)
        saved_v2 = read_jsonl(folder / "features.jsonl")
        if saved_v2 != [dict(event_id=eid, **row) for eid, row in zip(ids, v2, strict=True)]:
            raise ValueError("v2 recomputation differs from the exposed saved features")
        v3 = context_feature_rows(events, timezone)
        v4 = network_feature_rows(events, timezone)
        matrices = {CONTEXT_FEATURE_VERSION: v3, NETWORK_FEATURE_VERSION: v4}
        for version, names in FEATURE_SETS.items():
            features = dict(zip(ids, matrices[version], strict=True))
            for part in ("train", "validation", "test"):
                selected_ids = split["parts"][part]
                if part != "test":
                    prepared = labelled_partition(selected_ids, features, truth, names)
                else:
                    prepared = {
                        "event_ids": selected_ids,
                        "x": [[features[eid][name] for name in names] for eid in selected_ids],
                        "labels": [truth[eid]["is_fraud"] for eid in selected_ids],
                        "omitted_missing_labels": [],
                    }
                for key in prepared:
                    parts[version][part][key].extend(prepared[key])
        provenance.append(
            {
                "seed": seed,
                "directory": str(folder.resolve()),
                "config": config,
                "split": split,
                "manifest_sha256": digest(folder / "manifest.json"),
                "content_sha256": hashes,
            }
        )
    for version_parts in parts.values():
        for part in version_parts.values():
            part["x"] = np.asarray(part["x"], dtype=np.float64)
            if not np.isfinite(part["x"]).all() or set(part["labels"]) != {False, True}:
                raise ValueError("finite features and both classes required in each partition")
    return parts, provenance


def save_candidate(directory, model, config, validation, matrix, scores, frozen_hash, environment):
    directory.mkdir()
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "controls.npz", x=matrix, scores=np.asarray(scores))
    manifest = {
        "artifact_version": "network-development.v1",
        **config,
        "validation": validation,
        "versions": environment["versions"],
        "source_sha256": source_hashes(),
        "frozen_sha256": frozen_hash,
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "controls.npz"),
    }
    write_json(directory / "manifest.json", manifest)
    return {
        "directory": directory.name,
        "manifest_sha256": digest(directory / "manifest.json"),
        "pipeline_sha256": manifest["pipeline_sha256"],
        "controls_sha256": manifest["controls_sha256"],
    }


def verify_candidate(directory):
    """Readback only of task-created local joblib files; checksums are not authentication."""
    manifest = read_json(directory / "manifest.json")
    if (
        manifest["artifact_version"] != "network-development.v1"
        or manifest["versions"] != runtime_context()["versions"]
    ):
        raise ValueError("incompatible artifact/runtime")
    if manifest["source_sha256"] != source_hashes():
        raise ValueError("artifact source mismatch")
    if manifest["feature_names"] != list(FEATURE_SETS.get(manifest["feature_version"], ())):
        raise ValueError("artifact feature schema mismatch")
    if digest(directory.parent / "frozen.json") != manifest["frozen_sha256"]:
        raise ValueError("frozen configuration checksum mismatch")
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if (
        hashlib.sha256(model_bytes).hexdigest() != manifest["pipeline_sha256"]
        or digest(directory / "controls.npz") != manifest["controls_sha256"]
    ):
        raise ValueError("artifact checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    if not isinstance(model, Pipeline) or not isinstance(
        model.named_steps.get("classifier"), (HistGradientBoostingClassifier, RandomForestClassifier)
    ):
        raise ValueError("unexpected saved estimator")
    if model.named_steps["classifier"].get_params(deep=False) != manifest["parameters"] or model.n_features_in_ != len(
        manifest["feature_names"]
    ):
        raise ValueError("saved estimator configuration/schema mismatch")
    with np.load(directory / "controls.npz", allow_pickle=False) as controls:
        restored = model.predict_proba(controls["x"])[:, 1]
        np.testing.assert_allclose(restored, controls["scores"], atol=1e-12, rtol=0)
        error = float(np.max(np.abs(restored - controls["scores"])))
        count = len(restored)
    return {"verified": True, "candidate_id": manifest["candidate_id"], "rows": count, "max_abs_error": error}


def verify_run(output):
    records = read_json(output / "result.json")
    with threadpool_limits(limits=1):
        verifications = []
        for record in records["candidates"]:
            artifact = record["artifact"]
            folder = output / artifact["directory"]
            if digest(folder / "manifest.json") != artifact["manifest_sha256"]:
                raise ValueError("candidate manifest checksum mismatch")
            verifications.append(verify_candidate(folder))
    return {"verified": True, "fresh_process": True, "candidates": verifications}


def run(output, base=BASE):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    records = {
        "status": "running",
        "purpose": "development comparison of exposed worlds, not final acceptance",
        "candidates": [],
        "selected_candidate": None,
        "development_audit": None,
    }
    write_json(output / "result.json", records)
    try:
        configs, environment, sources = candidate_configs(), runtime_context(), source_hashes()
        # Capture immutable settings before feature recomputation or any fit.
        write_json(
            output / "requested-config.json",
            {
                "seeds": list(SEEDS),
                "base": str(Path(base).resolve()),
                "candidates": configs,
                "max_fpr": 0.005,
                "min_precision": 0.5,
                "source_sha256": sources,
                "selection": "observed-label validation only; max TP, fewer FP, higher threshold, frozen candidate order",
                "test_role": "already exposed development audit; clean is_fraud; never acceptance",
                "numerical_threads": 1,
                "telemetry": "not available in saved worlds; no synthetic overlay and no imputed evidence",
                "audit_policy": "all six frozen candidates evaluated after selection; no audit-based retuning",
            },
        )
        parts, provenance = load_development(base)
        frozen = {
            "requested_config_sha256": digest(output / "requested-config.json"),
            "candidates": configs,
            "environment": environment,
            "source_sha256": sources,
            "datasets": provenance,
            "partitions": {
                v: {
                    p: {k: val for k, val in part.items() if k not in ("x", "labels")}
                    for p, part in version_parts.items()
                }
                for v, version_parts in parts.items()
            },
            "history": "all prior observed attempts including purged episodes, no hidden labels or world profiles",
            "labels": "train/validation observed_label, explicitly omit missing; old test clean is_fraud",
        }
        write_json(output / "frozen.json", frozen)
        frozen_hash = digest(output / "frozen.json")
        with threadpool_limits(limits=1):
            for config in configs:
                candidate_start = time.perf_counter()
                data = parts[config["feature_version"]]
                model = Pipeline([("classifier", make_estimator(config))])
                model.fit(data["train"]["x"], data["train"]["labels"])
                scores = model.predict_proba(data["validation"]["x"])[:, 1].tolist()
                choice = choose_operating_point(data["validation"]["labels"], scores, max_fpr=0.005, min_precision=0.5)
                artifact = save_candidate(
                    output / config["candidate_id"],
                    model,
                    config,
                    choice,
                    data["validation"]["x"],
                    scores,
                    frozen_hash,
                    environment,
                )
                write_jsonl(
                    output / config["candidate_id"] / "validation-predictions.jsonl",
                    [
                        dict(event_id=eid, **decision)
                        for eid, decision in zip(
                            data["validation"]["event_ids"], apply_operating_point(choice, scores), strict=True
                        )
                    ],
                )
                record = {
                    **config,
                    "validation": choice,
                    "artifact": artifact,
                    "seconds": time.perf_counter() - candidate_start,
                }
                records["candidates"].append(record)
                write_json(output / "result.json", records)
                print(
                    json.dumps(
                        {
                            "candidate": config["candidate_id"],
                            "feasible": choice["feasible"],
                            "validation": choice["metrics"],
                        }
                    ),
                    flush=True,
                )
            selected = select_candidate(records["candidates"])
            records["selected_candidate"] = selected
            write_json(
                output / "selection.json",
                {"candidate_id": selected, "basis": "validation only", "frozen_sha256": frozen_hash},
            )
            audit_events, audit_truth = load_audit_context(base)
            records["development_audits"] = []
            for candidate in records["candidates"]:
                candidate_id = candidate["candidate_id"]
                verify_candidate(output / candidate_id)
                model = joblib.load(output / candidate_id / "pipeline.joblib")
                data = parts[candidate["feature_version"]]["test"]
                scores = model.predict_proba(data["x"])[:, 1].tolist()
                decisions = [
                    dict(event_id=eid, **decision)
                    for eid, decision in zip(
                        data["event_ids"], apply_operating_point(candidate["validation"], scores), strict=True
                    )
                ]
                audit = {
                    "role": "exposed old test; development audit only; not acceptance",
                    "candidate_id": candidate_id,
                    "selected_by_validation": candidate_id == selected,
                    "threshold": candidate["validation"]["threshold"],
                    "metrics": classification_metrics(data["labels"], decisions),
                    "supplemental": supplemental_metrics(
                        [audit_events[eid] for eid in data["event_ids"]],
                        [audit_truth[eid] for eid in data["event_ids"]],
                        decisions,
                    ),
                }
                prediction_path = output / candidate_id / "development-audit-predictions.jsonl"
                write_jsonl(prediction_path, decisions)
                audit["predictions_sha256"] = digest(prediction_path)
                records["development_audits"].append(audit)
                if candidate_id == selected:
                    records["development_audit"] = audit
        write_json(output / "result.json", records)
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--verify", str(output)],
            capture_output=True,
            text=True,
            check=True,
            timeout=600,
        )
        records["reload_verification"] = json.loads(completed.stdout)
        if source_hashes() != sources:
            raise ValueError("source files changed during development comparison")
        for dataset in provenance:
            folder = Path(dataset["directory"])
            if digest(folder / "manifest.json") != dataset["manifest_sha256"] or any(
                digest(folder / name) != expected for name, expected in dataset["content_sha256"].items()
            ):
                raise ValueError("development data changed during comparison")
        records.update(
            status="succeeded",
            seconds=time.perf_counter() - started,
            frozen_sha256=frozen_hash,
            selection_sha256=digest(output / "selection.json"),
        )
        write_json(output / "result.json", records)
        return records
    except Exception as error:
        records.update(
            status="failed", error_type=type(error).__name__, error=str(error), seconds=time.perf_counter() - started
        )
        write_json(output / "result.json", records)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        print(json.dumps(verify_run(args.verify.resolve())), flush=True)
    else:
        result = run(args.output)
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "selected_candidate": result["selected_candidate"],
                    "development_audit": result["development_audit"],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
