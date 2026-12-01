"""Prepare a frozen paired recipient-flow study before any cycle-4 fit."""

import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase4.lab_quality_cycle3 import read_json, read_jsonl
from scripts.phase4.lab_quality_financial_world import execute_public_ledger, financial_overlay
from scripts.phase4.lab_quality_recipient_flow import (
    FLOW_FEATURE_NAMES,
    plan_recipient_outflows,
    project_public_recipient_flow,
)

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle4.json"
CYCLE3_PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle3.json"
CYCLE3_ADDENDUM = ROOT / "configs/phase4/lab-quality-cycle3-fit-addendum.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle4.py",
    "scripts/phase4/lab_quality_recipient_flow.py",
    "scripts/phase4/lab_quality_financial_world.py",
    "scripts/phase4/lab_quality_cycle3.py",
    "safeflow/research_selection.py",
    "scripts/phase2/access_development.py",
)
SOURCE_NAMES = (
    "events.jsonl", "truth.jsonl", "recipient-traces.jsonl", "case-ids.json",
    "world.json", "config.json", "matrix.npz",
)


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def _policies(protocol, variant):
    nominal = protocol["recipient_flow"]["policy_by_recipient_kind"]
    if variant == "nominal":
        return nominal
    if variant == "matched_policy":
        return {kind: protocol["recipient_flow"]["policy_by_recipient_kind"]["merchant"]
                for kind in nominal}
    if variant == "lawful_rapid_attacker_slow":
        return {kind: protocol["recipient_flow"]["controls"][variant].get(kind, policy)
                for kind, policy in nominal.items()}
    raise ValueError("unknown receiver-flow variant")


def _flow_features(projected):
    return np.asarray([[row["features"][name] for name in FLOW_FEATURE_NAMES]
                       for row in projected["rows"]], dtype=np.float64)


def _project_variant(events, traces, balances, credits, sponsor, protocol, variant):
    outflows = plan_recipient_outflows(
        events, traces, _policies(protocol, variant),
        seed=protocol["recipient_flow"]["seed"],
        sink_count_per_operator=protocol["recipient_flow"]["sink_count_per_operator"],
    )
    projected = project_public_recipient_flow(
        events, balances, credits, outflows, sponsor_balance_minor=sponsor,
    )
    return outflows, projected


def _audit_prefix(events, traces, balances, credits, sponsor, protocol, full_projected):
    prefix = events[:10000]
    ids = {event["event_id"] for event in prefix}
    trimmed_traces = [
        {**trace, "event_ids": [eid for eid in trace["event_ids"] if eid in ids]}
        for trace in traces if any(eid in ids for eid in trace["event_ids"])
    ]
    _, projected = _project_variant(prefix, trimmed_traces, balances, credits, sponsor, protocol, "nominal")
    if projected["rows"] != full_projected["rows"][:len(prefix)]:
        raise AssertionError("future append changed recipient-flow prefix")


def _audit_matched_kind_invariance(events, traces, protocol):
    matched = _policies(protocol, "matched_policy")
    before = plan_recipient_outflows(
        events, traces, matched,
        seed=protocol["recipient_flow"]["seed"],
        sink_count_per_operator=protocol["recipient_flow"]["sink_count_per_operator"],
    )
    changed = [{**trace, "analogous_kind": "merchant"} if trace["operator_id"] else trace
               for trace in traces]
    after = plan_recipient_outflows(
        events, changed, matched,
        seed=protocol["recipient_flow"]["seed"],
        sink_count_per_operator=protocol["recipient_flow"]["sink_count_per_operator"],
    )
    if before != after:
        raise AssertionError("matched receiver policy revealed private kind")


