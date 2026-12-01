"""Append public age-matched report density to frozen cycle-5 worlds."""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import (
    ROOT,
    _overlay_parameters,
    read_json,
    read_jsonl,
)
from scripts.phase4.lab_quality_cycle5_fit import _verify_fit_freeze
from scripts.phase4.lab_quality_cycle6 import verify_freeze as verify_cycle6_freeze
from scripts.phase4.lab_quality_receiver_graph import (
    make_receiver_observations,
    project_receiver_graph,
)
from scripts.phase4.lab_quality_report_density import (
    REPORT_DENSITY_FEATURE_NAMES,
    project_report_density,
)

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle7.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle7.py",
    "scripts/phase4/lab_quality_cycle7_fit.py",
    "scripts/phase4/lab_quality_cycle7_supervise.py",
    "scripts/phase4/lab_quality_report_density.py",
    "scripts/phase4/test_lab_quality_report_density.py",
    "scripts/phase4/lab_quality_cycle6.py",
)
WORLDS = (
    "nominal", "increased_mixed_use", "quarter_manager_device_rotation",
    "delayed_noisy_reports", "more_stolen_keys", "single_use_recipients",
    "pure_h3_role_exclusive", "all_receiver_devices_fresh",
    "all_reports_unavailable",
)
PUBLIC_SAVED_WORLDS = {
    "nominal", "increased_mixed_use", "single_use_recipients",
    "pure_h3_role_exclusive",
}


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def _parent(cycle5, cycle6, protocol):
    cycle5 = Path(cycle5).resolve()
    cycle6 = Path(cycle6).resolve()
    frozen5, records, stress, fit5 = _verify_fit_freeze(cycle5)
    verified6 = verify_cycle6_freeze(cycle6)
    if verified6[0] != cycle5:
        raise ValueError("cycle7 cycle6 baseline references another cycle5 source")
    source = protocol["source"]
    if (frozen5["protocol_sha256"] != source["cycle5_protocol_sha256"]
            or digest(cycle5 / "paired-datasets.json") != source["cycle5_primary_index_sha256"]
            or digest(cycle5 / "development-stress/stress-index.json") !=
            source["cycle5_stress_index_sha256"]
            or digest(cycle6 / "selection.json") != source["cycle6_selection_sha256"]
            or source["report_density_source_sha256"] !=
            digest(ROOT / "scripts/phase4/lab_quality_report_density.py")):
        raise ValueError("cycle7 source lineage or density source changed")
    selected6 = read_json(cycle6 / "selection.json")
    if selected6["selected"] is not None or selected6["status"] != "no_development_quality_candidate_final_closed":
        raise ValueError("cycle7 requires the exact negative cycle6 result")
    for name, expected in source["cycle6_baseline_manifest_sha256"].items():
        if digest(cycle6 / "candidates" / name / "manifest.json") != expected:
            raise ValueError("cycle7 paired cycle6 baseline changed")
    if (tuple(protocol["worlds"]) != WORLDS
            or protocol["training_worlds"] != list(WORLDS[:5])
            or len(REPORT_DENSITY_FEATURE_NAMES) != 14):
        raise ValueError("cycle7 worlds or appended feature schema changed")
    return cycle5, cycle6, records


def _world_source(cycle5, kind):
    return cycle5 if kind == "nominal" else cycle5 / "development-stress" / kind


def _world_records(root, kind):
    return read_json(root / ("paired-datasets.json" if kind == "nominal" else "datasets.json"))


