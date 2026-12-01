"""Preregistered preparation and prefit audit for a new financial world."""

import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from safeflow.auth_features import AUTH_FEATURE_NAMES, auth_feature_rows
from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase4.lab_quality_financial_world import (
    FINANCIAL_FEATURE_NAMES,
    execute_public_ledger,
    financial_overlay,
)

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle3.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle3.py",
    "scripts/phase4/lab_quality_financial_world.py",
    "safeflow/auth_features.py",
    "safeflow/observation_projection.py",
    "scripts/phase2/access_development.py",
    "safeflow/research_selection.py",
)
SOURCE_FILES = (
    "events.jsonl", "truth.jsonl", "world.json", "case-ids.json",
    "observations.jsonl", "auth-logs.jsonl", "payment-access-links.jsonl",
    "matrix.npz", "config.json", "schema.json",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def _financial_features(ledger):
    return np.asarray([[row["features"][name] for name in FINANCIAL_FEATURE_NAMES]
                       for row in ledger["rows"]], dtype=np.float64)


def _pair_dataset(source, output, record, protocol):
    directory = source / record["path"]
    for name in SOURCE_FILES:
        if digest(directory / name) != record["file_hashes"][name]:
            raise ValueError(f"H3 source hash mismatch: {record['dataset_id']}:{name}")
    if read_json(directory / "schema.json")["feature_names"] != list(AUTH_FEATURE_NAMES):
        raise ValueError("H3 public schema mismatch")
    events = read_jsonl(directory / "events.jsonl")
    truth = read_jsonl(directory / "truth.jsonl")
    case_ids = read_json(directory / "case-ids.json")
    world = read_json(directory / "world.json")
    observations = read_jsonl(directory / "observations.jsonl")
    auth_logs = read_jsonl(directory / "auth-logs.jsonl")
    links = read_jsonl(directory / "payment-access-links.jsonl")
    config = read_json(directory / "config.json")
    if [event["event_id"] for event in events] != [row["event_id"] for row in truth]:
        raise ValueError("H3 event and truth identities differ")
    overlay = financial_overlay(
        events, truth, case_ids, world, seed=protocol["financial_seed"],
        goal_mixes=protocol["causal_world"]["goal_mixes"],
        initial_typical_multiplier=protocol["causal_world"]["initial_typical_multiplier"],
        weekly_credit_typical_multiplier=protocol["causal_world"]["weekly_credit_typical_multiplier"],
    )
    if [event["event_id"] for event in overlay["events"]] != [event["event_id"] for event in events]:
        raise ValueError("new-world identity/order changed")
    old_balances = {row["account_id"]: row["initial_balance_minor"] for row in world["accounts"]}
    old_ledger = execute_public_ledger(events, old_balances, [], sponsor_balance_minor=0)
    old_fin = _financial_features(old_ledger)
    new_fin = _financial_features(overlay["ledger"])
    new_rows = auth_feature_rows(overlay["events"], observations, auth_logs, links,
                                 config["timezone_offset_minutes"])
    new_auth = np.asarray([[row[name] for name in AUTH_FEATURE_NAMES] for row in new_rows], dtype=np.float64)
    with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
        if saved["event_ids"].tolist() != [event["event_id"] for event in events]:
            raise ValueError("H3 matrix identity/order differs")
        old_auth = saved["X"]
        labels = saved["observed_labels"]
        private = saved["is_fraud"]
        parts = saved["part"]
        ids = saved["event_ids"]
        cases = saved["case_ids"]
        if not np.array_equal(private, np.asarray([row["is_fraud"] for row in truth], dtype=int)):
            raise ValueError("H3 matrix private truth differs")
        target = output / "matrices" / (record["dataset_id"] + ".npz")
        np.savez_compressed(target, old=np.concatenate((old_auth, old_fin), axis=1),
                            new=np.concatenate((new_auth, new_fin), axis=1),
                            observed_labels=labels, is_fraud=private, part=parts,
                            event_ids=ids, case_ids=cases)
    audit = {
        "dataset_id": record["dataset_id"], "prevalence": record["prevalence"],
        "seed": record["seed"], "world": "new_hypothetical_financial_behavior",
        "goal_counts_by_scenario": {scenario: dict(Counter(item["goal"] for item in overlay["private_goal_audit"]
                                                    if item["scenario"] == scenario))
                                    for scenario in ("legitimate", "ato", "social_engineering")},
        "funded_by_scenario": {}, "credits": len(overlay["credits"]),
        "initial_total_minor": overlay["ledger"]["initial_total_minor"],
        "final_total_minor": overlay["ledger"]["final_total_minor"],
        "declined_attempts": sum(not row["funded"] for row in overlay["ledger"]["rows"]),
    }
    for scenario in ("legitimate", "ato", "social_engineering"):
        selected = [row["funded"] for row, label in zip(overlay["ledger"]["rows"], truth, strict=True)
                    if label["scenario"] == scenario]
        audit["funded_by_scenario"][scenario] = {"attempts": len(selected), "funded": sum(selected)}
    audit_path = output / "audits" / (record["dataset_id"] + ".json")
    write_json(audit_path, audit)
    return {"dataset_id": record["dataset_id"], "prevalence": record["prevalence"],
            "seed": record["seed"], "matrix": target.relative_to(output).as_posix(),
            "matrix_sha256": digest(target), "audit": audit_path.relative_to(output).as_posix(),
            "audit_sha256": digest(audit_path), "source_file_hashes": record["file_hashes"]}


def _single_feature_audit(output, records):
    results = []
    for record in records:
        with np.load(output / record["matrix"], allow_pickle=False) as data:
            mask = data["part"] == "validation"
            y = data["is_fraud"][mask]
            x = data["new"][mask]
            for name in ("fin_requested_amount_minor", "fin_amount_to_prebalance"):
                column = 61 + FINANCIAL_FEATURE_NAMES.index(name)
                values = x[:, column]
                values = np.nan_to_num(values, nan=-1.0, posinf=1e9, neginf=-1.0)
                ranked = np.argsort(-values, kind="stable")
                k = max(1, int(0.005 * int((y == 0).sum())))
                top = y[ranked[:k]]
                results.append({"dataset_id": record["dataset_id"], "feature": name,
                                "validation_n": int(len(y)), "fraud_n": int(y.sum()),
                                "roc_auc": float(roc_auc_score(y, values)),
                                "average_precision": float(average_precision_score(y, values)),
                                "top_k": k, "top_k_precision": float(top.mean()),
                                "top_k_recall": float(top.sum() / y.sum())})
    return results


def prepare(source, output):
    if output.exists():
        raise ValueError("fresh output required")
    source = source.resolve()
    protocol = read_json(PROTOCOL)
    evidence = read_json(ROOT / "docs/phase2/auth-development-evidence.json")
    if digest(source / "datasets.json") != evidence["artifact_sha256"]["datasets.json"]:
        raise ValueError("H3 dataset index differs from historical evidence")
    records = [row for row in read_json(source / "datasets.json") if row["condition"] == "capability"]
    if {(row["prevalence"], row["seed"]) for row in records} != {
        (p, s) for p in ("0.01", "0.05") for s in (83001, 83002, 83003)
    } or len(records) != 6:
        raise ValueError("six exact H3 development groups required")
    output.mkdir(parents=True)
    for name in ("matrices", "audits", "source-snapshot"):
        (output / name).mkdir()
    frozen = {"protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
              "h3_datasets_sha256": digest(source / "datasets.json"), "h3_source": str(source),
              "environment": runtime_context(),
              "feature_names": [*AUTH_FEATURE_NAMES, *FINANCIAL_FEATURE_NAMES],
              "status": "registered_before_any_cycle3_fit"}
    write_json(output / "preregistration.json", frozen)
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle3.json"):
        destination = output / "source-snapshot" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    paired = []
    for record in records:
        paired.append(_pair_dataset(source, output, record, protocol))
        print(f"prepared {record['dataset_id']}", flush=True)
    write_json(output / "paired-datasets.json", paired)
    write_json(output / "prefit-single-feature-audit.json", _single_feature_audit(output, paired))
    return paired


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--h3", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.prepare or args.h3 is None or args.output is None:
        parser.error("--prepare --h3 PATH --output PATH required")
    prepare(args.h3, args.output)


if __name__ == "__main__":
    main()
