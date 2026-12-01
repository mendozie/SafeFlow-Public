"""Freeze validation choice and score already-viewed #9 worlds as development stress."""

import argparse
import json
from fractions import Fraction
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import average_precision_score

from safeflow.experiment import digest, write_json
from scripts.phase4.lab_quality_cycle2 import PROTOCOL, ROOT, overlay_kwargs, read_json, read_jsonl, verify_candidate
from scripts.phase4.lab_quality_signals import signal_rows

FINAL_INDEX = ROOT / "docs/phase4/final-datasets.json"


def frozen_choice(output, source):
    if (output / "selection.json").exists():
        raise ValueError("selection already frozen")
    protocol = read_json(PROTOCOL)
    choices = {}
    winner = None
    winner_key = None
    for ordinal, candidate in enumerate(protocol["fit_schedule"]):
        directory = output / "candidates" / candidate
        manifest_sha = digest(directory / "manifest.json")
        verify_candidate(directory, manifest_sha)
        manifest = read_json(directory / "manifest.json")
        choice = manifest["validation"]
        choices[candidate] = {"manifest_sha256": manifest_sha, "choice": choice}
        if not choice["feasible"]:
            continue
        recalls, fprs = [], []
        for metrics in choice["by_group"].values():
            (tn, fp), (fn, tp) = metrics["confusion_matrix"]
            recalls.append(Fraction(tp, tp + fn))
            fprs.append(Fraction(fp, fp + tn))
        key = (min(recalls), -max(fprs), choice["threshold"], -ordinal)
        if winner_key is None or key > winner_key:
            winner_key, winner = key, candidate
    selection = {"selected": winner, "candidates": choices,
                 "protocol_sha256": digest(PROTOCOL), "stage": "frozen_before_viewed_stress"}
    write_json(output / "selection.json", selection)
    index = read_json(FINAL_INDEX)
    if len(index) != 10 or len({r["dataset_id"] for r in index}) != 10:
        raise ValueError("ten viewed #9 groups required")
    source = source.resolve()
    hashes = {}
    for record in index:
        directory = source / record["path"]
        for name in ("matrix.npz", "events.jsonl", "truth.jsonl", "recipient-traces.jsonl"):
            if digest(directory / name) != record["file_hashes"][name]:
                raise ValueError(f"viewed #9 dataset hash mismatch: {record['dataset_id']}:{name}")
        hashes[record["dataset_id"]] = {k: record["file_hashes"][k] for k in (
            "matrix.npz", "events.jsonl", "truth.jsonl", "recipient-traces.jsonl")}
    write_json(output / "stress-freeze.json", {
        "selection_sha256": digest(output / "selection.json"),
        "protocol_sha256": digest(PROTOCOL), "stress_script_sha256": digest(Path(__file__)),
        "index_sha256": digest(FINAL_INDEX), "source": str(source),
        "source_hashes": hashes, "variants": protocol["viewed_stress"]["variants"],
        "role": "already viewed development stress, never fresh final",
    })
    return {"selected": winner, "selection_sha256": digest(output / "selection.json")}


def score_group(labels, scores, flags, scenarios):
    tp = int(np.sum(flags & labels))
    fp = int(np.sum(flags & ~labels))
    fn = int(np.sum(~flags & labels))
    tn = int(np.sum(~flags & ~labels))
    return {
        "rows": len(labels), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "recall": tp / (tp + fn) if tp + fn else 0,
        "fpr": fp / (fp + tn) if fp + tn else 0,
        "precision": tp / (tp + fp) if tp + fp else 0,
        "average_precision": float(average_precision_score(labels, scores)) if 0 < labels.sum() < len(labels) else None,
        "alerted_ato": int(np.sum(flags & (scenarios == "ato"))),
        "alerted_app": int(np.sum(flags & (scenarios == "social_engineering"))),
        "fraud_ato": int(np.sum(scenarios == "ato")),
        "fraud_app": int(np.sum(scenarios == "social_engineering")),
        "no_positive_predictions": tp + fp == 0,
    }


