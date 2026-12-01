"""Preregistered synthetic access-observation development experiment."""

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
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer
from threadpoolctl import threadpool_limits

from safeflow.evaluation import classification_metrics, temporal_split
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from safeflow.network_features import NETWORK_FEATURE_NAMES, NETWORK_FEATURE_VERSION, network_feature_rows
from safeflow.observation_projection import (
    OBSERVATION_FEATURE_NAMES,
    OBSERVATION_FEATURE_VERSION,
    observation_feature_rows,
)
from safeflow.quality_metrics import supplemental_metrics
from safeflow.research_selection import apply_operating_point, choose_operating_point
from safeflow.telemetry import KINDS
from scripts.phase2.network_development import labelled_partition, read_json, select_candidate

PROTOCOL = ROOT / "configs/phase2/access-development-v1.json"
FEATURE_SETS = {NETWORK_FEATURE_VERSION: NETWORK_FEATURE_NAMES, OBSERVATION_FEATURE_VERSION: OBSERVATION_FEATURE_NAMES}
SOURCES = [
    Path(__file__).resolve(),
    ROOT / "scripts/phase2/network_development.py",
    *[
        ROOT / "safeflow" / name
        for name in (
            "access_generator.py",
            "generator.py",
            "contracts.py",
            "features.py",
            "context_features.py",
            "network_features.py",
            "observation_projection.py",
            "telemetry.py",
            "evaluation.py",
            "quality_metrics.py",
            "experiment.py",
            "research_selection.py",
            "replay.py",
        )
    ],
]


def source_hashes():
    return {str(path.relative_to(ROOT)): digest(path) for path in SOURCES}


def estimator_parameters():
    return HistGradientBoostingClassifier(
        max_iter=250,
        learning_rate=0.05,
        max_leaf_nodes=15,
        l2_regularization=1,
        random_state=42,
        early_stopping=False,
        class_weight=None,
    ).get_params(deep=False)


def build_pipeline(parameters):
    # Persist an importable function path even when this file executes as __main__.
    from scripts.phase2.access_development import ObservedTrainingColumns as stable_columns
    from scripts.phase2.access_development import as_float_matrix as stable_transform

    return Pipeline(
        [
            ("numeric", FunctionTransformer(stable_transform, validate=False)),
            ("observed_columns", stable_columns()),
            ("classifier", HistGradientBoostingClassifier(**parameters)),
        ]
    )


def as_float_matrix(rows):
    """Fixed column-preserving conversion; None becomes NaN, with no fitted imputation."""
    return np.asarray(rows, dtype=np.float64)


class ObservedTrainingColumns(TransformerMixin, BaseEstimator):
    """Persist train-only availability; never fill values or learn from held-out rows."""

    def fit(self, x, y=None):
        matrix = as_float_matrix(x)
        if matrix.ndim != 2 or not len(matrix):
            raise ValueError("a nonempty two-dimensional training matrix is required")
        self.n_features_in_ = matrix.shape[1]
        self.retained_indices_ = np.flatnonzero(~np.isnan(matrix).all(axis=0)).tolist()
        if not self.retained_indices_:
            raise ValueError("at least one observed training column is required")
        return self

    def transform(self, x):
        matrix = as_float_matrix(x)
        if matrix.ndim != 2 or matrix.shape[1] != self.n_features_in_:
            raise ValueError("input columns must match the fitted original feature schema")
        return matrix[:, self.retained_indices_]


def case_temporal_split(events, truth, event_case_ids):
    """Use private case IDs only for splitting, including legitimate case groups."""
    ids = {event["event_id"] for event in events}
    if set(event_case_ids) != ids or any(not value for value in event_case_ids.values()):
        raise ValueError("every event requires exactly one nonempty case ID")
    split_truth = [{**target, "episode_id": event_case_ids[target["event_id"]]} for target in truth]
    result = temporal_split(events, split_truth)
    result["purge_unit"] = "all private case IDs, including legitimate cases"
    for excluded in result["excluded"]:
        excluded["reason"] = "case_crosses_time_boundary"
    result["history"] = "all prior observed attempts, including purged cases; no labels; no extra payment warm-up"
    return result


