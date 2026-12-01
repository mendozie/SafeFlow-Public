"""Prepare frozen E0 data and numeric matrices without fitting any estimator."""

import json
from collections import Counter
from pathlib import Path

import numpy as np

from safeflow.access_generator import AccessGeneratorConfig, generate_access
from safeflow.experiment import digest, write_json, write_jsonl
from safeflow.order_ablation import ablate_order, full_interval_split
from safeflow.sequence_features import SEQUENCE_FEATURE_NAMES, SEQUENCE_FEATURE_VERSION, sequence_feature_rows
from scripts.phase2.access_development import case_temporal_split

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / ".local/phase2/models/access-development-13-09-2026/datasets"


def save_dataset(output, condition, config, dataset, original_split, split, permutation=None, archive=None):
    """Persist one aligned dataset into a fresh child directory; never overwrite."""
    output = Path(output)
    if condition not in {"illustrative", "shuffled", "overlap"}:
        raise ValueError("unknown E0 condition")
    events = [event.model_dump(mode="json") for event in dataset.events]
    truth = [target.model_dump(mode="json") for target in dataset.truth]
    ids = [event["event_id"] for event in events]
    if len(ids) != config.n or len(set(ids)) != len(ids) or [target["event_id"] for target in truth] != ids:
        raise ValueError("matrix event IDs and labels must align exactly")
    if any(type(target["observed_label"]) is not bool for target in truth):
        raise ValueError("E0 requires complete observed labels")
    if set(dataset.event_case_ids) != set(ids):
        raise ValueError("case IDs must align exactly with events")
    membership = {eid: part for part, part_ids in split["parts"].items() for eid in part_ids}
    excluded = [item["event_id"] for item in split["excluded"]]
    partition_ids = [eid for part_ids in split["parts"].values() for eid in part_ids] + excluded
    if len(partition_ids) != len(set(partition_ids)) or set(partition_ids) != set(ids):
        raise ValueError("split must cover every event exactly once")
    dataset_id = f"{condition}-p{config.fraud_ratio}-seed{config.seed}"
    directory = output / "datasets" / dataset_id
    directory.mkdir(parents=True, exist_ok=False)
    for name, rows in {
        "events.jsonl": events,
        "truth.jsonl": truth,
        "clean-events.jsonl": [event.model_dump(mode="json") for event in dataset.clean_events],
        "observations.jsonl": [value.model_dump(mode="json") for value in dataset.observations],
        "clean-observations.jsonl": [value.model_dump(mode="json") for value in dataset.clean_observations],
        "case-plans.jsonl": [plan.model_dump(mode="json") for plan in dataset.case_plans],
        "public-plans.jsonl": [plan.public.model_dump(mode="json") for plan in dataset.case_plans],
        "mechanism-traces.jsonl": dataset.mechanism_traces,
        "observation-changes.jsonl": dataset.observation_changes,
    }.items():
        write_jsonl(directory / name, rows)
    for name, value in {
        "world.json": dataset.world,
        "case-ids.json": dataset.event_case_ids,
        "config.json": config.model_dump(mode="json"),
        "original-split.json": original_split,
        "split.json": split,
        "schema.json": {
            "feature_names": list(SEQUENCE_FEATURE_NAMES),
            "feature_version": SEQUENCE_FEATURE_VERSION,
            "current_feature_count": 51,
            "sequence_feature_count": 259,
            "missing_values": "NaN; no fitted preprocessing",
            "row_order": "events.jsonl",
        },
    }.items():
        write_json(directory / name, value)
    if permutation is not None:
        write_json(directory / "permutation-audit.json", permutation)
    archive_match = verify_archive(directory, archive) if archive is not None else None
    rows = sequence_feature_rows(dataset.events, dataset.observations, config.timezone_offset_minutes)
    matrix = np.asarray([[row[name] for name in SEQUENCE_FEATURE_NAMES] for row in rows], dtype=np.float64)
    parts = [membership.get(eid, "excluded") for eid in ids]
    np.savez_compressed(
        directory / "matrix.npz",
        X=matrix,
        is_fraud=np.asarray([target["is_fraud"] for target in truth], dtype=np.int64),
        observed_labels=np.asarray([target["observed_label"] for target in truth], dtype=np.int64),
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
        "file_hashes": {path.name: digest(path) for path in sorted(directory.iterdir()) if path.is_file()},
        "rows": len(ids),
        "part_counts": {part: Counter(parts)[part] for part in ("train", "validation", "test", "excluded")},
        "archive_hash_match": archive_match,
    }


def verify_archive(directory, archive):
    """Compare source artifacts only; the old split is intentionally unchanged."""
    hashes = {}
    for name in (
        "events.jsonl",
        "truth.jsonl",
        "case-plans.jsonl",
        "observations.jsonl",
        "world.json",
        "clean-events.jsonl",
        "clean-observations.jsonl",
        "case-ids.json",
        "config.json",
    ):
        old, new = Path(archive) / name, Path(directory) / name
        if not old.is_file() or not new.is_file():
            raise ValueError(f"archive verification requires {name}")
        original_hash, current_hash = digest(old), digest(new)
        if original_hash != current_hash:
            raise ValueError(f"archive mismatch for {name}: {original_hash} != {current_hash}")
        hashes[name] = original_hash
    return {"matched": True, "files": hashes, "archive_dataset": Path(archive).name}


def prepare_datasets(output):
    """Prepare the preregistered eighteen datasets; fitting is a later stage."""
    output = Path(output)
    if (output / "datasets").exists():
        raise FileExistsError("E0 dataset output already exists")
    protocol = json.loads((ROOT / "configs/phase2/access-development-v1.json").read_text(encoding="utf-8"))
    if protocol["seeds"] != [81001, 81002, 81003] or protocol["generator"]["n"] != 6000:
        raise ValueError("existing development protocol differs from frozen E0 seeds or size")
    records = []
    for rate in ("0.01", "0.05"):
        for seed in protocol["seeds"]:
            for route in ("illustrative", "overlap"):
                config = AccessGeneratorConfig(
                    **{**protocol["generator"], "fraud_ratio": rate},
                    seed=seed,
                    route_mode=route,
                    availability="complete",
                )
                dataset = generate_access(config)
                original = case_temporal_split(
                    [event.model_dump(mode="json") for event in dataset.events],
                    [target.model_dump(mode="json") for target in dataset.truth],
                    dataset.event_case_ids,
                )
                split = full_interval_split(dataset)
                archive = ARCHIVE / f"{route}-complete-seed{seed}" if rate == "0.05" else None
                record = save_dataset(output, route, config, dataset, original, split, archive=archive)
                records.append(record)
                write_json(output / "dataset-progress.json", records)
                print(json.dumps({"dataset": record["dataset_id"], "rows": record["rows"]}), flush=True)
                if route == "illustrative":
                    shuffled, shuffled_split, audit = ablate_order(dataset, seed)
                    record = save_dataset(
                        output, "shuffled", config, shuffled, original, shuffled_split, permutation=audit
                    )
                    record["source_dataset_id"] = records[-1]["dataset_id"]
                    record["source_archive_hash_match"] = records[-1]["archive_hash_match"]
                    records.append(record)
                    write_json(output / "dataset-progress.json", records)
                    print(json.dumps({"dataset": record["dataset_id"], "rows": record["rows"]}), flush=True)
    write_json(output / "datasets.json", records)
    return records
