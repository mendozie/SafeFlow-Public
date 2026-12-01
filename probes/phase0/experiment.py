"""Reproducible transport probe, not a fraud-quality benchmark."""

import argparse
import hashlib
import importlib.metadata
import json
import platform
import random
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import UUID

import joblib
import numpy as np
import psutil
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, confusion_matrix, precision_score, recall_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .contract import (
    EVENT_VERSION,
    FEATURE_NAMES,
    FEATURE_VERSION,
    Money,
    ObservedEvent,
    Truth,
    feature_rows,
    rule_decision,
)


def versions():
    recorded = {"python": platform.python_version()}
    for name in ("numpy", "scikit-learn", "joblib", "Django", "djangorestframework", "psycopg", "procrastinate"):
        recorded[name] = importlib.metadata.version(name)
    # Keep comparability with artifacts from the full research environment.
    for name in ("pandas", "fastapi"):
        try:
            recorded[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            recorded[name] = None
    return recorded


def generate(n=3000, seed=42, fraud_ratio="0.05"):
    ratio = Decimal(fraud_ratio)
    if not 0 <= ratio <= 1 or n < 20:
        raise ValueError("n >= 20 and 0 <= fraud_ratio <= 1 required")
    rng = random.Random(seed)

    def identifier():
        return UUID(int=rng.getrandbits(128), version=4)

    stream = identifier()
    accounts = [identifier() for _ in range(60)]
    count = int((n * ratio).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    # Group adjacent fraud rows into episodes without encoding the label in IDs.
    labels = [False] * n
    episodes = {}
    remaining = count
    for start in rng.sample(list(range(0, n, 3)), (n + 2) // 3):
        if not remaining:
            break
        episode = identifier()
        for index in range(start, min(start + 3, n)):
            if remaining:
                labels[index] = True
                episodes[index] = episode
                remaining -= 1
    base = datetime(2026, 1, 1, tzinfo=UTC)
    events, truth = [], []
    for index, fraud in enumerate(labels):
        # Overlap deliberately includes legitimate lookalikes and weak fraud signals.
        source, target = rng.sample(accounts, 2)
        amount = max(1, round(rng.lognormvariate(9.5 + 0.5 * fraud, 1.0)))
        event = ObservedEvent(
            stream_id=stream,
            event_id=identifier(),
            event_seq=index + 1,
            occurred_at=base + timedelta(seconds=(index // 2) * 60),
            source_account_id=source,
            target_account_id=target,
            money=Money(amount_minor=str(amount)),
            recipient_new=rng.random() < (0.65 if fraud else 0.35),
            device_changed=rng.random() < (0.5 if fraud else 0.1),
        )
        events.append(event)
        truth.append(
            Truth(
                event_id=event.event_id,
                is_fraud=fraud,
                scenario="ato" if fraud else "legitimate",
                episode_id=episodes.get(index),
                observed_label=fraud,
            )
        )
    return events, truth


def write_json(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_artifact(folder: Path):
    # Only artifacts created locally in this run are loaded. No upload endpoint.
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    expected = {
        "artifact_version": "artifact.v1",
        "event_version": EVENT_VERSION,
        "feature_version": FEATURE_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "feature_dtype": "float64",
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise ValueError(f"incompatible {key}")
    if manifest["versions"] != versions():
        raise ValueError("incompatible runtime versions")
    if manifest["pipeline_sha256"] != digest(folder / "pipeline.joblib"):
        raise ValueError("artifact checksum mismatch")
    return joblib.load(folder / "pipeline.joblib")


def temporal_split(events, truth):
    n = len(events)
    cuts = [0, int(n * 0.6), int(n * 0.8), n]
    # Do not split a timestamp group. Purge episodes crossing any time boundary.
    for index in (1, 2):
        while cuts[index] < n and events[cuts[index] - 1].occurred_at == events[cuts[index]].occurred_at:
            cuts[index] += 1
    membership = {}
    for part in range(3):
        for index in range(cuts[part], cuts[part + 1]):
            episode = truth[index].episode_id
            if episode:
                membership.setdefault(episode, set()).add(part)
    purged = {episode for episode, parts in membership.items() if len(parts) > 1}
    return {
        name: [i for i in range(cuts[p], cuts[p + 1]) if truth[i].episode_id not in purged]
        for p, name in enumerate(("train", "validation", "test"))
    }


def run(output: Path, n=3000, seed=42):
    output.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    events, truth = generate(n, seed)
    for name, rows in (("events", events), ("truth", truth)):
        (output / f"{name}.jsonl").write_text("\n".join(row.model_dump_json() for row in rows) + "\n", encoding="utf-8")
    features_start = time.perf_counter()
    x = np.asarray(feature_rows(events), dtype=np.float64)
    feature_seconds = time.perf_counter() - features_start
    y = np.asarray([int(row.is_fraud) for row in truth])
    split = temporal_split(events, truth)
    pipeline = Pipeline(
        [("scale", StandardScaler()), ("estimator", LogisticRegression(max_iter=500, random_state=seed))]
    )
    fit_start = time.perf_counter()
    pipeline.fit(x[split["train"]], y[split["train"]])
    fit_seconds = time.perf_counter() - fit_start
    before = pipeline.predict_proba(x)[:, 1]
    joblib.dump(pipeline, output / "pipeline.joblib")
    np.save(output / "features.npy", x)
    write_json(
        output / "manifest.json",
        {
            "artifact_version": "artifact.v1",
            "artifact_id": digest(output / "pipeline.joblib"),
            "event_version": EVENT_VERSION,
            "feature_version": FEATURE_VERSION,
            "feature_names": list(FEATURE_NAMES),
            "feature_dtype": "float64",
            "versions": versions(),
            "config": {"n": n, "seed": seed, "fraud_ratio": "0.05", "scenario": "technical_overlap.v1"},
            "split": split,
            "split_event_ids": {k: [str(events[i].event_id) for i in v] for k, v in split.items()},
            "threshold": 0.5,
            "threshold_selection": "fixed before test; no tuning in phase 0",
            "estimator": {"class": "LogisticRegression", "parameters": pipeline["estimator"].get_params()},
            "preprocessing": {"class": "StandardScaler", "parameters": pipeline["scale"].get_params()},
            "code_sha256": {name: digest(Path(__file__).with_name(name)) for name in ("contract.py", "experiment.py")},
            "pipeline_sha256": digest(output / "pipeline.joblib"),
            "events_sha256": digest(output / "events.jsonl"),
            "truth_sha256": digest(output / "truth.jsonl"),
            "features_sha256": digest(output / "features.npy"),
        },
    )
    subprocess.run([sys.executable, "-m", "probes.phase0.experiment", "--reload", str(output)], check=True)
    after = np.load(output / "reloaded.npy")
    delta = float(np.max(np.abs(before - after)))
    if delta > 1e-12:
        raise AssertionError(f"reload mismatch {delta}")
    idx = split["test"]
    probabilities, target = before[idx], y[idx]
    predicted = probabilities >= 0.5
    decision_start = time.perf_counter()
    for row in x:
        rule_decision(row)
    result = {
        "rows": n,
        "fraud_rows": int(y.sum()),
        "split_sizes": {k: len(v) for k, v in split.items()},
        "reload_max_abs_difference": delta,
        "feature_seconds": feature_seconds,
        "fit_seconds": fit_seconds,
        "rule_batch_seconds": time.perf_counter() - decision_start,
        "total_seconds": time.perf_counter() - start,
        "rss_bytes_end": psutil.Process().memory_info().rss,
        "technical_metrics_not_product_quality": {
            "confusion_matrix": confusion_matrix(target, predicted).tolist(),
            "precision": precision_score(target, predicted, zero_division=0),
            "recall": recall_score(target, predicted, zero_division=0),
            "average_precision": average_precision_score(target, probabilities),
            "roc_auc": roc_auc_score(target, probabilities),
        },
    }
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reload", type=Path)
    parser.add_argument("--rows", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.reload:
        model = load_artifact(args.reload)
        np.save(args.reload / "reloaded.npy", model.predict_proba(np.load(args.reload / "features.npy"))[:, 1])
    else:
        print(json.dumps(run(args.output, args.rows, args.seed), indent=2))
