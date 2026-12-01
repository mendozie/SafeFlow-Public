"""Fitting, frozen audit and trusted local reload for preregistered H3."""

# ruff: noqa: E402 - direct CLI execution needs the repository root.
import argparse
import hashlib
import io
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import joblib
import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer
from threadpoolctl import threadpool_limits

from safeflow.auth_features import AUTH_FEATURE_NAMES, AUTH_FEATURE_VERSION
from safeflow.evaluation import classification_metrics
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from safeflow.network_features import NETWORK_FEATURE_NAMES
from safeflow.quality_metrics import supplemental_metrics
from safeflow.research_selection import apply_operating_point, choose_grouped_operating_point, evaluate_acceptance
from scripts.phase2.access_development import ObservedTrainingColumns, as_float_matrix

CONDITIONS = ("capability", "access_overlap")
PREVALENCES = ("0.01", "0.05")
SEEDS = (83001, 83002, 83003)


def candidate_configs():
    return [
        {
            "candidate_id": f"{condition}-{representation}-{estimator}",
            "condition": condition,
            "representation": representation,
            "feature_version": AUTH_FEATURE_VERSION,
            "estimator": estimator,
        }
        for condition in CONDITIONS
        for representation in ("fullauth", "networkonly")
        for estimator in ("hgb", "rf")
    ]


class AuthColumns(TransformerMixin, BaseEstimator):
    """Fixed H3 representation; accepts the complete portable authentication schema."""

    def __init__(self, representation="fullauth"):
        self.representation = representation

    def fit(self, x, y=None):
        if self.representation not in ("fullauth", "networkonly"):
            raise ValueError("unknown H3 representation")
        self.n_features_in_ = 61
        self.indices_ = [
            i
            for i, name in enumerate(AUTH_FEATURE_NAMES)
            if self.representation == "fullauth" or name in NETWORK_FEATURE_NAMES
        ]
        self.transform(x)
        return self

    def transform(self, x):
        matrix = as_float_matrix(x)
        if matrix.ndim != 2 or matrix.shape[1] != 61:
            raise ValueError("complete 61-column authentication schema required")
        return matrix[:, self.indices_]


def select_candidates(records):
    """Choose one feasible candidate per condition using exact worst-group ratios."""
    selected, keys = {}, {}
    for ordinal, record in enumerate(records):
        condition = record["condition"]
        selected.setdefault(condition, None)
        choice = record["validation"]
        if not choice["feasible"]:
            continue
        recalls, fprs = [], []
        for metrics in choice["by_group"].values():
            (tn, fp), (fn, tp) = metrics["confusion_matrix"]
            recalls.append(Fraction(tp, tp + fn))
            fprs.append(Fraction(fp, fp + tn))
        key = (min(recalls), -max(fprs), choice["threshold"], -ordinal)
        if condition not in keys or key > keys[condition]:
            keys[condition], selected[condition] = key, record["candidate_id"]
    return selected


def build_pipeline(estimator, representation="fullauth"):
    classifier = (
        HistGradientBoostingClassifier(
            max_iter=250,
            max_leaf_nodes=15,
            learning_rate=0.05,
            l2_regularization=1,
            early_stopping=False,
            class_weight=None,
            random_state=42,
        )
        if estimator == "hgb"
        else RandomForestClassifier(
            n_estimators=100, max_depth=8, min_samples_leaf=5, n_jobs=1, random_state=42, class_weight=None
        )
    )
    if estimator not in ("hgb", "rf"):
        raise ValueError("unknown preregistered estimator")
    return Pipeline(
        [
            ("numeric", FunctionTransformer(as_float_matrix, validate=False)),
            ("representation", AuthColumns(representation)),
            ("observed_columns", ObservedTrainingColumns()),
            ("classifier", classifier),
        ]
    )