def _public_inputs(cycle5, root, kind, record):
    name = record["dataset_id"]
    if kind in PUBLIC_SAVED_WORLDS:
        public = root / "public" / name
        for filename in ("events.jsonl", "receiver-logins.jsonl", "receiver-reports.jsonl"):
            if digest(public / filename) != record["public"][filename]:
                raise ValueError(f"cycle7 saved public stream changed: {kind}:{name}:{filename}")
        return (read_jsonl(public / "events.jsonl"),
                read_jsonl(public / "receiver-logins.jsonl"),
                read_jsonl(public / "receiver-reports.jsonl"))
    primary = next(row for row in read_json(cycle5 / "paired-datasets.json")
                   if row["dataset_id"] == name)
    public = cycle5 / "public" / name
    events = read_jsonl(public / "events.jsonl")
    if digest(public / "events.jsonl") != primary["public"]["events.jsonl"]:
        raise ValueError("cycle7 primary public payments changed")
    traces_path = cycle5 / "private" / name / "revised-recipient-traces.jsonl"
    if digest(traces_path) != primary["private_traces_sha256"]:
        raise ValueError("cycle7 receiver-manager source changed")
    source = Path(read_json(cycle5 / "preregistration.json")["h3_source"]) / primary["source_path"]
    for filename in ("truth.jsonl", "world.json"):
        if digest(source / filename) != primary["source_hashes"][filename]:
            raise ValueError("cycle7 report-generation source changed")
    truth = read_jsonl(source / "truth.jsonl")
    world = read_json(source / "world.json")
    clients = {row["account_id"]: row["client_id"] for row in world["accounts"]}
    receiver_config = _overlay_parameters(read_json(CYCLE5_PROTOCOL), kind)[1]
    logins, reports, _ = make_receiver_observations(
        events, truth, read_jsonl(traces_path), client_by_account=clients,
        seed=receiver_config["seed"],
        login_coverage=receiver_config["login_coverage_per_account"],
        report_coverage=receiver_config["report_coverage_per_account"],
        fraud_report_probability=receiver_config["fraud_case_report_probability"],
        lawful_report_probability=receiver_config["lawful_case_false_report_probability"],
        min_report_delay_hours=receiver_config["minimum_report_delay_hours"],
        max_report_delay_hours=receiver_config["maximum_report_delay_hours"],
        report_seed=receiver_config.get("report_seed"),
        manager_rotation_fraction=receiver_config.get("manager_rotation_fraction", 0.0),
        manager_rotation_seed=receiver_config.get("manager_rotation_seed", 0),
    )
    return events, logins, reports


def _materialize_one(cycle5, output, kind, record):
    root = _world_source(cycle5, kind)
    name = record["dataset_id"]
    matrix_path = root / record["matrix"]
    if digest(matrix_path) != record["matrix_sha256"]:
        raise ValueError(f"cycle7 source matrix changed: {kind}:{name}")
    events, logins, reports = _public_inputs(cycle5, root, kind, record)
    expected_receiver = project_receiver_graph(events, logins, reports)
    appended = project_report_density(events, logins, reports)
    if appended.shape != (len(events), 14) or not np.isfinite(appended).all():
        raise ValueError("cycle7 public report density shape or finite contract changed")
    with np.load(matrix_path, allow_pickle=False) as saved:
        if (saved["X"].shape != (len(events), 71)
                or saved["event_ids"].tolist() != [row["event_id"] for row in events]
                or not np.array_equal(saved["X"][:, 65:71], expected_receiver)):
            raise AssertionError(f"cycle7 reconstructed receiver history differs: {kind}:{name}")
        matrix = np.concatenate((saved["X"], appended), axis=1)
        destination = output / "worlds" / kind / "matrices" / f"{name}.npz"
        np.savez_compressed(destination, X=matrix,
                            observed_labels=saved["observed_labels"],
                            is_fraud=saved["is_fraud"], part=saved["part"],
                            event_ids=saved["event_ids"], case_ids=saved["case_ids"])
        parts = {part: int(np.sum(saved["part"] == part))
                 for part in ("train", "validation", "test", "stress", "excluded")}
    audit_path = output / "worlds" / kind / "audits" / f"{name}.json"
    write_json(audit_path, {
        "world": kind, "dataset_id": name, "rows": len(events),
        "part_counts": parts, "old_receiver_6_exact": True,
        "old_71_preserved": True, "new_features": list(REPORT_DENSITY_FEATURE_NAMES),
        "public_events": len(events), "public_receiver_logins": len(logins),
        "available_complaint_records": len(reports),
        "nonzero_new_feature_rows": int(np.count_nonzero(np.any(appended != 0, axis=1))),
        "no_private_truth_entered_projection": True,
    })
    return {"dataset_id": name, "prevalence": record["prevalence"],
            "seed": record["seed"], "source_matrix_sha256": record["matrix_sha256"],
            "matrix": destination.relative_to(output / "worlds" / kind).as_posix(),
            "matrix_sha256": digest(destination),
            "audit": audit_path.relative_to(output / "worlds" / kind).as_posix(),
            "audit_sha256": digest(audit_path)}