def projected_availability(rows, truth):
    """Audit causal projected missingness; labels never enter the feature computation."""
    summary = {
        kind: {label: {"rows": 0, "known": 0, "unknown": 0} for label in ("fraud", "legitimate")} for kind in KINDS
    }
    for row, target in zip(rows, truth, strict=True):
        if row["event_id"] != target["event_id"] or type(target["is_fraud"]) is not bool:
            raise ValueError("aligned projected rows and strict audit labels required")
        label = "fraud" if target["is_fraud"] else "legitimate"
        for kind in KINDS:
            unknown = row[f"seconds_since_{kind}"] is None
            if row[f"{kind}_unknown"] != float(unknown):
                raise ValueError("projected missingness indicator does not match its value")
            counts = summary[kind][label]
            counts["rows"] += 1
            counts["unknown" if unknown else "known"] += 1
    return summary


def save_candidate(directory, model, config, choice, matrix, scores, frozen_hash, environment):
    directory.mkdir()
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "controls.npz", x=as_float_matrix(matrix), scores=np.asarray(scores))
    manifest = {
        "artifact_version": "access-development.v1",
        **config,
        "validation": choice,
        "preprocessing": "fixed None to NaN, then train-only all-NaN column exclusion; no fitted value imputation",
        "retained_indices": model.named_steps["observed_columns"].retained_indices_,
        "retained_feature_names": [
            config["feature_names"][index] for index in model.named_steps["observed_columns"].retained_indices_
        ],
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
    """Load only this experiment's trusted local artifacts; hashes are not authentication."""
    from scripts.phase2.access_development import ObservedTrainingColumns as stable_columns
    from scripts.phase2.access_development import as_float_matrix as stable_transform

    manifest = read_json(directory / "manifest.json")
    if manifest["artifact_version"] != "access-development.v1" or manifest["versions"] != runtime_context()["versions"]:
        raise ValueError("incompatible artifact/runtime")
    if manifest["source_sha256"] != source_hashes():
        raise ValueError("artifact source mismatch")
    if manifest["feature_names"] != list(FEATURE_SETS.get(manifest["feature_version"], ())):
        raise ValueError("artifact feature schema mismatch")
    if digest(directory.parent / "frozen.json") != manifest["frozen_sha256"]:
        raise ValueError("frozen configuration checksum mismatch")
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != manifest["pipeline_sha256"] or (
        digest(directory / "controls.npz") != manifest["controls_sha256"]
    ):
        raise ValueError("artifact checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    if not isinstance(model, Pipeline) or list(model.named_steps) != ["numeric", "observed_columns", "classifier"]:
        raise ValueError("unexpected saved pipeline")
    transform, estimator = model.named_steps["numeric"], model.named_steps["classifier"]
    columns = model.named_steps["observed_columns"]
    if (
        not isinstance(columns, stable_columns)
        or columns.n_features_in_ != len(manifest["feature_names"])
        or (
            columns.retained_indices_ != manifest["retained_indices"]
            or [manifest["feature_names"][i] for i in columns.retained_indices_] != manifest["retained_feature_names"]
        )
    ):
        raise ValueError("saved training availability mask/schema mismatch")
    if not isinstance(transform, FunctionTransformer) or transform.func is not stable_transform or transform.validate:
        raise ValueError("unexpected saved preprocessing")
    if not isinstance(estimator, HistGradientBoostingClassifier) or (
        estimator.get_params(deep=False) != manifest["parameters"]
        or estimator.n_features_in_ != len(manifest["retained_feature_names"])
    ):
        raise ValueError("saved estimator configuration/schema mismatch")
    with np.load(directory / "controls.npz", allow_pickle=False) as controls:
        restored = model.predict_proba(controls["x"])[:, 1]
        np.testing.assert_allclose(restored, controls["scores"], atol=1e-12, rtol=0)
        return {
            "verified": True,
            "candidate_id": manifest["candidate_id"],
            "rows": len(restored),
            "max_abs_error": float(np.max(np.abs(restored - controls["scores"]))),
        }


def verify_run(output):
    records = read_json(output / "result.json")
    verifications = []
    with threadpool_limits(limits=1):
        for record in records["candidates"]:
            folder = output / record["artifact"]["directory"]
            if digest(folder / "manifest.json") != record["artifact"]["manifest_sha256"]:
                raise ValueError("candidate manifest checksum mismatch")
            verifications.append(verify_candidate(folder))
    return {"verified": True, "fresh_process": True, "candidates": verifications}


def audit_candidate(record, data, context, output):
    """Audit a frozen operating point; private mechanisms are used only here."""
    model = joblib.load(output / record["candidate_id"] / "pipeline.joblib")
    scores = model.predict_proba(data["x"])[:, 1].tolist()
    decisions = [
        dict(event_id=eid, **decision)
        for eid, decision in zip(data["event_ids"], apply_operating_point(record["validation"], scores), strict=True)
    ]

    def summarize(indices):
        ids = [data["event_ids"][i] for i in indices]
        chosen = [decisions[i] for i in indices]
        return {
            "metrics": classification_metrics([data["labels"][i] for i in indices], chosen),
            "supplemental": supplemental_metrics(
                [context["events"][eid] for eid in ids], [context["truth"][eid] for eid in ids], chosen
            ),
        }

    result = {
        "candidate_id": record["candidate_id"],
        "cell_id": record["cell_id"],
        "role": "fresh synthetic DEVELOPMENT audit, not independent final acceptance",
        **summarize(range(len(decisions))),
    }
    result["by_seed"] = {
        str(seed): summarize([i for i, eid in enumerate(data["event_ids"]) if context["seeds"][eid] == seed])
        for seed in sorted(set(context["seeds"].values()))
    }
    result["by_workflow_route"] = {
        route: summarize([i for i, eid in enumerate(data["event_ids"]) if context["routes"][eid] == route])
        for route in sorted({context["routes"][eid] for eid in data["event_ids"]})
    }
    path = output / record["candidate_id"] / "development-predictions.jsonl"
    write_jsonl(path, decisions)
    result["predictions_sha256"] = digest(path)
    return result


def fit_and_audit(cells, output, frozen_hash, environment, records):
    with threadpool_limits(limits=1):
        for cell_id, cell in cells.items():
            for version, names in FEATURE_SETS.items():
                config = {
                    "candidate_id": f"{cell_id}-{version}",
                    "cell_id": cell_id,
                    "feature_version": version,
                    "feature_names": list(names),
                    "parameters": estimator_parameters(),
                }
                data = cell["parts"][version]
                model = build_pipeline(config["parameters"])
                model.fit(data["train"]["x"], data["train"]["labels"])
                scores = model.predict_proba(data["validation"]["x"])[:, 1].tolist()
                choice = choose_operating_point(data["validation"]["labels"], scores, max_fpr=0.005, min_precision=0.5)
                folder = output / config["candidate_id"]
                artifact = save_candidate(
                    folder, model, config, choice, data["validation"]["x"], scores, frozen_hash, environment
                )
                prediction_path = folder / "validation-predictions.jsonl"
                write_jsonl(
                    prediction_path,
                    [
                        dict(event_id=eid, **decision)
                        for eid, decision in zip(
                            data["validation"]["event_ids"], apply_operating_point(choice, scores), strict=True
                        )
                    ],
                )
                records["candidates"].append(
                    {
                        **config,
                        "validation": choice,
                        "artifact": artifact,
                        "validation_predictions_sha256": digest(prediction_path),
                    }
                )
                write_json(output / "result.json", records)
                print(json.dumps({"candidate": config["candidate_id"], "validation": choice}), flush=True)
        records["selections"] = {
            cell_id: select_candidate([r for r in records["candidates"] if r["cell_id"] == cell_id])
            for cell_id in cells
        }
        write_json(
            output / "selection.json",
            {
                "basis": "validation only within each route/availability cell",
                "frozen_sha256": frozen_hash,
                "selections": records["selections"],
            },
        )
        for record in records["candidates"]:
            cell = cells[record["cell_id"]]
            audit = audit_candidate(record, cell["parts"][record["feature_version"]]["test"], cell["context"], output)
            audit["selected_by_validation"] = record["candidate_id"] == records["selections"][record["cell_id"]]
            records["development_audits"].append(audit)
            write_json(output / "result.json", records)
    return records


def expanded_configs(protocol):
    """Validate the checked-in preregistration before creating any world."""
    from safeflow.access_generator import AccessGeneratorConfig

    if protocol["protocol_version"] != "access-development.v1" or protocol["seeds"] != [81001, 81002, 81003]:
        raise ValueError("only preregistered development seeds are permitted")
    if protocol["route_modes"] != ["illustrative", "overlap"] or protocol["availability_modes"] != [
        "complete",
        "delayed",
        "none",
    ]:
        raise ValueError("unexpected comparison conditions")
    if protocol["features"] != list(FEATURE_SETS) or protocol["numerical_threads"] != 1:
        raise ValueError("unexpected feature schema or thread budget")
    if protocol["validation_constraints"] != {"max_fpr": 0.005, "min_precision": 0.5}:
        raise ValueError("unexpected validation controls")
    parameters = estimator_parameters()
    if protocol["model"].get("estimator") != "HistGradientBoostingClassifier" or any(
        parameters.get(key) != value for key, value in protocol["model"].items() if key != "estimator"
    ):
        raise ValueError("preregistered estimator differs from executable settings")
    return [
        AccessGeneratorConfig(**protocol["generator"], seed=seed, route_mode=route, availability=availability)
        for route in protocol["route_modes"]
        for availability in protocol["availability_modes"]
        for seed in protocol["seeds"]
    ]


def prepare_cells(configs, output):
    from safeflow.access_generator import generate_access

    cells, snapshots, paired = {}, [], {}
    datasets = output / "datasets"
    datasets.mkdir()
    for config in configs:
        dataset = generate_access(config)
        cell_id = f"{config.route_mode}-{config.availability}"
        cell = cells.setdefault(
            cell_id,
            {
                "parts": {
                    version: {
                        part: {"x": [], "labels": [], "event_ids": [], "omitted_missing_labels": []}
                        for part in ("train", "validation", "test")
                    }
                    for version in FEATURE_SETS
                },
                "context": {"events": {}, "truth": {}, "seeds": {}, "routes": {}},
            },
        )
        directory = datasets / f"{cell_id}-seed{config.seed}"
        directory.mkdir()
        event_rows = [event.model_dump(mode="json") for event in dataset.events]
        truth_rows = [target.model_dump(mode="json") for target in dataset.truth]
        ids = [row["event_id"] for row in event_rows]
        if len(ids) != config.n or len(set(ids)) != len(ids) or set(ids).intersection(cell["context"]["events"]):
            raise ValueError("each development seed needs its declared unique disjoint event IDs")
        if [row["event_id"] for row in truth_rows] != ids:
            raise ValueError("truth and events must align")
        split = case_temporal_split(event_rows, truth_rows, dataset.event_case_ids)
        plans = [plan.model_dump(mode="json") for plan in dataset.case_plans]
        for name, rows in {
            "events.jsonl": event_rows,
            "truth.jsonl": truth_rows,
            "clean-events.jsonl": [event.model_dump(mode="json") for event in dataset.clean_events],
            "observations.jsonl": [value.model_dump(mode="json") for value in dataset.observations],
            "clean-observations.jsonl": [value.model_dump(mode="json") for value in dataset.clean_observations],
            "case-plans.jsonl": plans,
            "mechanism-traces.jsonl": dataset.mechanism_traces,
            "observation-changes.jsonl": dataset.observation_changes,
        }.items():
            write_jsonl(directory / name, rows)
        for name, value in {
            "world.json": dataset.world,
            "case-ids.json": dataset.event_case_ids,
            "split.json": split,
            "config.json": config.model_dump(mode="json"),
        }.items():
            write_json(directory / name, value)
        matrices = {
            NETWORK_FEATURE_VERSION: network_feature_rows(dataset.events, config.timezone_offset_minutes),
            OBSERVATION_FEATURE_VERSION: observation_feature_rows(
                dataset.events, dataset.observations, config.timezone_offset_minutes
            ),
        }
        truth_by_id = dict(zip(ids, truth_rows, strict=True))
        projected_by_id = {
            eid: dict(event_id=eid, **row) for eid, row in zip(ids, matrices[OBSERVATION_FEATURE_VERSION], strict=True)
        }
        availability = {
            part: projected_availability(
                [projected_by_id[eid] for eid in selected], [truth_by_id[eid] for eid in selected]
            )
            for part, selected in {"all": ids, **split["parts"]}.items()
        }
        write_json(directory / "projected-availability.json", availability)
        for version, names in FEATURE_SETS.items():
            rows = matrices[version]
            write_jsonl(
                directory / f"{version}.jsonl", [dict(event_id=eid, **row) for eid, row in zip(ids, rows, strict=True)]
            )
            features = dict(zip(ids, rows, strict=True))
            for part in ("train", "validation", "test"):
                selected = split["parts"][part]
                prepared = (
                    labelled_partition(selected, features, truth_by_id, names)
                    if part != "test"
                    else {
                        "event_ids": selected,
                        "x": [[features[eid][name] for name in names] for eid in selected],
                        "labels": [truth_by_id[eid]["is_fraud"] for eid in selected],
                        "omitted_missing_labels": [],
                    }
                )
                if set(prepared["labels"]) != {False, True}:
                    raise ValueError("both observed classes required in every development seed partition")
                for key, value in prepared.items():
                    cell["parts"][version][part][key].extend(value)
        routes = {plan["public"]["case_id"]: plan["public"]["route"] for plan in plans}
        for event, target in zip(dataset.events, dataset.truth, strict=True):
            eid = str(event.event_id)
            cell["context"]["events"][eid] = event
            cell["context"]["truth"][eid] = target
            cell["context"]["seeds"][eid] = config.seed
            cell["context"]["routes"][eid] = routes[dataset.event_case_ids[eid]]
        hashes = {path.name: digest(path) for path in directory.iterdir()}
        invariant_files = (
            "events.jsonl",
            "truth.jsonl",
            "clean-events.jsonl",
            "clean-observations.jsonl",
            "case-plans.jsonl",
            "case-ids.json",
            "world.json",
            "split.json",
            f"{NETWORK_FEATURE_VERSION}.jsonl",
        )
        fingerprint = {name: hashes[name] for name in invariant_files}
        pair_key = (config.route_mode, config.seed)
        if pair_key in paired and paired[pair_key] != fingerprint:
            raise ValueError("availability altered latent world, payments, truth, cases, split or v4 features")
        paired[pair_key] = fingerprint
        snapshot = {
            "directory": str(directory.relative_to(output)),
            "config": config.model_dump(mode="json"),
            "content_sha256": hashes,
            "counts": {
                "events": len(ids),
                "observations": len(dataset.observations),
                "cases": len(plans),
                "partitions": {part: len(values) for part, values in split["parts"].items()},
                "excluded": len(split["excluded"]),
            },
            "availability_pairing_verified": True,
            "projected_availability": availability,
        }
        snapshots.append(snapshot)
        write_json(output / "dataset-progress.json", snapshots)
        print(json.dumps({"dataset": directory.name, "counts": snapshot["counts"]}), flush=True)
    return cells, snapshots


def run(output, protocol_path=PROTOCOL):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    records = {
        "status": "running",
        "purpose": "conditional synthetic development; not final acceptance",
        "candidates": [],
        "selections": {},
        "development_audits": [],
    }
    write_json(output / "result.json", records)
    try:
        protocol_bytes = Path(protocol_path).read_bytes()
        protocol = json.loads(protocol_bytes)
        configs = expanded_configs(protocol)
        sources, environment = source_hashes(), runtime_context()
        (output / "protocol.json").write_bytes(protocol_bytes)
        write_json(
            output / "requested-config.json",
            {
                "protocol_sha256": digest(output / "protocol.json"),
                "source_sha256": sources,
                "expanded_generator_configs": [config.model_dump(mode="json") for config in configs],
                "parameters": estimator_parameters(),
                "feature_schemas": FEATURE_SETS,
                "environment": environment,
            },
        )
        cells, snapshots = prepare_cells(configs, output)
        frozen = {
            "requested_config_sha256": digest(output / "requested-config.json"),
            "source_sha256": sources,
            "environment": environment,
            "datasets": snapshots,
            "partitions": {
                cell_id: {
                    version: {
                        part: {key: value for key, value in data.items() if key != "x"} for part, data in parts.items()
                    }
                    for version, parts in cell["parts"].items()
                }
                for cell_id, cell in cells.items()
            },
        }
        write_json(output / "frozen.json", frozen)
        frozen_hash = digest(output / "frozen.json")
        fit_and_audit(cells, output, frozen_hash, environment, records)
        write_json(output / "result.json", records)
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--verify", str(output)],
            capture_output=True,
            text=True,
            check=True,
            timeout=600,
        )
        records["reload_verification"] = json.loads(completed.stdout)
        if source_hashes() != sources or Path(protocol_path).read_bytes() != protocol_bytes:
            raise ValueError("source or preregistration changed during experiment")
        for snapshot in snapshots:
            if any(
                digest(output / snapshot["directory"] / name) != value
                for name, value in snapshot["content_sha256"].items()
            ):
                raise ValueError("saved development dataset changed during experiment")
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
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    args = parser.parse_args()
    if args.verify:
        print(json.dumps(verify_run(args.verify.resolve())), flush=True)
    else:
        result = run(args.output, args.protocol)
        print(json.dumps({"status": result["status"], "selections": result["selections"]}), flush=True)


if __name__ == "__main__":
    main()