def source_hashes():
    paths = (
        "scripts/phase2/auth_training.py",
        "scripts/phase2/access_development.py",
        "safeflow/research_selection.py",
        "safeflow/evaluation.py",
        "safeflow/quality_metrics.py",
        "safeflow/observation_projection.py",
        "safeflow/auth_features.py",
        "safeflow/auth_contracts.py",
        "scripts/phase2/order_development.py",
    )
    return {path: digest(ROOT / path) for path in paths}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_candidate(directory, model, config, choice, names, matrix, scores):
    directory.mkdir(parents=True)
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "controls.npz", x=matrix, scores=scores)
    manifest = {
        "artifact_version": "auth-development.v1",
        **config,
        "feature_names": list(names),
        "schema_sha256": hashlib.sha256(json.dumps(list(names), separators=(",", ":")).encode()).hexdigest(),
        "validation": choice,
        "parameters": model.named_steps["classifier"].get_params(deep=False),
        "retained_indices": model.named_steps["observed_columns"].retained_indices_,
        "representation_indices": model.named_steps["representation"].indices_,
        "versions": runtime_context()["versions"],
        "source_sha256": source_hashes(),
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "controls.npz"),
        "preprocessing": "float64; train-only all-NaN column exclusion; no value imputation",
    }
    frozen = directory.parents[1] / "frozen.json"
    if frozen.exists():
        manifest["frozen_sha256"] = digest(frozen)
    write_json(directory / "manifest.json", manifest)
    return {
        "directory": directory.relative_to(directory.parents[1]).as_posix(),
        "manifest_sha256": digest(directory / "manifest.json"),
    }


def verify_candidate(directory, expected_manifest_sha256):
    """Verify trusted local bytes before deserialization, then frozen score parity."""
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("manifest checksum mismatch")
    manifest = read_json(directory / "manifest.json")
    if manifest["artifact_version"] != "auth-development.v1" or manifest["versions"] != runtime_context()["versions"]:
        raise ValueError("incompatible artifact/runtime")
    if manifest["source_sha256"] != source_hashes():
        raise ValueError("artifact source mismatch")
    schema_hash = hashlib.sha256(json.dumps(manifest["feature_names"], separators=(",", ":")).encode()).hexdigest()
    if schema_hash != manifest["schema_sha256"]:
        raise ValueError("feature schema checksum mismatch")
    if "frozen_sha256" in manifest and digest(directory.parents[1] / "frozen.json") != manifest["frozen_sha256"]:
        raise ValueError("frozen configuration checksum mismatch")
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != manifest["pipeline_sha256"]:
        raise ValueError("pipeline checksum mismatch")
    if digest(directory / "controls.npz") != manifest["controls_sha256"]:
        raise ValueError("controls checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    if not isinstance(model, Pipeline) or list(model.named_steps) != [
        "numeric",
        "representation",
        "observed_columns",
        "classifier",
    ]:
        raise ValueError("unexpected pipeline")
    numeric, columns, classifier = (model.named_steps[n] for n in ("numeric", "observed_columns", "classifier"))
    expected = build_pipeline(manifest["estimator"]).named_steps["classifier"]
    representation = model.named_steps["representation"]
    expected_indices = AuthColumns(manifest["representation"]).fit(np.zeros((1, 61))).indices_
    if (
        not isinstance(numeric, FunctionTransformer)
        or numeric.func is not as_float_matrix
        or numeric.validate
        or not isinstance(columns, ObservedTrainingColumns)
        or columns.retained_indices_ != manifest["retained_indices"]
        or columns.n_features_in_ != len(expected_indices)
        or not isinstance(representation, AuthColumns)
        or representation.representation != manifest["representation"]
        or representation.indices_ != expected_indices
        or representation.indices_ != manifest["representation_indices"]
        or manifest["feature_names"] != list(AUTH_FEATURE_NAMES)
        or type(classifier) is not type(expected)
        or classifier.get_params(deep=False) != manifest["parameters"]
        or classifier.get_params(deep=False) != expected.get_params(deep=False)
    ):
        raise ValueError("saved pipeline contract differs")
    with np.load(directory / "controls.npz", allow_pickle=False) as controls:
        restored = model.predict_proba(controls["x"])[:, 1]
        np.testing.assert_allclose(restored, controls["scores"], atol=1e-12, rtol=0)
        return {
            "candidate_id": manifest["candidate_id"],
            "verified": True,
            "rows": len(restored),
            "max_abs_error": float(np.max(np.abs(restored - controls["scores"]))),
        }