def _prepare_group(source, cycle3, output, record, old_record, protocol, cycle3_protocol):
    directory = source / record["path"]
    for name, expected in record["file_hashes"].items():
        if digest(directory / name) != expected:
            raise ValueError(f"archived H3 file hash mismatch: {record['dataset_id']}:{name}")
    for name in SOURCE_NAMES:
        if name not in record["file_hashes"]:
            raise ValueError(f"missing H3 file hash: {name}")
    if digest(cycle3 / old_record["matrix"]) != old_record["matrix_sha256"]:
        raise ValueError("cycle3 paired matrix changed")
    events = read_jsonl(directory / "events.jsonl")
    truth = read_jsonl(directory / "truth.jsonl")
    traces = read_jsonl(directory / "recipient-traces.jsonl")
    cases = read_json(directory / "case-ids.json")
    world = read_json(directory / "world.json")
    if [row["event_id"] for row in events] != [row["event_id"] for row in truth]:
        raise ValueError("H3 truth identity differs")
    new_overlay = financial_overlay(
        events, truth, cases, world, seed=cycle3_protocol["financial_seed"],
        goal_mixes=cycle3_protocol["causal_world"]["goal_mixes"],
        initial_typical_multiplier=cycle3_protocol["causal_world"]["initial_typical_multiplier"],
        weekly_credit_typical_multiplier=cycle3_protocol["causal_world"]["weekly_credit_typical_multiplier"],
    )
    old_balances = {row["account_id"]: row["initial_balance_minor"] for row in world["accounts"]}
    worlds = {
        "old": (events, old_balances, [], 0,
                execute_public_ledger(events, old_balances, [], sponsor_balance_minor=0)),
        "new": (new_overlay["events"], new_overlay["initial_balances_minor"],
                new_overlay["credits"], new_overlay["sponsor_initial_minor"], new_overlay["ledger"]),
    }
    arrays = {}
    audits = {}
    for world_name, (requests, balances, credits, sponsor, baseline_ledger) in worlds.items():
        if [r["event_id"] for r in requests] != [r["event_id"] for r in events]:
            raise ValueError("world event identity/order differs")
        for variant in ("nominal", "matched_policy", "lawful_rapid_attacker_slow"):
            outflows, projected = _project_variant(
                requests, traces, balances, credits, sponsor, protocol, variant,
            )
            if any((flow["prebalance_minor"] != base["prebalance_minor"]
                    or flow["funded"] != base["funded"])
                   for flow, base in zip(projected["rows"], baseline_ledger["rows"], strict=True)):
                raise AssertionError("source-financial baseline changed by receiver cashout")
            arrays[f"{world_name}_{variant}"] = _flow_features(projected)
            statuses = Counter(row["status"] for row in projected["outflows"])
            recipient_first = sum(row["features"]["recipient_settled_in_count_30d"] == 0
                                  for row in projected["rows"])
            audits[f"{world_name}_{variant}"] = {
                "scheduled_outflows": len(outflows), "outflow_statuses": dict(statuses),
                "initial_total_minor": projected["initial_total_minor"],
                "final_total_minor": projected["final_total_minor"],
                "recipient_first_receipt_rows": recipient_first,
                "with_prior_outflow_rows": sum(
                    row["features"]["recipient_settled_out_count_30d"] > 0
                    for row in projected["rows"]),
            }
            if variant == "nominal":
                _audit_prefix(requests, traces, balances, credits, sponsor, protocol, projected)
        _audit_matched_kind_invariance(requests, traces, protocol)
    with np.load(cycle3 / old_record["matrix"], allow_pickle=False) as old:
        if old["event_ids"].tolist() != [event["event_id"] for event in events]:
            raise ValueError("frozen cycle3 matrix order changed")
        matrix = {
            "observed_labels": old["observed_labels"], "is_fraud": old["is_fraud"],
            "event_ids": old["event_ids"], "case_ids": old["case_ids"], "part": old["part"],
        }
        for world_name in worlds:
            base = old[world_name]
            if base.shape != (len(events), 70):
                raise ValueError("cycle3 base width changed")
            for variant in ("nominal", "matched_policy", "lawful_rapid_attacker_slow"):
                matrix[f"{world_name}_{variant}"] = np.concatenate(
                    (base, arrays[f"{world_name}_{variant}"]), axis=1,
                )
    target = output / "matrices" / (record["dataset_id"] + ".npz")
    np.savez_compressed(target, **matrix)
    audit_path = output / "audits" / (record["dataset_id"] + ".json")
    write_json(audit_path, {"dataset_id": record["dataset_id"], "flow": audits,
                            "recipient_kinds": dict(Counter(t["analogous_kind"] for t in traces)),
                            "archived_source_hashes": record["file_hashes"]})
    return {
        "dataset_id": record["dataset_id"], "prevalence": record["prevalence"], "seed": record["seed"],
        "matrix": target.relative_to(output).as_posix(), "matrix_sha256": digest(target),
        "audit": audit_path.relative_to(output).as_posix(), "audit_sha256": digest(audit_path),
        "archived_source_hashes": record["file_hashes"],
        "cycle3_matrix_sha256": old_record["matrix_sha256"],
    }


