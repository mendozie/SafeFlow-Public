"""Separate, fixed ULB card benchmark; never SafeFlow acceptance evidence."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
import warnings
from pathlib import Path

import joblib
import numpy as np
import psutil
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, confusion_matrix, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from safeflow.research_selection import apply_operating_point  # noqa: E402 - direct CLI needs the repository root.

SOURCE_SHA256 = "76274b691b16a6c49d3f159c883398e03ccd6d1ee12d9d8ee38f4b4b98551a89"
FEATURE_NAMES = [f"V{i}" for i in range(1, 29)] + ["Amount"]
PARAMETERS = {
    "logistic": {"C": 1.0, "solver": "lbfgs", "max_iter": 2000, "random_state": 42},
    "random_forest": {"n_estimators": 100, "max_depth": 8, "min_samples_leaf": 5, "n_jobs": 1, "random_state": 42},
    "hist_gradient_boosting": {
        "max_iter": 250,
        "learning_rate": 0.08,
        "max_leaf_nodes": 15,
        "l2_regularization": 1.0,
        "early_stopping": False,
        "random_state": 42,
    },
}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def environment():
    return {
        "python": platform.python_version(),
        "packages": {
            name: importlib.metadata.version(name)
            for name in (
                "numpy",
                "scipy",
                "scikit-learn",
                "joblib",
                "threadpoolctl",
                "psutil",
            )
        },
        "platform": platform.platform(),
        "script_sha256": digest(__file__),
    }


def read_numeric_csv(source):
    return np.loadtxt(source, delimiter=",", skiprows=1, quotechar='"')


def read_source(source):
    if digest(source) != SOURCE_SHA256:
        raise ValueError("source differs from pinned original ULB CSV")
    with source.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip().replace('"', "").split(",") != ["Time", *FEATURE_NAMES, "Class"]:
            raise ValueError("unexpected original CSV schema")
    data = read_numeric_csv(source)
    if data.shape != (284807, 31) or not np.isfinite(data).all() or set(data[:, -1]) != {0, 1}:
        raise ValueError("unexpected original ULB data")
    return data


def chronological_partition(data):
    if data.ndim != 2 or len(data) < 5 or not np.isfinite(data).all():
        raise ValueError("finite tabular data required")
    _, first = np.unique(data, axis=0, return_index=True)
    first.sort()
    retained = first[np.argsort(data[first, 0], kind="stable")]
    cuts = [0, len(retained) * 3 // 5, len(retained) * 4 // 5, len(retained)]
    for index in (1, 2):
        while 0 < cuts[index] < len(retained) and data[retained[cuts[index] - 1], 0] == data[retained[cuts[index]], 0]:
            cuts[index] += 1
    parts = {name: retained[cuts[i] : cuts[i + 1]].tolist() for i, name in enumerate(("train", "validation", "test"))}
    if any(not ids for ids in parts.values()):
        raise ValueError("timestamp grouping leaves an empty part")
    return {
        "parts": parts,
        "excluded_duplicate_ids": np.setdiff1d(np.arange(len(data)), retained).tolist(),
    }


def select_threshold(labels, scores):
    labels, scores = np.asarray(labels), np.asarray(scores, dtype=float)
    if labels.ndim != 1 or scores.shape != labels.shape or set(labels.tolist()) != {0, 1}:
        raise ValueError("aligned scores and both binary label classes required")
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("finite probability estimates required")
    order = np.argsort(-scores, kind="stable")
    ordered = scores[order]
    ends = np.flatnonzero(np.r_[ordered[:-1] != ordered[1:], True])
    tp = np.cumsum(labels[order].astype(int))[ends]
    fp = ends + 1 - tp
    negatives = len(labels) - sum(labels)
    feasible = [i for i in range(len(ends)) if int(fp[i]) * 200 <= negatives and tp[i] >= fp[i] and tp[i] > 0]
    threshold = float(np.nextafter(max(scores), np.inf))
    if feasible:
        best = max(feasible, key=lambda i: (tp[i], -fp[i], ordered[ends[i]]))
        threshold = float(ordered[ends[best]])
    choice = {"threshold": threshold, "feasible": bool(feasible)}
    return {**choice, **metrics(labels, scores, choice)}


def metrics(labels, scores, choice):
    labels, scores = np.asarray(labels), np.asarray(scores)
    flags = [decision["flagged"] for decision in apply_operating_point(choice, scores)]
    tn, fp, fn, tp = confusion_matrix(labels, flags, labels=[0, 1]).ravel().tolist()
    return {
        "rows": len(labels),
        "fraud_rows": tp + fn,
        "confusion_matrix": [[tn, fp], [fn, tp]],
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0.0,
        "average_precision": float(average_precision_score(labels, scores)),
        "roc_auc": float(roc_auc_score(labels, scores)),
        "no_positive_predictions": tp + fp == 0,
    }


def build_models():
    return {
        "logistic": Pipeline([("scale", StandardScaler()), ("model", LogisticRegression(**PARAMETERS["logistic"]))]),
        "random_forest": Pipeline([("model", RandomForestClassifier(**PARAMETERS["random_forest"]))]),
        "hist_gradient_boosting": Pipeline(
            [("model", HistGradientBoostingClassifier(**PARAMETERS["hist_gradient_boosting"]))]
        ),
    }


def select_model(choices):
    eligible = [name for name in PARAMETERS if choices[name]["feasible"]]
    return (
        max(
            eligible,
            key=lambda name: (
                choices[name]["recall"],
                -choices[name]["false_positive_rate"],
                choices[name]["average_precision"],
                -list(PARAMETERS).index(name),
            ),
        )
        if eligible
        else None
    )


def run(source, output):
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    stage = "freeze"
    config = {
        "benchmark_version": "ulb-temporal.v1",
        "source_sha256": SOURCE_SHA256,
        "feature_names": FEATURE_NAMES,
        "parameters": PARAMETERS,
        "time_use": "Time is only for ordering and split; excluded from model features",
        "split": "60/20/20 after exact-row deduplication; extend boundaries through timestamp groups",
        "duplicates": "keep first numeric full-row match including Class; label used only for exact identity, never class-specific removal",
        "row_ids": "zero-based original CSV data row, excluding header",
        "constraints": {"validation_max_fpr": 0.005, "validation_min_precision": 0.5},
        "threshold_selection": "max recall; tie min FPR then higher threshold; score >= threshold; no feasible option explicitly fails",
        "model_selection": "eligible validation recall; tie min FPR then max validation AP then logistic/RF/HGB order",
        "test_policy": "all candidates evaluated once only after saved selection; no subsequent tuning",
        "resampling": "none in any part; original prevalence is not rebalanced",
        "environment": environment(),
        "limitations": [
            "External real 2013 card data; cannot satisfy SafeFlow five frozen worlds acceptance.",
            "No customer/card/account/device/episode identifiers; entity separation cannot be established.",
            "Upstream PCA fit provenance is unspecified; train-only upstream PCA cannot be verified.",
            "Only two days; duplicate removal changes counts slightly and all exclusions are retained.",
            "Class labels are used for exact duplicate identity and supervised learning/evaluation only.",
        ],
    }
    save(output / "frozen-config.json", config)
    try:
        stage = "source_and_partition"
        data = read_source(source)
        partition = chronological_partition(data)
        ids = {name: np.asarray(values, dtype=int) for name, values in partition["parts"].items()}
        for name, index in ids.items():
            if set(data[index, -1]) != {0, 1}:
                raise ValueError(f"both classes required in {name}; no random fallback")
        partition["time_boundaries"] = {
            name: {"first": float(data[index[0], 0]), "last": float(data[index[-1], 0])} for name, index in ids.items()
        }
        save(output / "partition.json", partition)
        train_x, train_y = data[ids["train"], 1:-1], data[ids["train"], -1].astype(int)
        val_x, val_y = data[ids["validation"], 1:-1], data[ids["validation"], -1].astype(int)
        models, choices, timings = build_models(), {}, {}
        stage = "training_validation"
        with threadpool_limits(limits=1), warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            for name, model in models.items():
                begin = time.perf_counter()
                model.fit(train_x, train_y)
                scores = model.predict_proba(val_x)[:, 1]
                choices[name] = select_threshold(val_y, scores)
                timings[name] = {"fit_validation_seconds": time.perf_counter() - begin}
                joblib.dump(model, output / f"{name}.joblib")
                np.save(output / f"{name}.validation.npy", scores, allow_pickle=False)
                save(
                    output / f"{name}.parameters.json",
                    {step: estimator.get_params(deep=False) for step, estimator in model.steps},
                )
                print(json.dumps({"stage": "candidate_frozen", "candidate": name}), flush=True)
        selection = {"selected_model": select_model(choices), "validation": choices, "activated": False}
        save(output / "selection.json", selection)
        stage = "test_once"
        test_x, test_y = data[ids["test"], 1:-1], data[ids["test"], -1].astype(int)
        test_metrics = {}
        with threadpool_limits(limits=1):
            for name, model in models.items():
                scores = model.predict_proba(test_x)[:, 1]
                np.save(output / f"{name}.test.npy", scores, allow_pickle=False)
                test_metrics[name] = metrics(test_y, scores, choices[name])
        result = {
            "status": "succeeded",
            "selected_model": selection["selected_model"],
            "activated": False,
            "benchmark_only": True,
            "safeflow_acceptance_evidence": False,
            "raw_rows": len(data),
            "excluded_exact_duplicates": len(partition["excluded_duplicate_ids"]),
            "parts": {
                name: {"rows": len(index), "fraud_rows": int(sum(data[index, -1]))} for name, index in ids.items()
            },
            "validation": choices,
            "test": test_metrics,
            "resources": {
                "by_model": timings,
                "elapsed_seconds": time.perf_counter() - started,
                "rss_end_bytes": psutil.Process().memory_info().rss,
                "rss_is_peak": False,
            },
        }
        save(output / "result.json", result)
        save(
            output / "manifest.json",
            {
                "environment": config["environment"],
                "source_sha256": SOURCE_SHA256,
                "files": {p.name: digest(p) for p in sorted(output.iterdir()) if p.is_file()},
            },
        )
        save(output / "completion.json", {"status": "succeeded", "manifest_sha256": digest(output / "manifest.json")})
        return result
    except BaseException as exc:
        save(output / "failure.json", {"stage": stage, "type": type(exc).__name__, "error": str(exc)})
        raise


def verify(source, output):
    complete = load(output / "completion.json")
    if complete["status"] != "succeeded" or complete["manifest_sha256"] != digest(output / "manifest.json"):
        raise ValueError("completion or manifest mismatch")
    manifest = load(output / "manifest.json")
    if manifest["environment"] != environment():
        raise ValueError("environment or script changed")
    for name, expected in manifest["files"].items():
        if Path(name).name != name or digest(output / name) != expected:
            raise ValueError(f"checksum mismatch: {name}")
    data = read_source(source)
    partition = load(output / "partition.json")
    recomputed = chronological_partition(data)
    if any(partition[key] != recomputed[key] for key in recomputed):
        raise ValueError("partition differs")
    result, selection = load(output / "result.json"), load(output / "selection.json")
    choices, max_diff = {}, 0.0
    with threadpool_limits(limits=1):
        for name in PARAMETERS:
            # Trusted local artifacts only; checksums and versions checked first.
            model = joblib.load(output / f"{name}.joblib")
            if model.n_features_in_ != len(FEATURE_NAMES):
                raise ValueError("feature schema differs")
            if {step: estimator.get_params(deep=False) for step, estimator in model.steps} != load(
                output / f"{name}.parameters.json"
            ):
                raise ValueError("artifact parameters differ")
            for part in ("validation", "test"):
                index = partition["parts"][part]
                scores = model.predict_proba(data[index, 1:-1])[:, 1]
                before = np.load(output / f"{name}.{part}.npy", allow_pickle=False)
                if before.shape != scores.shape:
                    raise ValueError("prediction shape differs")
                diff = float(np.max(np.abs(scores - before)))
                if not np.isfinite(diff) or diff > 1e-12:
                    raise ValueError("prediction parity failed")
                max_diff = max(max_diff, diff)
                labels = data[index, -1].astype(int)
                if part == "validation":
                    choices[name] = select_threshold(labels, scores)
                    if choices[name] != selection["validation"][name]:
                        raise ValueError("validation choice differs")
                elif metrics(labels, scores, choices[name]) != result["test"][name]:
                    raise ValueError("test metrics differ")
    if select_model(choices) != selection["selected_model"] or result["selected_model"] != selection["selected_model"]:
        raise ValueError("model selection differs")
    return {"verified": True, "max_score_difference": max_diff, "safeflow_acceptance_evidence": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "verify"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = (
        run(args.source.resolve(), args.output.resolve())
        if args.action == "run"
        else verify(args.source.resolve(), args.output.resolve())
    )
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
