"""Add independent train-only H3 seeds to five frozen public 85-feature worlds."""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from safeflow.auth_generator import AuthGeneratorConfig, generate_auth
from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase2.auth_datasets import save_dataset
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import (
    ROOT,
    materialize_group,
    read_json,
    read_jsonl,
)
from scripts.phase4.lab_quality_cycle5 import (
    SOURCES as CYCLE5_SOURCES,
)
from scripts.phase4.lab_quality_cycle5_fit import _versions
from scripts.phase4.lab_quality_cycle7 import PROTOCOL as CYCLE7_PROTOCOL
from scripts.phase4.lab_quality_cycle7_fit import verify_fit_freeze as verify_cycle7_fit_freeze
from scripts.phase4.lab_quality_receiver_graph import project_receiver_graph
from scripts.phase4.lab_quality_report_density import (
    REPORT_DENSITY_FEATURE_NAMES,
    project_report_density,
)

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle10.json"
CYCLE8_PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle8.json"
SOURCE_FILES = tuple(
    dict.fromkeys(
        (
            "scripts/phase4/lab_quality_cycle10.py",
            "scripts/phase4/lab_quality_cycle10_fit.py",
            "scripts/phase4/lab_quality_cycle10_supervise.py",
            "scripts/phase4/test_lab_quality_cycle10.py",
            "scripts/phase4/lab_quality_cycle7.py",
            "scripts/phase4/lab_quality_cycle7_fit.py",
            "scripts/phase4/lab_quality_cycle6.py",
            "scripts/phase4/lab_quality_cycle8_fit.py",
            "scripts/phase4/lab_quality_confirmation_heads.py",
            "scripts/phase4/lab_quality_report_density.py",
            *CYCLE5_SOURCES,
        )
    )
)
TRAINING_WORLDS = (
    "nominal",
    "increased_mixed_use",
    "quarter_manager_device_rotation",
    "delayed_noisy_reports",
    "more_stolen_keys",
)
NEW_IDS = (
    "train-capability-p0.01-seed83004",
    "train-capability-p0.01-seed83005",
    "train-capability-p0.05-seed83004",
    "train-capability-p0.05-seed83005",
)
OLD_SEEDS = (83001, 83002, 83003)
NEW_SEEDS = (83004, 83005)


def audit_identities(old_by_seed, new_by_seed):
    """Count dataset instances; permit cross-prevalence overlap only within a seed."""
    kinds = ("events", "cases", "sources")
    old_union = {kind: set().union(*(row[kind] for row in old_by_seed.values())) for kind in kinds}
    per_seed = {
        seed: {kind: set().union(*(arm[kind] for arm in arms)) for kind in kinds} for seed, arms in new_by_seed.items()
    }
    for seed, values in per_seed.items():
        for kind in kinds:
            if values[kind] & old_union[kind]:
                raise ValueError(f"new seed {seed} reuses old {kind} identities")
    seeds = list(per_seed)
    for index, first in enumerate(seeds):
        for second in seeds[index + 1 :]:
            if any(per_seed[first][kind] & per_seed[second][kind] for kind in kinds):
                raise ValueError("distinct new seeds reuse event, case or source identities")
    audit = {}
    for kind in kinds:
        noun = kind[:-1]
        audit[f"new_{noun}_instances"] = sum(len(arm[kind]) for arms in new_by_seed.values() for arm in arms)
        audit[f"new_distinct_{kind}"] = len(set().union(*(values[kind] for values in per_seed.values())))
        audit[f"same_seed_cross_prevalence_{noun}_overlap"] = {
            seed: len(arms[0][kind] & arms[1][kind]) if len(arms) == 2 else 0 for seed, arms in new_by_seed.items()
        }
    return audit


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def _check_protocol(protocol):
    groups = protocol["new_h3_groups"]
    if (
        protocol["status"] != "prefit_frozen_before_generation"
        or tuple(protocol["training_worlds"]) != TRAINING_WORLDS
        or tuple(row["dataset_id"] for row in groups) != NEW_IDS
        or [(row["prevalence"], row["seed"], row["n"]) for row in groups]
        != [
            ("0.01", 83004, 30000),
            ("0.01", 83005, 30000),
            ("0.05", 83004, 30000),
            ("0.05", 83005, 30000),
        ]
        or protocol["maximum_new_outer_fit_attempts"] != 1
        or protocol["maximum_new_inner_classifier_fits"] != 2
    ):
        raise ValueError("cycle10 seeds, worlds or fit budget changed")