def prepare(cycle5, cycle6, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle7 preparation requires a fresh output directory")
    protocol = read_json(PROTOCOL)
    cycle5, cycle6, primary = _parent(cycle5, cycle6, protocol)
    output.mkdir(parents=True)
    (output / "worlds").mkdir()
    (output / "source-snapshot").mkdir()
    frozen = {"protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
              "cycle5_path": str(cycle5), "cycle6_path": str(cycle6),
              "cycle5_fit_preregistration_sha256": digest(cycle5 / "fit-preregistration.json"),
              "cycle6_selection_sha256": digest(cycle6 / "selection.json"),
              "environment": runtime_context(),
              "feature_names": [*read_json(cycle5 / "preregistration.json")["feature_names"],
                                *REPORT_DENSITY_FEATURE_NAMES],
              "status": "registered_before_any_cycle7_fit"}
    write_json(output / "preregistration.json", frozen)
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle7.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    index = {}
    for kind in WORLDS:
        root = _world_source(cycle5, kind)
        directory = output / "worlds" / kind
        directory.mkdir()
        for subdir in ("matrices", "audits"):
            (directory / subdir).mkdir()
        values = []
        for record in _world_records(root, kind):
            values.append(_materialize_one(cycle5, output, kind, record))
            write_json(directory / "progress.json", values)
        write_json(directory / "datasets.json", values)
        index[kind] = {"datasets_index_sha256": digest(directory / "datasets.json"),
                       "groups": len(values)}
        print(f"prepared cycle7 {kind}: {len(values)} groups", flush=True)
    write_json(output / "worlds-index.json", index)
    return index


def verify_preparation(output):
    output = Path(output).resolve()
    frozen = read_json(output / "preregistration.json")
    if frozen["protocol_sha256"] != digest(PROTOCOL) or frozen["source_sha256"] != source_hashes():
        raise ValueError("cycle7 protocol or code changed after preparation")
    for name, expected in frozen["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError("cycle7 source snapshot changed")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle7.json") != frozen["protocol_sha256"]:
        raise ValueError("cycle7 protocol snapshot changed")
    _parent(frozen["cycle5_path"], frozen["cycle6_path"], read_json(PROTOCOL))
    if (digest(Path(frozen["cycle5_path"]) / "fit-preregistration.json") !=
            frozen["cycle5_fit_preregistration_sha256"]
            or digest(Path(frozen["cycle6_path"]) / "selection.json") !=
            frozen["cycle6_selection_sha256"]):
        raise ValueError("cycle7 parent source changed")
    index = read_json(output / "worlds-index.json")
    if set(index) != set(WORLDS) or len(frozen["feature_names"]) != 85:
        raise ValueError("cycle7 worlds or 85-feature schema incomplete")
    for kind, entry in index.items():
        root = output / "worlds" / kind
        if digest(root / "datasets.json") != entry["datasets_index_sha256"]:
            raise ValueError(f"cycle7 {kind} index changed")
        rows = read_json(root / "datasets.json")
        expected = 2 if kind == "single_use_recipients" else 6
        if len(rows) != expected or entry["groups"] != expected:
            raise ValueError(f"cycle7 {kind} group count changed")
        for row in rows:
            if (digest(root / row["matrix"]) != row["matrix_sha256"]
                    or digest(root / row["audit"]) != row["audit_sha256"]):
                raise ValueError(f"cycle7 {kind}:{row['dataset_id']} material changed")
    return frozen, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", nargs=3, metavar=("CYCLE5", "CYCLE6", "OUTPUT"))
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.prepare:
        result = prepare(*(Path(value) for value in args.prepare))
    elif args.verify:
        result = verify_preparation(args.verify)[1]
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