def prepare(source, cycle3, output):
    source, cycle3, output = Path(source).resolve(), Path(cycle3).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError("fresh cycle4 output required")
    protocol = read_json(PROTOCOL)
    cycle3_protocol = read_json(CYCLE3_PROTOCOL)
    if digest(CYCLE3_PROTOCOL) != protocol["source"]["paired_cycle3_protocol_sha256"]:
        raise ValueError("cycle3 financial protocol changed")
    if digest(CYCLE3_ADDENDUM) != protocol["source"]["paired_cycle3_addendum_sha256"]:
        raise ValueError("cycle3 final plan changed")
    if digest(source / "datasets.json") != protocol["source"]["h3_index_sha256"]:
        raise ValueError("H3 dataset index changed")
    old_frozen = read_json(cycle3 / "preregistration.json")
    if old_frozen["h3_datasets_sha256"] != protocol["source"]["h3_index_sha256"]:
        raise ValueError("cycle3 H3 lineage differs")
    if old_frozen["source_sha256"]["scripts/phase4/lab_quality_financial_world.py"] != digest(
        ROOT / "scripts/phase4/lab_quality_financial_world.py"
    ):
        raise ValueError("cycle3 financial overlay source differs")
    old_records = {row["dataset_id"]: row for row in read_json(cycle3 / "paired-datasets.json")}
    records = [row for row in read_json(source / "datasets.json") if row["condition"] == "capability"]
    if len(records) != 6 or {(row["prevalence"], row["seed"]) for row in records} != {
        (p, s) for p in ("0.01", "0.05") for s in (83001, 83002, 83003)
    } or set(old_records) != {row["dataset_id"] for row in records}:
        raise ValueError("exact six paired H3 groups required")
    output.mkdir(parents=True)
    for name in ("matrices", "audits", "source-snapshot"):
        (output / name).mkdir()
    frozen = {
        "protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
        "cycle3_preregistration_sha256": digest(cycle3 / "preregistration.json"),
        "cycle3_paired_index_sha256": digest(cycle3 / "paired-datasets.json"),
        "h3_datasets_sha256": digest(source / "datasets.json"),
        "h3_source": str(source), "cycle3_source": str(cycle3),
        "feature_names": [*old_frozen["feature_names"], *FLOW_FEATURE_NAMES],
        "environment": {"platform": runtime_context()["platform"],
                        "versions": runtime_context()["versions"]},
        "status": "registered_before_any_cycle4_fit",
    }
    if len(frozen["feature_names"]) != 79:
        raise ValueError("expected 70+9 public features")
    write_json(output / "preregistration.json", frozen)
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle4.json"):
        destination = output / "source-snapshot" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    prepared = []
    for record in records:
        prepared.append(_prepare_group(source, cycle3, output, record,
                                       old_records[record["dataset_id"]], protocol, cycle3_protocol))
        print(f"prepared {record['dataset_id']}", flush=True)
    write_json(output / "paired-datasets.json", prepared)
    return prepared


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--h3", type=Path, required=True)
    parser.add_argument("--cycle3", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps({"groups": len(prepare(args.h3, args.cycle3, args.output))}))


if __name__ == "__main__":
    main()