def _parents(cycle7, cycle8, cycle9, old_h3, protocol):
    cycle7, cycle8, cycle9, old_h3 = (Path(item).resolve() for item in (cycle7, cycle8, cycle9, old_h3))
    frozen7, index7, _ = verify_cycle7_fit_freeze(cycle7)
    source = protocol["source"]
    observed = {
        "cycle7_protocol_sha256": digest(CYCLE7_PROTOCOL),
        "cycle7_preregistration_sha256": digest(cycle7 / "preregistration.json"),
        "cycle7_fit_preregistration_sha256": digest(cycle7 / "fit-preregistration.json"),
        "cycle7_worlds_index_sha256": digest(cycle7 / "worlds-index.json"),
        "cycle8_protocol_sha256": digest(CYCLE8_PROTOCOL),
        "cycle8_selection_sha256": digest(cycle8 / "selection.json"),
        "paired_cycle8_heads_xgb_manifest_sha256": digest(cycle8 / "candidates/heads_85_xgb/manifest.json"),
        "paired_cycle8_heads_xgb_resource_sha256": digest(cycle8 / "resources-fit-heads_85_xgb.json"),
        "cycle9_selection_sha256": digest(cycle9 / "selection.json"),
        "old_h3_index_sha256": digest(old_h3 / "datasets.json"),
        "old_h3_config_sha256": digest(old_h3 / "datasets/dev-capability-p0.01-seed83001/config.json"),
    }
    if any(source[name] != value for name, value in observed.items()):
        raise ValueError("cycle10 parent artifact or original H3 configuration changed")
    for run in (cycle8, cycle9):
        if read_json(run / "selection.json")["selected"] is not None:
            raise ValueError("cycle10 requires negative prior development result")
    baseline = read_json(cycle8 / "candidates/heads_85_xgb/manifest.json")
    if (
        read_json(cycle8 / "resources-fit-heads_85_xgb.json")["status"] != "succeeded"
        or digest(cycle8 / "candidates/heads_85_xgb/pipeline.joblib") != baseline["pipeline_sha256"]
        or set(index7) != set(read_json(CYCLE7_PROTOCOL)["worlds"])
        or len(frozen7["feature_names"]) != 85
    ):
        raise ValueError("cycle10 paired heads baseline or 85-column world changed")
    original = read_json(old_h3 / "datasets.json")
    old_capability = [row for row in original if row["condition"] == "capability"]
    if len(old_capability) != 6 or {(row["seed"], row["prevalence"]) for row in old_capability} != {
        (seed, rate) for seed in OLD_SEEDS for rate in ("0.01", "0.05")
    }:
        raise ValueError("cycle10 old capability arms changed")
    if any(row["seed"] in NEW_SEEDS for row in original):
        raise ValueError("cycle10 new seed already appears in original H3 index")
    return cycle7, cycle8, cycle9, old_h3, frozen7, old_capability