def run_stress(output):
    freeze = read_json(output / "stress-freeze.json")
    selection = read_json(output / "selection.json")
    if (digest(output / "selection.json") != freeze["selection_sha256"]
            or digest(PROTOCOL) != freeze["protocol_sha256"]
            or digest(Path(__file__)) != freeze["stress_script_sha256"]
            or digest(FINAL_INDEX) != freeze["index_sha256"]):
        raise ValueError("stress freeze or code changed")
    if (output / "stress-results.json").exists():
        raise ValueError("stress result already exists")
    protocol = read_json(PROTOCOL)
    source = Path(freeze["source"])
    models = {}
    for candidate, item in selection["candidates"].items():
        directory = output / "candidates" / candidate
        verify_candidate(directory, item["manifest_sha256"])
        models[candidate] = joblib.load(directory / "pipeline.joblib")
    score_dir = output / "stress-scores"
    score_dir.mkdir(exist_ok=False)
    result = {}
    index = read_json(FINAL_INDEX)
    for variant, changes in protocol["viewed_stress"]["variants"].items():
        variant_results = {}
        kwargs = overlay_kwargs(protocol, changes)
        for record in index:
            dataset_id = record["dataset_id"]
            directory = source / record["path"]
            for name, expected in freeze["source_hashes"][dataset_id].items():
                if digest(directory / name) != expected:
                    raise ValueError("viewed source bytes changed")
            events = read_jsonl(directory / "events.jsonl")
            truth = read_jsonl(directory / "truth.jsonl")
            signals, audit = signal_rows(events, truth, read_jsonl(directory / "recipient-traces.jsonl"), **kwargs)
            with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
                if [e["event_id"] for e in events] != saved["event_ids"].tolist():
                    raise ValueError("stress signal alignment mismatch")
                mask = saved["part"] == "test"
                x = np.concatenate((saved["X"], signals), axis=1)[mask]
                labels = saved["is_fraud"][mask].astype(bool)
                event_ids = saved["event_ids"][mask]
            scenarios = np.asarray([row["scenario"] for row, use in zip(truth, mask, strict=True) if use])
            if len(x) < 30000 or len(x) != len(labels):
                raise ValueError("viewed #9 stress group too small or unaligned")
            scores_by_candidate = {}
            metrics = {}
            for candidate, model in models.items():
                scores = np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
                if not np.isfinite(scores).all():
                    raise ValueError("non-finite stress score")
                choice = selection["candidates"][candidate]["choice"]
                flags = scores >= choice["threshold"] if choice["feasible"] else np.zeros(len(scores), bool)
                scores_by_candidate[candidate] = scores
                metrics[candidate] = score_group(labels, scores, flags, scenarios)
                metrics[candidate]["quality_gate"] = (
                    metrics[candidate]["recall"] >= 0.6 and metrics[candidate]["fpr"] <= 0.005
                    and metrics[candidate]["precision"] >= 0.5 and not metrics[candidate]["no_positive_predictions"]
                )
            target = score_dir / f"{variant}-{dataset_id}.npz"
            np.savez_compressed(target, event_ids=event_ids, labels=labels, scenarios=scenarios,
                                **scores_by_candidate)
            variant_results[dataset_id] = {"metrics": metrics, "scores_sha256": digest(target),
                                           "signal_report_count": len(audit["reports"]),
                                           "cop_outcomes": {name: sum(row["outcome"] == name for row in audit["name_exchange"])
                                                            for name in ("match", "close", "no_match", "unavailable")}}
            print(f"scored {variant} {dataset_id}", flush=True)
        result[variant] = variant_results
    write_json(output / "stress-results.json", {"selection_sha256": freeze["selection_sha256"],
                                                    "variant_results": result,
                                                    "role": "viewed development diagnostics only"})
    return {"variants": len(result), "groups_per_variant": len(index),
            "result_sha256": digest(output / "stress-results.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", nargs=2, metavar=("OUTPUT", "ISSUE9_RUN"))
    parser.add_argument("--run", metavar="OUTPUT")
    args = parser.parse_args()
    if args.freeze:
        print(json.dumps(frozen_choice(Path(args.freeze[0]), Path(args.freeze[1]))))
    elif args.run:
        print(json.dumps(run_stress(Path(args.run))))
    else:
        parser.error("choose --freeze or --run")


if __name__ == "__main__":
    main()