def load_part(output, records, part, width):
    """Load only one frozen part, preserving group and event identity outside X."""
    chunks, names = [], None
    for record in records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output.resolve()):
            raise ValueError("dataset must be inside experiment output")
        schema = read_json(directory / "schema.json")["feature_names"]
        if names is not None and names != schema[:width]:
            raise ValueError("dataset schemas differ")
        names = schema[:width]
        if schema != list(AUTH_FEATURE_NAMES) or len(names) != width:
            raise ValueError("expected frozen 61-column authentication schema")
        with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
            mask = saved["part"] == part
            chunk = {key: saved[key][mask] for key in ("observed_labels", "event_ids", "case_ids")}
            chunk["labels"] = saved["is_fraud"][mask]
            chunk["x"] = saved["X"][mask, :width]
        if not len(chunk["x"]) or set(chunk["observed_labels"].tolist()) != {0, 1}:
            raise ValueError("nonempty part with both observed label classes required")
        chunk["group"] = f"{record['prevalence']}:{record['seed']}"
        chunk["record"] = record
        chunks.append(chunk)
    if not chunks:
        raise ValueError("no matching dataset parts")
    return chunks, names


def fit_validation(output, config, records):
    width = 61
    training = records
    train, names = load_part(output, training, "train", width)
    model = build_pipeline(config["estimator"], config["representation"])
    model.fit(np.concatenate([c["x"] for c in train]), np.concatenate([c["observed_labels"] for c in train]))
    del train
    validation, _ = load_part(output, records, "validation", width)
    matrix = np.concatenate([c["x"] for c in validation])
    scores = model.predict_proba(matrix)[:, 1]
    labels = np.concatenate([c["observed_labels"] for c in validation]).tolist()
    groups = [c["group"] for c in validation for _ in c["x"]]
    choice = choose_grouped_operating_point(labels, scores.tolist(), groups)
    directory = output / "candidates" / config["candidate_id"]
    inputs = {
        record["dataset_id"]: record.get("file_hashes")
        or {name: digest(output / record["path"] / name) for name in ("matrix.npz", "schema.json")}
        for record in records
    }
    artifact = save_candidate(directory, model, {**config, "input_sha256": inputs}, choice, names, matrix, scores)
    ids = np.concatenate([c["event_ids"] for c in validation]).tolist()
    write_jsonl(
        directory / "validation-predictions.jsonl",
        [
            dict(event_id=eid, group=group, **decision)
            for eid, group, decision in zip(ids, groups, apply_operating_point(choice, scores.tolist()), strict=True)
        ],
    )
    return {**config, "validation": choice, "artifact": artifact}


def auth_method_metrics(labels, decisions, case_ids, traces):
    """Summarize observed authentication methods without putting traces into model input."""
    methods = {trace["case_id"]: trace["access_method"] for trace in traces}
    if len(methods) != len(traces) or any(
        method not in ("session", "credential", "recovery") for method in methods.values()
    ):
        raise ValueError("one valid observed authentication method per case required")
    if len(labels) != len(decisions) or len(labels) != len(case_ids) or any(case not in methods for case in case_ids):
        raise ValueError("aligned labels, decisions and traced cases required")

    def summarize(indices):
        return classification_metrics([labels[i] for i in indices], [decisions[i] for i in indices])

    return {
        "by_auth_method": {
            method: summarize([i for i, case in enumerate(case_ids) if methods[case] == method])
            for method in ("session", "credential", "recovery")
        },
        "lawful_recovery": summarize(
            [i for i, case in enumerate(case_ids) if not labels[i] and methods[case] == "recovery"]
        ),
    }