def register(cycle7, cycle8, cycle9, old_h3, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle10 requires a fresh output before any generation")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    cycle7, cycle8, cycle9, old_h3, frozen7, _ = _parents(cycle7, cycle8, cycle9, old_h3, protocol)
    output.mkdir(parents=True)
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle10.json"):
        destination = output / "source-snapshot" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    (output / "h3/records").mkdir(parents=True)
    (output / "worlds").mkdir()
    (output / "intermediate71").mkdir()
    record = {
        "status": "registered_before_any_new_generation_or_fit",
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "cycle7_path": str(cycle7),
        "cycle8_path": str(cycle8),
        "cycle9_path": str(cycle9),
        "old_h3_path": str(old_h3),
        "feature_names": frozen7["feature_names"],
        "environment": runtime_context(),
        "versions": _versions(),
    }
    write_json(output / "registration.json", record)
    return record


def verify_registration(output, *, full_parent=False):
    output = Path(output).resolve()
    record = read_json(output / "registration.json")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    if (
        record["protocol_sha256"] != digest(PROTOCOL)
        or record["source_sha256"] != source_hashes()
        or len(record["feature_names"]) != 85
        or record["versions"] != _versions()
    ):
        raise ValueError("cycle10 registered source, runtime or feature schema changed")
    for name, expected in record["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError(f"cycle10 source snapshot changed: {name}")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle10.json") != record["protocol_sha256"]:
        raise ValueError("cycle10 protocol snapshot changed")
    if full_parent:
        _parents(*(record[f"{name}_path"] for name in ("cycle7", "cycle8", "cycle9", "old_h3")), protocol)
    return record, protocol


def _identity_sets(source, record):
    directory = source / record["path"]
    for name in ("events.jsonl", "case-ids.json", "config.json"):
        if digest(directory / name) != record["file_hashes"][name]:
            raise ValueError(f"cycle10 source identity file changed: {record['dataset_id']}:{name}")
    events = read_jsonl(directory / "events.jsonl")
    cases = read_json(directory / "case-ids.json")
    ids = {row["event_id"] for row in events}
    if len(events) != record["rows"] or set(cases) != ids:
        raise ValueError("cycle10 source case/event alignment changed")
    return {"events": ids, "cases": set(cases.values()), "sources": {row["source_account_id"] for row in events}}


def _new_records(output, protocol):
    records = []
    for group in protocol["new_h3_groups"]:
        record = read_json(output / "h3/records" / f"{group['dataset_id']}.json")
        if any(record[field] != group[field] for field in ("dataset_id", "seed", "prevalence")):
            raise ValueError("cycle10 generated H3 record differs from protocol")
        if record["rows"] != group["n"] or record["part_counts"] != {"train": group["n"]}:
            raise ValueError("cycle10 new trajectory is not full train")
        records.append(record)
    return records


def generate_one(output, dataset_id):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output)
    group = next((row for row in protocol["new_h3_groups"] if row["dataset_id"] == dataset_id), None)
    if group is None or (output / "h3/records" / f"{dataset_id}.json").exists():
        raise ValueError("cycle10 source generation group unknown or already attempted")
    old_h3 = Path(registered["old_h3_path"])
    base_path = old_h3 / "datasets/dev-capability-p0.01-seed83001/config.json"
    if digest(base_path) != protocol["source"]["old_h3_config_sha256"]:
        raise ValueError("cycle10 old H3 base config changed")
    values = {**read_json(base_path), "seed": group["seed"], "fraud_ratio": group["prevalence"]}
    config = AuthGeneratorConfig(**values)
    if config.n != group["n"] or config.condition != "capability" or config.model_dump(mode="json") != values:
        raise ValueError("cycle10 H3 configuration differs beyond seed and prevalence")
    dataset = generate_auth(config)
    ids = [event.model_dump(mode="json")["event_id"] for event in dataset.events]
    record = save_dataset(
        output / "h3",
        dataset_id,
        config.condition,
        config,
        dataset,
        {"parts": {"train": ids}, "excluded": []},
    )
    if record["part_counts"] != {"train": group["n"]}:
        raise ValueError("cycle10 generation lost full train coverage")
    path = output / "h3/records" / f"{dataset_id}.json"
    write_json(path, record)
    return {"dataset_id": dataset_id, "rows": record["rows"], "record_sha256": digest(path)}


