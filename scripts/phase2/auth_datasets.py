"""Public-history matrices and frozen parts for the H3 authentication experiment."""

import json
from collections import Counter
from datetime import timedelta
from pathlib import Path

import numpy as np

from safeflow.auth_features import AUTH_FEATURE_NAMES, auth_feature_rows
from safeflow.experiment import digest, write_json, write_jsonl
from safeflow.order_ablation import full_interval_split
from safeflow.replay import validate_replay


def save_dataset(output, dataset_id, condition, config, dataset, split):
    directory = Path(output) / "datasets" / dataset_id
    directory.mkdir(parents=True, exist_ok=False)
    events = [e.model_dump(mode="json") for e in dataset.events]
    truth = [t.model_dump(mode="json") for t in dataset.truth]
    ids = [e["event_id"] for e in events]
    if len(set(ids)) != len(ids) or len(ids) != config.n or [t["event_id"] for t in truth] != ids:
        raise ValueError("events and truth must align uniquely")
    if any(type(t["observed_label"]) is not bool for t in truth):
        raise ValueError("this protocol requires complete training labels")
    membership = {eid: part for part, values in split["parts"].items() for eid in values}
    covered = [eid for values in split["parts"].values() for eid in values] + [r["event_id"] for r in split["excluded"]]
    if len(set(covered)) != len(covered) or set(covered) != set(ids):
        raise ValueError("parts and exclusions must cover each event exactly once")
    for name, rows in {
        "events.jsonl": events,
        "truth.jsonl": truth,
        "observations.jsonl": [o.model_dump(mode="json") for o in dataset.observations],
        "case-plans.jsonl": [p.model_dump(mode="json") for p in dataset.case_plans],
        "public-plans.jsonl": [p.public.model_dump(mode="json") for p in dataset.case_plans],
        "recipient-traces.jsonl": dataset.recipient_traces,
        "auth-logs.jsonl": [r.model_dump(mode="json") for r in dataset.auth_logs],
        "payment-access-links.jsonl": [r.model_dump(mode="json") for r in dataset.payment_access_links],
        "private-capabilities.jsonl": dataset.private_capabilities,
        "auth-traces.jsonl": dataset.auth_traces,
    }.items():
        write_jsonl(directory / name, rows)
    for name, value in {
        "world.json": dataset.world,
        "private-infrastructure.json": dataset.private_infrastructure,
        "config.json": config.model_dump(mode="json"),
        "case-ids.json": dataset.event_case_ids,
        "split.json": split,
        "replay.json": validate_replay(dataset.events, dataset.world),
        "schema.json": {
            "feature_names": list(AUTH_FEATURE_NAMES),
            "feature_version": "features.v6",
            "missing": "NaN remains unknown",
        },
    }.items():
        write_json(directory / name, value)
    rows = auth_feature_rows(
        dataset.events,
        dataset.observations,
        dataset.auth_logs,
        dataset.payment_access_links,
        config.timezone_offset_minutes,
    )
    parts = [membership.get(eid, "excluded") for eid in ids]
    np.savez_compressed(
        directory / "matrix.npz",
        X=np.asarray([[r[k] for k in AUTH_FEATURE_NAMES] for r in rows], dtype=np.float64),
        is_fraud=np.asarray([t["is_fraud"] for t in truth], dtype=np.int64),
        observed_labels=np.asarray([t["observed_label"] for t in truth], dtype=np.int64),
        event_ids=np.asarray(ids, dtype="U36"),
        case_ids=np.asarray([dataset.event_case_ids[eid] for eid in ids], dtype="U36"),
        part=np.asarray(parts, dtype="U10"),
    )
    return {
        "dataset_id": dataset_id,
        "condition": condition,
        "prevalence": config.fraud_ratio,
        "seed": config.seed,
        "path": directory.relative_to(output).as_posix(),
        "rows": len(ids),
        "part_counts": dict(Counter(parts)),
        "file_hashes": {p.name: digest(p) for p in sorted(directory.iterdir())},
    }


def prepare_datasets(output, protocol, final=False):
    from safeflow.auth_generator import AuthGeneratorConfig, generate_auth

    records = []
    if final:
        configurations = [
            {
                **protocol["generator"],
                **world["overrides"],
                "seed": world["seed"],
                "fraud_ratio": rate,
                "condition": "capability",
            }
            for world in protocol["worlds"]
            for rate in protocol["prevalences"]
        ]
    else:
        configurations = [
            {**protocol["generator"], "seed": seed, "fraud_ratio": rate, "condition": condition}
            for condition in protocol["conditions"]
            for rate in protocol["prevalences"]
            for seed in protocol["seeds"]
        ]
    for values in configurations:
        config = AuthGeneratorConfig(**values)
        dataset = generate_auth(config)
        split = final_interval_split(dataset) if final else full_interval_split(dataset)
        dataset_id = f"{'final' if final else 'dev'}-{config.condition}-p{config.fraud_ratio}-seed{config.seed}"
        record = save_dataset(output, dataset_id, config.condition, config, dataset, split)
        records.append(record)
        write_json(Path(output) / ("final-dataset-progress.json" if final else "dataset-progress.json"), records)
        print(json.dumps({"dataset": dataset_id, "parts": record["part_counts"]}), flush=True)
    write_json(Path(output) / ("final-datasets.json" if final else "datasets.json"), records)
    return records


def final_interval_split(dataset, history_rows=6000, min_scored=30000):
    if not 0 < history_rows < len(dataset.events):
        raise ValueError("history rows must leave a nonempty final evaluation")
    boundary = dataset.events[history_rows].occurred_at
    scored = set()
    for episode in dataset.case_plans:
        plan = episode.public
        first = min(p.occurred_at for p in plan.payments)
        if any(first - a.occurred_at > timedelta(seconds=900) for a in plan.actions):
            raise ValueError("preparation exceeds frozen guard")
        if first - timedelta(seconds=900) >= boundary:
            scored.update(str(p.event_id) for p in plan.payments)
    if len(scored) < min_scored:
        raise ValueError("final world does not meet minimum scored attempts")
    ids = [str(e.event_id) for e in dataset.events]
    return {
        "parts": {"test": [eid for eid in ids if eid in scored]},
        "excluded": [
            {"event_id": eid, "reason": "initial_history_or_whole_case_guard"} for eid in ids if eid not in scored
        ],
        "history_rows": history_rows,
        "minimum_scored_rows": min_scored,
        "boundary": boundary.isoformat(),
        "preparation_guard_seconds": 900,
    }
