"""Generate preregistered single-use recipient development stress groups."""

import argparse
import json
import shutil
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import numpy as np

from safeflow.auth_features import AUTH_FEATURE_NAMES, auth_feature_rows
from safeflow.auth_generator import AuthGeneratorConfig, generate_auth
from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase2.auth_datasets import save_dataset
from scripts.phase4.lab_quality_cycle3 import read_json
from scripts.phase4.lab_quality_cycle4 import (
    CYCLE3_PROTOCOL,
    FLOW_FEATURE_NAMES,
    PROTOCOL,
    ROOT,
    _policies,
)
from scripts.phase4.lab_quality_financial_world import FINANCIAL_FEATURE_NAMES, financial_overlay
from scripts.phase4.lab_quality_recipient_flow import plan_recipient_outflows, project_public_recipient_flow

ADDENDUM = ROOT / "configs/phase4/lab-quality-cycle4-fit-addendum.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle4_stress.py",
    "scripts/phase4/lab_quality_cycle4.py",
    "scripts/phase4/lab_quality_recipient_flow.py",
    "scripts/phase4/lab_quality_financial_world.py",
    "scripts/phase2/auth_datasets.py",
    "safeflow/generator.py",
    "safeflow/access_generator.py",
    "safeflow/recipient_generator.py",
    "safeflow/auth_generator.py",
    "safeflow/auth_features.py",
    "safeflow/observation_projection.py",
)


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def _split(dataset, start_seq, min_scored):
    grouped = defaultdict(list)
    for event in dataset.events:
        grouped[dataset.event_case_ids[str(event.event_id)]].append(event)
    scored = {str(event.event_id) for events in grouped.values()
              if min(event.event_seq for event in events) > start_seq for event in events}
    if len(scored) < min_scored:
        raise ValueError("single-use stress below predeclared scored minimum")
    ids = [str(event.event_id) for event in dataset.events]
    return {
        "parts": {"stress": [eid for eid in ids if eid in scored]},
        "excluded": [{"event_id": eid, "reason": "causal_history_or_whole_case_guard"}
                     for eid in ids if eid not in scored],
        "first_scored_event_seq_exclusive": start_seq,
        "minimum_scored_rows": min_scored,
        "whole_case": True,
    }


def _one(output, base, group, protocol, cycle3):
    plan = protocol["development_generated_stress"]
    values = {**base, **plan["generator_overrides"], "condition": "capability",
              "seed": group["seed"], "fraud_ratio": group["fraud_ratio"]}
    config = AuthGeneratorConfig(**values)
    dataset = generate_auth(config)
    start_seq = plan["history_prefix_attempts"] + plan["whole_case_guard_attempts"]
    split = _split(dataset, start_seq, plan["minimum_scored_attempts_per_group"])
    archived = save_dataset(output, group["name"], config.condition, config, dataset, split)
    event_rows = [event.model_dump(mode="json") for event in dataset.events]
    truth_rows = [row.model_dump(mode="json") for row in dataset.truth]
    case_ids = dataset.event_case_ids
    goal_mixes = deepcopy(cycle3["causal_world"]["goal_mixes"])
    goal_mixes.update(cycle3["development"]["variants"][plan["financial_goal_variant"]])
    financial = financial_overlay(
        event_rows, truth_rows, case_ids, dataset.world,
        seed=cycle3["financial_seed"], goal_mixes=goal_mixes,
        initial_typical_multiplier=cycle3["causal_world"]["initial_typical_multiplier"],
        weekly_credit_typical_multiplier=cycle3["causal_world"]["weekly_credit_typical_multiplier"],
    )
    requests = financial["events"]
    outflows = plan_recipient_outflows(
        requests, dataset.recipient_traces,
        _policies(protocol, plan["recipient_flow_variant"]),
        seed=protocol["recipient_flow"]["seed"],
        sink_count_per_operator=protocol["recipient_flow"]["sink_count_per_operator"],
    )
    projected = project_public_recipient_flow(
        requests, financial["initial_balances_minor"], financial["credits"], outflows,
        sponsor_balance_minor=financial["sponsor_initial_minor"],
    )
    if any((row["prebalance_minor"] != base_row["prebalance_minor"]
            or row["funded"] != base_row["funded"])
           for row, base_row in zip(projected["rows"], financial["ledger"]["rows"], strict=True)):
        raise AssertionError("single-use recipient cashout changed source-financial baseline")
    auth = auth_feature_rows(
        requests, dataset.observations, dataset.auth_logs,
        dataset.payment_access_links, config.timezone_offset_minutes,
    )
    financial_x = np.asarray([[row["features"][name] for name in FINANCIAL_FEATURE_NAMES]
                              for row in financial["ledger"]["rows"]], dtype=np.float64)
    auth_x = np.asarray([[row[name] for name in AUTH_FEATURE_NAMES] for row in auth], dtype=np.float64)
    flow_x = np.asarray([[row["features"][name] for name in FLOW_FEATURE_NAMES]
                         for row in projected["rows"]], dtype=np.float64)
    matrix = np.concatenate((auth_x, financial_x, flow_x), axis=1)
    with np.load(output / archived["path"] / "matrix.npz", allow_pickle=False) as saved:
        if saved["event_ids"].tolist() != [row["event_id"] for row in requests]:
            raise ValueError("stress row order changed")
        target = output / "stress-matrices" / (group["name"] + ".npz")
        np.savez_compressed(target, X=matrix, observed_labels=saved["observed_labels"],
                            is_fraud=saved["is_fraud"], event_ids=saved["event_ids"],
                            case_ids=saved["case_ids"], part=saved["part"])
    if matrix.shape != (config.n, 79):
        raise ValueError("single-use stress schema changed")
    audit_path = output / "stress-audits" / (group["name"] + ".json")
    write_json(audit_path, {
        "group": group["name"], "seed": group["seed"], "fraud_ratio": group["fraud_ratio"],
        "scored_rows": len(split["parts"]["stress"]),
        "recipient_kinds": dict(Counter(row["analogous_kind"] for row in dataset.recipient_traces)),
        "outflows": dict(Counter(row["status"] for row in projected["outflows"])),
        "initial_total_minor": projected["initial_total_minor"],
        "final_total_minor": projected["final_total_minor"],
        "first_recipient_rows": sum(row["features"]["recipient_settled_in_count_30d"] == 0
                                    for row in projected["rows"]),
        "with_prior_outflow_rows": sum(row["features"]["recipient_settled_out_count_30d"] > 0
                                       for row in projected["rows"]),
    })
    return {"name": group["name"], "seed": group["seed"], "fraud_ratio": group["fraud_ratio"],
            "dataset": archived, "stress_matrix": target.relative_to(output).as_posix(),
            "stress_matrix_sha256": digest(target), "audit": audit_path.relative_to(output).as_posix(),
            "audit_sha256": digest(audit_path)}