def finish_generation(output):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output, full_parent=True)
    target = output / "h3/datasets.json"
    if target.exists() or (output / "h3/identity-audit.json").exists():
        raise ValueError("cycle10 source generation already finalized")
    records = _new_records(output, protocol)
    old_h3 = Path(registered["old_h3_path"])
    old = [row for row in read_json(old_h3 / "datasets.json") if row["condition"] == "capability"]
    old_sets = {
        str(seed): {
            kind: set().union(*(_identity_sets(old_h3, row)[kind] for row in old if row["seed"] == seed))
            for kind in ("events", "cases", "sources")
        }
        for seed in OLD_SEEDS
    }
    new_sets = {
        str(seed): [_identity_sets(output / "h3", row) for row in records if row["seed"] == seed] for seed in NEW_SEEDS
    }
    if any(len(arms) != 2 for arms in new_sets.values()):
        raise ValueError("cycle10 expected two prevalence arms per new seed")
    audit = audit_identities(old_sets, new_sets)
    audit.update(
        old_seeds=list(OLD_SEEDS),
        new_seeds=list(NEW_SEEDS),
        new_dataset_instances=sum(row["rows"] for row in records),
        independent_new_mechanics_seeds=2,
        same_seed_prevalence_overlap_allowed=True,
    )
    write_json(target, records)
    write_json(output / "h3/identity-audit.json", audit)
    return audit


def freeze_generation(output):
    output = Path(output).resolve()
    if (output / "generation-freeze.json").exists():
        raise ValueError("cycle10 generation already frozen")
    audit = finish_generation(output)
    record = {
        "datasets_index_sha256": digest(output / "h3/datasets.json"),
        "identity_audit_sha256": digest(output / "h3/identity-audit.json"),
        "registration_sha256": digest(output / "registration.json"),
        "status": "new_train_only_sources_frozen_before_world_projection",
    }
    write_json(output / "generation-freeze.json", record)
    return audit


def append_density_85(source71, public, destination):
    """Append public density after confirming saved receiver-feature parity."""
    events = read_jsonl(public / "events.jsonl")
    logins = read_jsonl(public / "receiver-logins.jsonl")
    reports = read_jsonl(public / "receiver-reports.jsonl")
    expected_receiver = project_receiver_graph(events, logins, reports)
    appended = project_report_density(events, logins, reports)
    if appended.shape != (len(events), 14) or not np.isfinite(appended).all():
        raise ValueError("cycle10 public density shape or finite contract changed")
    with np.load(source71, allow_pickle=False) as saved:
        if (
            saved["X"].shape != (len(events), 71)
            or saved["event_ids"].tolist() != [row["event_id"] for row in events]
            or not np.array_equal(saved["X"][:, 65:71], expected_receiver)
        ):
            raise AssertionError("cycle10 71-column/public receiver parity changed")
        if set(saved["part"].tolist()) != {"train"}:
            raise ValueError("cycle10 projected H3 has non-train rows")
        matrix = np.concatenate((saved["X"], appended), axis=1)
        np.savez_compressed(
            destination,
            X=matrix,
            observed_labels=saved["observed_labels"],
            is_fraud=saved["is_fraud"],
            part=saved["part"],
            event_ids=saved["event_ids"],
            case_ids=saved["case_ids"],
        )
    return {
        "rows": len(events),
        "public_receiver_logins": len(logins),
        "available_report_records": len(reports),
        "new_features": list(REPORT_DENSITY_FEATURE_NAMES),
        "old_receiver_6_exact": True,
        "old_71_preserved": True,
        "nonzero_density_rows": int(np.count_nonzero(np.any(appended != 0, axis=1))),
    }