def audit_candidate(output, candidate, records, uncertainty, stage="development"):
    directory = output / candidate["artifact"]["directory"]
    verify_candidate(directory, candidate["artifact"]["manifest_sha256"])
    model_bytes = (directory / "pipeline.joblib").read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != read_json(directory / "manifest.json")["pipeline_sha256"]:
        raise ValueError("pipeline checksum mismatch")
    model = joblib.load(io.BytesIO(model_bytes))
    width = 61
    chunks, _ = load_part(output, records, "test", width)
    grouped, all_labels, all_decisions, errors = {}, [], [], []
    for chunk in chunks:
        scores = model.predict_proba(chunk["x"])[:, 1].tolist()
        decisions = [
            dict(event_id=eid, group=chunk["group"], **d)
            for eid, d in zip(
                chunk["event_ids"].tolist(), apply_operating_point(candidate["validation"], scores), strict=True
            )
        ]
        source = output / chunk["record"]["path"]
        events = {
            r["event_id"]: r
            for r in map(json.loads, (source / "events.jsonl").read_text(encoding="utf-8").splitlines())
        }
        truth = {
            r["event_id"]: r for r in map(json.loads, (source / "truth.jsonl").read_text(encoding="utf-8").splitlines())
        }
        ids = chunk["event_ids"].tolist()
        labels = chunk["labels"].tolist()
        traces = [
            json.loads(line) for line in (source / "recipient-traces.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        case_roles = {row["case_id"]: row["analogous_kind"] for row in traces}
        cases = chunk["case_ids"].tolist()
        auth_traces = [
            json.loads(line) for line in (source / "auth-traces.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        if any(case not in case_roles for case in cases):
            raise ValueError("every scored case requires recipient mechanism trace")
        roles = [case_roles[case] for case in cases]
        first_seen = chunk["x"][:, AUTH_FEATURE_NAMES.index("recipient_observed_before")] == 0

        def subset_metrics(indices):
            return classification_metrics([labels[i] for i in indices], [decisions[i] for i in indices])

        grouped[chunk["group"]] = {
            **auth_method_metrics(labels, decisions, cases, auth_traces),
            "metrics": classification_metrics(labels, decisions),
            "supplemental": supplemental_metrics([events[eid] for eid in ids], [truth[eid] for eid in ids], decisions),
            "uncertainty": uncertainty(
                chunk["case_ids"].tolist(), labels, [d["flagged"] for d in decisions], repeats=500
            ),
            "by_recipient_mechanism": {
                role: subset_metrics([i for i, value in enumerate(roles) if value == role])
                for role in sorted(set(roles))
            },
            "lawful_analogues": {
                role: subset_metrics([i for i, value in enumerate(roles) if value == role and not labels[i]])
                for role in sorted(set(roles))
            },
            "first_seen_recipient": subset_metrics(np.flatnonzero(first_seen).tolist()),
            "previously_seen_recipient": subset_metrics(np.flatnonzero(~first_seen).tolist()),
            "acceptance": evaluate_acceptance(labels, decisions),
        }
        errors.extend(
            dict(**d, is_fraud=bool(label), case_id=case)
            for d, label, case in zip(decisions, labels, chunk["case_ids"].tolist(), strict=True)
            if d["flagged"] != bool(label)
        )
        all_labels.extend(labels)
        all_decisions.extend(decisions)
    audit = {
        "candidate_id": candidate["candidate_id"],
        "role": "synthetic H3 " + stage + "; no banking activation",
        "metrics": classification_metrics(all_labels, all_decisions),
        "by_group": grouped,
    }
    audit_dir = output / ("audits" if stage == "development" else "final-audits")
    audit_dir.mkdir(exist_ok=True)
    path = audit_dir / (candidate["candidate_id"] + ".json")
    write_json(path, audit)
    write_jsonl(path.with_suffix(".predictions.jsonl"), all_decisions)
    write_jsonl(path.with_suffix(".errors.jsonl"), errors)
    return {
        "candidate_id": candidate["candidate_id"],
        "path": path.relative_to(output).as_posix(),
        "sha256": digest(path),
        "metrics": audit["metrics"],
        "by_group": grouped,
        "predictions_path": path.with_suffix(".predictions.jsonl").relative_to(output).as_posix(),
    }


def verify_run(output):
    records = read_json(output / "candidates.json")
    with threadpool_limits(limits=1):
        results = [
            verify_candidate(output / r["artifact"]["directory"], r["artifact"]["manifest_sha256"]) for r in records
        ]
    return {"verified": True, "fresh_process": True, "candidates": results}


def run_training(output: Path, dataset_records: list[dict]) -> dict:
    from scripts.phase2.order_development import case_uncertainty

    output = Path(output)
    expected_worlds = {(condition, rate, seed) for condition in CONDITIONS for rate in PREVALENCES for seed in SEEDS}
    actual_worlds = [(r["condition"], r["prevalence"], r["seed"]) for r in dataset_records]
    if len(actual_worlds) != len(expected_worlds) or set(actual_worlds) != expected_worlds:
        raise ValueError("exactly the twelve preregistered condition/prevalence/seed datasets required")
    for record in dataset_records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output.resolve()):
            raise ValueError("dataset must be inside experiment output")
        for name, expected_hash in record["file_hashes"].items():
            path = (directory / name).resolve()
            if path.parent != directory or digest(path) != expected_hash:
                raise ValueError("frozen dataset checksum mismatch")
    candidates = []
    with threadpool_limits(limits=1):
        for config in candidate_configs():
            records = [r for r in dataset_records if r["condition"] == config["condition"]]
            candidates.append(fit_validation(output, config, records))
            write_json(output / "candidates.json", candidates)
        selection = {
            "basis": "validation groups only; exact worst recall, worst FPR, threshold, fixed ordinal",
            "selected": select_candidates(candidates),
        }
        by_id = {record["candidate_id"]: record for record in candidates}
        selection["operating_points"] = {
            condition: (
                {
                    "candidate_id": candidate_id,
                    "threshold": by_id[candidate_id]["validation"]["threshold"],
                    "feasible": by_id[candidate_id]["validation"]["feasible"],
                    "manifest_sha256": by_id[candidate_id]["artifact"]["manifest_sha256"],
                }
                if candidate_id is not None
                else None
            )
            for condition, candidate_id in selection["selected"].items()
        }
        selection["candidates_sha256"] = digest(output / "candidates.json")
        write_json(output / "selection.json", selection)
        selection_hash = digest(output / "selection.json")
        audits = [
            audit_candidate(
                output,
                candidate,
                [r for r in dataset_records if r["condition"] == candidate["condition"]],
                case_uncertainty,
            )
            for candidate in candidates
        ]
    paired_differences = development_pair_diagnostics(output, dataset_records, candidates, audits)
    write_json(output / "development-paired-recall.json", paired_differences)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase2.auth_training", "--verify", str(output)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    verification = json.loads(process.stdout)
    write_json(output / "reload-verification.json", verification)
    if digest(output / "selection.json") != selection_hash:
        raise ValueError("frozen selection changed during test audit")
    summary = {
        "status": "completed",
        "role": "synthetic H3 development; not final acceptance",
        "fits": len(candidates),
        "selection": selection,
        "selection_sha256": selection_hash,
        "candidates": candidates,
        "audits": audits,
        "reload": verification,
        "paired_recall_differences": paired_differences,
    }
    write_json(output / "training-summary.json", summary)
    return summary


def paired_recall_uncertainty(case_ids, labels, full_flags, ablated_flags, repeats=500):
    """Paired whole-case bootstrap of full-authentication minus network-only recall."""
    counts = {}
    for case, label, full, ablated in zip(case_ids, labels, full_flags, ablated_flags, strict=True):
        row = counts.setdefault(case, [0, 0, 0])
        row[0] += int(label)
        row[1] += int(label and full)
        row[2] += int(label and ablated)
    if not counts:
        return {"difference": None, "interval": None, "clusters": 0, "valid_repeats": 0, "repeats": repeats}
    matrix = np.asarray(list(counts.values()), dtype=np.int64)
    total, full, ablated = matrix.sum(axis=0)
    rng = np.random.default_rng(6060)
    differences = []
    for start in range(0, repeats, 25):
        draws = rng.integers(len(matrix), size=(min(25, repeats - start), len(matrix)))
        denominator, first, second = matrix[draws].sum(axis=1).T
        valid = denominator > 0
        differences.extend(((first[valid] - second[valid]) / denominator[valid]).tolist())
    return {
        "difference": float((full - ablated) / total) if total else None,
        "interval": np.quantile(differences, [0.025, 0.975]).tolist() if differences else None,
        "clusters": len(matrix),
        "valid_repeats": len(differences),
        "repeats": repeats,
        "direction": "full authentication recall minus network-only recall",
        "limitation": "conditional paired case percentile bootstrap within one synthetic world",
    }


def pair_differences(output, dataset_records, pair, audits):
    """Compare already saved decisions; no fitting, prediction or selection."""
    audit_by_id = {audit["candidate_id"]: audit for audit in audits}
    predictions = {
        candidate["representation"]: {
            (row["group"], row["event_id"]): row["flagged"]
            for row in map(
                json.loads,
                (output / audit_by_id[candidate["candidate_id"]]["predictions_path"])
                .read_text(encoding="utf-8")
                .splitlines(),
            )
        }
        for candidate in pair
    }
    differences = {}
    chunks, _ = load_part(output, dataset_records, "test", 61)
    for chunk in chunks:
        truth_path = output / chunk["record"]["path"] / "truth.jsonl"
        truth = {row["event_id"]: row for row in map(json.loads, truth_path.read_text(encoding="utf-8").splitlines())}
        ids, cases, labels = chunk["event_ids"].tolist(), chunk["case_ids"].tolist(), chunk["labels"].tolist()
        flags = {
            representation: [mapping[chunk["group"], eid] for eid in ids]
            for representation, mapping in predictions.items()
        }
        differences[chunk["group"]] = {}
        for scenario in ("overall", "ato", "social_engineering"):
            targets = [
                bool(label and (scenario == "overall" or truth[eid]["scenario"] == scenario))
                for eid, label in zip(ids, labels, strict=True)
            ]
            differences[chunk["group"]][scenario] = paired_recall_uncertainty(
                cases,
                targets,
                flags["fullauth"],
                flags["networkonly"],
            )
    return differences


def development_pair_diagnostics(output, dataset_records, candidates, audits):
    """Attribute authentication signals for both model families on development test, including null selections."""
    result = {}
    for condition in CONDITIONS:
        result[condition] = {}
        records = [record for record in dataset_records if record["condition"] == condition]
        for estimator in ("hgb", "rf"):
            pair = [
                candidate
                for candidate in candidates
                if candidate["condition"] == condition and candidate["estimator"] == estimator
            ]
            if len(pair) != 2 or {candidate["representation"] for candidate in pair} != {"fullauth", "networkonly"}:
                raise ValueError(
                    "one full-auth and one network-only frozen candidate required per condition and estimator"
                )
            result[condition][estimator] = {
                "candidate_ids": {candidate["representation"]: candidate["candidate_id"] for candidate in pair},
                "by_group": pair_differences(output, records, pair, audits),
            }
    return result


def audit_selected_final(output: Path, dataset_records: list[dict], selection=None):
    """Audit the frozen primary winner and its paired representation; never retune."""
    from scripts.phase2.order_development import case_uncertainty

    output = Path(output)
    frozen = read_json(output / "selection.json")
    selection_hash = digest(output / "selection.json")
    if selection is not None and selection != frozen:
        raise ValueError("supplied selection differs from frozen selection")
    selected = frozen["selected"]["capability"]
    if selected is None:
        return {"status": "skipped_no_validation_candidate", "quality_gate": False, "final_worlds_scored": 0}
    if digest(output / "candidates.json") != frozen["candidates_sha256"]:
        raise ValueError("frozen candidate records checksum mismatch")
    candidates = read_json(output / "candidates.json")
    winner = next(c for c in candidates if c["candidate_id"] == selected)
    counterpart = next(
        c
        for c in candidates
        if c["condition"] == "capability"
        and c["estimator"] == winner["estimator"]
        and c["representation"] != winner["representation"]
    )
    point = frozen["operating_points"]["capability"]
    if (
        point["threshold"] != winner["validation"]["threshold"]
        or point["feasible"] != winner["validation"]["feasible"]
        or point["manifest_sha256"] != winner["artifact"]["manifest_sha256"]
    ):
        raise ValueError("frozen winner operating point differs")
    worlds = {(r["prevalence"], r["seed"]) for r in dataset_records}
    if (
        len(dataset_records) != 10
        or len(worlds) != 10
        or any(r["condition"] != "capability" for r in dataset_records)
        or {r["prevalence"] for r in dataset_records} != set(PREVALENCES)
        or any(sum(r["prevalence"] == rate for r in dataset_records) != 5 for rate in PREVALENCES)
        or worlds != {(rate, seed) for rate in PREVALENCES for seed in range(93001, 93006)}
    ):
        raise ValueError("ten final capability worlds, five at each prevalence, required")
    for record in dataset_records:
        directory = (output / record["path"]).resolve()
        if not directory.is_relative_to(output.resolve()):
            raise ValueError("final dataset must be inside experiment output")
        for name, expected in record["file_hashes"].items():
            path = (directory / name).resolve()
            if path.parent != directory or digest(path) != expected:
                raise ValueError("final dataset checksum mismatch")
        with np.load(directory / "matrix.npz", allow_pickle=False) as matrix:
            if int(np.sum(matrix["part"] == "test")) < 30000:
                raise ValueError("each final world requires at least 30000 scored attempts after history")
    with threadpool_limits(limits=1):
        audits = [
            audit_candidate(output, candidate, dataset_records, case_uncertainty, stage="final")
            for candidate in (winner, counterpart)
        ]
    differences = pair_differences(output, dataset_records, (winner, counterpart), audits)
    audit_by_id = {audit["candidate_id"]: audit for audit in audits}
    if digest(output / "selection.json") != selection_hash:
        raise ValueError("frozen selection changed during final audit")
    primary = audit_by_id[selected]
    summary = {
        "status": "completed",
        "selected_candidate": selected,
        "paired_candidate": counterpart["candidate_id"],
        "quality_gate": all(group["acceptance"]["passed"] for group in primary["by_group"].values()),
        "final_worlds_scored": len(dataset_records),
        "audits": audits,
        "paired_recall_differences": differences,
        "selection_sha256": selection_hash,
        "role": "synthetic H3 final test; unchanged per-world 60% recall / 0.5% FPR / 50% precision; no banking activation",
        "hypothesis_note": "paired authentication contribution diagnostics do not replace the three quality criteria",
    }
    write_json(output / "final-summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, required=True)
    args = parser.parse_args()
    from scripts.phase2.auth_training import verify_run as stable_verify_run

    print(json.dumps(stable_verify_run(args.verify), allow_nan=False))