def prepare(cycle4_output):
    cycle4_output = Path(cycle4_output).resolve()
    parent = read_json(cycle4_output / "preregistration.json")
    if digest(PROTOCOL) != parent["protocol_sha256"]:
        raise ValueError("cycle4 base protocol changed after paired preparation")
    if digest(CYCLE3_PROTOCOL) != read_json(PROTOCOL)["source"]["paired_cycle3_protocol_sha256"]:
        raise ValueError("cycle3 financial world changed")
    target = cycle4_output / "development-generated-stress"
    if target.exists() or (cycle4_output / "fit-preregistration.json").exists():
        raise ValueError("single-use development stress must be fresh and prefit")
    protocol = read_json(PROTOCOL)
    plan = protocol["development_generated_stress"]
    source = Path(parent["h3_source"])
    base_config = source / "datasets/dev-capability-p0.01-seed83001/config.json"
    if digest(base_config) != plan["base_h3_config_sha256"]:
        raise ValueError("single-use base H3 config differs")
    base = read_json(base_config)
    source_before = source_hashes()
    target.mkdir()
    for name in ("datasets", "stress-matrices", "stress-audits", "source-snapshot"):
        (target / name).mkdir()
    registration = {
        "protocol_sha256": digest(PROTOCOL), "addendum_sha256": digest(ADDENDUM),
        "runner_sha256": digest(Path(__file__)), "source_sha256": source_before,
        "base_config_sha256": digest(base_config),
        "environment": {"platform": runtime_context()["platform"],
                        "versions": runtime_context()["versions"]},
        "status": "registered_before_stress_generation_and_any_fit",
    }
    write_json(target / "preregistration.json", registration)
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle4.json",
                 "configs/phase4/lab-quality-cycle4-fit-addendum.json"):
        snapshot = target / "source-snapshot" / name
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, snapshot)
    results = []
    cycle3 = read_json(CYCLE3_PROTOCOL)
    for group in plan["groups"]:
        if source_hashes() != source_before:
            raise ValueError("stress generator source changed during run")
        results.append(_one(target, base, group, protocol, cycle3))
        write_json(target / "progress.json", results)
        print(f"prepared {group['name']}", flush=True)
    if source_hashes() != source_before:
        raise ValueError("stress generator source changed during run")
    write_json(target / "stress-datasets.json", results)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle4", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps({"groups": len(prepare(args.cycle4))}))


if __name__ == "__main__":
    main()