def project_one(output, world, dataset_id):
    output = Path(output).resolve()
    _, protocol = verify_registration(output)
    if world not in TRAINING_WORLDS or dataset_id not in NEW_IDS:
        raise ValueError("cycle10 unregistered training world or group")
    frozen = read_json(output / "generation-freeze.json")
    if (
        digest(output / "h3/datasets.json") != frozen["datasets_index_sha256"]
        or digest(output / "h3/identity-audit.json") != frozen["identity_audit_sha256"]
    ):
        raise ValueError("cycle10 generated H3 source or identity audit changed")
    record = next(row for row in _new_records(output, protocol) if row["dataset_id"] == dataset_id)
    target = output / "worlds" / world
    source71 = output / "intermediate71" / world
    if (target / "records" / f"{dataset_id}.json").exists() or (source71 / "matrices" / f"{dataset_id}.npz").exists():
        raise ValueError("cycle10 world projection already attempted")
    for directory in (
        target / "records",
        target / "matrices",
        target / "audits",
        *(source71 / name for name in ("records", "matrices", "audits", "public", "private")),
    ):
        directory.mkdir(parents=True, exist_ok=True)
    variant = "increased_mixed_use" if world == "increased_mixed_use" else "primary"
    overlay = "nominal" if world in ("nominal", "increased_mixed_use") else world
    row71 = materialize_group(
        output / "h3",
        source71,
        record,
        read_json(CYCLE5_PROTOCOL),
        variant,
        overlay,
    )
    row71_path = source71 / "records" / f"{dataset_id}.json"
    write_json(row71_path, row71)
    public = source71 / "public" / dataset_id
    matrix85 = target / "matrices" / f"{dataset_id}.npz"
    audit = append_density_85(source71 / row71["matrix"], public, matrix85)
    audit.update(
        dataset_id=dataset_id,
        world=world,
        variant=variant,
        overlay_kind=overlay,
        source71_sha256=row71["matrix_sha256"],
        public_stream_sha256={
            name: digest(public / name) for name in ("events.jsonl", "receiver-logins.jsonl", "receiver-reports.jsonl")
        },
    )
    audit_path = target / "audits" / f"{dataset_id}.json"
    write_json(audit_path, audit)
    result = {
        "dataset_id": dataset_id,
        "seed": record["seed"],
        "prevalence": record["prevalence"],
        "source71_record_sha256": digest(row71_path),
        "source71_audit_sha256": row71["audit_sha256"],
        "source71_matrix_sha256": row71["matrix_sha256"],
        "matrix": matrix85.relative_to(target).as_posix(),
        "matrix_sha256": digest(matrix85),
        "audit": audit_path.relative_to(target).as_posix(),
        "audit_sha256": digest(audit_path),
    }
    write_json(target / "records" / f"{dataset_id}.json", result)
    return {"world": world, "dataset_id": dataset_id, "matrix_sha256": result["matrix_sha256"]}


def finish_preparation(output):
    output = Path(output).resolve()
    verify_registration(output, full_parent=True)
    if (output / "worlds-index.json").exists():
        raise ValueError("cycle10 worlds already finalized")
    frozen = read_json(output / "generation-freeze.json")
    if digest(output / "h3/datasets.json") != frozen["datasets_index_sha256"]:
        raise ValueError("cycle10 source index changed before world freeze")
    index = {}
    for world in TRAINING_WORLDS:
        directory = output / "worlds" / world
        records = [read_json(directory / "records" / f"{name}.json") for name in NEW_IDS]
        write_json(directory / "datasets.json", records)
        index[world] = {"groups": 4, "datasets_index_sha256": digest(directory / "datasets.json")}
    write_json(output / "worlds-index.json", index)
    return verify_preparation(output)[1]


def verify_preparation(output):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output, full_parent=True)
    generated = _new_records(output, protocol)
    source_freeze = read_json(output / "generation-freeze.json")
    if (
        digest(output / "h3/datasets.json") != source_freeze["datasets_index_sha256"]
        or digest(output / "h3/identity-audit.json") != source_freeze["identity_audit_sha256"]
        or digest(output / "registration.json") != source_freeze["registration_sha256"]
        or read_json(output / "h3/datasets.json") != generated
    ):
        raise ValueError("cycle10 generated train source changed")
    audit = read_json(output / "h3/identity-audit.json")
    if audit["new_dataset_instances"] != 120000 or audit["independent_new_mechanics_seeds"] != 2:
        raise ValueError("cycle10 identity audit missing full train population")
    index = read_json(output / "worlds-index.json")
    if set(index) != set(TRAINING_WORLDS):
        raise ValueError("cycle10 five training worlds incomplete")
    for world in TRAINING_WORLDS:
        directory = output / "worlds" / world
        rows = read_json(directory / "datasets.json")
        if (
            index[world]["groups"] != 4
            or [row["dataset_id"] for row in rows] != list(NEW_IDS)
            or digest(directory / "datasets.json") != index[world]["datasets_index_sha256"]
        ):
            raise ValueError("cycle10 world index or group order changed")
        for row in rows:
            name = row["dataset_id"]
            source_root = output / "intermediate71" / world
            source71 = source_root / "matrices" / f"{name}.npz"
            row71_path = source_root / "records" / f"{name}.json"
            row71 = read_json(row71_path)
            if (
                read_json(directory / "records" / f"{name}.json") != row
                or digest(directory / row["matrix"]) != row["matrix_sha256"]
                or digest(directory / row["audit"]) != row["audit_sha256"]
                or digest(source71) != row["source71_matrix_sha256"]
                or digest(row71_path) != row["source71_record_sha256"]
                or digest(source_root / "audits" / f"{name}.json") != row["source71_audit_sha256"]
            ):
                raise ValueError("cycle10 matrix, audit or 71-column source changed")
            if (
                row71["matrix_sha256"] != row["source71_matrix_sha256"]
                or row71["audit_sha256"] != row["source71_audit_sha256"]
            ):
                raise ValueError("cycle10 source71 provenance changed")
            h3_source = output / "h3" / row71["source_path"]
            for filename, expected in row71["source_hashes"].items():
                if digest(h3_source / filename) != expected:
                    raise ValueError("cycle10 generated H3 source file changed")
            public = source_root / "public" / name
            for filename, expected in row71["public"].items():
                if digest(public / filename) != expected:
                    raise ValueError("cycle10 cycle5 public replay changed")
            if (
                digest(source_root / "private" / name / "revised-recipient-traces.jsonl")
                != row71["private_traces_sha256"]
            ):
                raise ValueError("cycle10 cycle5 private trace provenance changed")
            for filename, expected in read_json(directory / row["audit"])["public_stream_sha256"].items():
                if digest(public / filename) != expected:
                    raise ValueError("cycle10 public stream changed")
            with (
                np.load(source71, allow_pickle=False) as old,
                np.load(directory / row["matrix"], allow_pickle=False) as new,
            ):
                if (
                    old["X"].shape != (30000, 71)
                    or new["X"].shape != (30000, 85)
                    or not np.array_equal(new["X"][:, :71], old["X"], equal_nan=True)
                    or not np.array_equal(new["observed_labels"], new["is_fraud"])
                    or set(new["part"].tolist()) != {"train"}
                    or any(
                        not np.array_equal(new[key], old[key])
                        for key in ("observed_labels", "is_fraud", "part", "event_ids", "case_ids")
                    )
                ):
                    raise ValueError("cycle10 appended data, labels or full train split changed")
    return registered, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", nargs=5, metavar=("CYCLE7", "CYCLE8", "CYCLE9", "OLD_H3", "OUTPUT"))
    parser.add_argument("--verify-registration", type=Path)
    parser.add_argument("--generate", nargs=2, metavar=("OUTPUT", "DATASET_ID"))
    parser.add_argument("--freeze-generation", type=Path)
    parser.add_argument("--project", nargs=3, metavar=("OUTPUT", "WORLD", "DATASET_ID"))
    parser.add_argument("--finish-preparation", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.register:
        result = register(*(Path(value) for value in args.register))
    elif args.verify_registration:
        verify_registration(args.verify_registration, full_parent=True)
        result = {"verified": True}
    elif args.generate:
        result = generate_one(Path(args.generate[0]), args.generate[1])
    elif args.freeze_generation:
        result = freeze_generation(args.freeze_generation)
    elif args.project:
        result = project_one(Path(args.project[0]), args.project[1], args.project[2])
    elif args.finish_preparation:
        result = finish_preparation(args.finish_preparation)
    elif args.verify:
        verify_preparation(args.verify)
        result = {"verified": True}
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
