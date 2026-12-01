"""Append causal global report context to the frozen cycle-7 public worlds."""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle5 import SOURCES as CYCLE5_SOURCES
from scripts.phase4.lab_quality_cycle5_fit import _versions
from scripts.phase4.lab_quality_cycle7 import PROTOCOL as CYCLE7_PROTOCOL
from scripts.phase4.lab_quality_cycle7 import (
    WORLDS,
    _public_inputs,
    _world_records,
    _world_source,
)
from scripts.phase4.lab_quality_cycle7_fit import verify_fit_freeze as verify_cycle7_fit_freeze
from scripts.phase4.lab_quality_cycle8_fit import verify_freeze as verify_cycle8_freeze
from scripts.phase4.lab_quality_global_context import (
    GLOBAL_CONTEXT_FEATURE_NAMES,
    project_global_report_context,
)
from scripts.phase4.lab_quality_report_density import project_report_density

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle11.json"
SOURCE_FILES = tuple(
    dict.fromkeys(
        (
            "scripts/phase4/lab_quality_cycle11.py",
            "scripts/phase4/lab_quality_cycle11_fit.py",
            "scripts/phase4/lab_quality_cycle11_supervise.py",
            "scripts/phase4/lab_quality_cycle11_heads.py",
            "scripts/phase4/test_lab_quality_cycle11.py",
            "scripts/phase4/test_lab_quality_cycle11_heads.py",
            "scripts/phase4/lab_quality_global_context.py",
            "scripts/phase4/test_lab_quality_global_context.py",
            "scripts/phase4/lab_quality_cycle8_fit.py",
            "scripts/phase4/lab_quality_confirmation_heads.py",
            "scripts/phase4/lab_quality_cycle7.py",
            "scripts/phase4/lab_quality_cycle7_fit.py",
            "scripts/phase4/lab_quality_cycle6.py",
            "scripts/phase4/lab_quality_report_density.py",
            *CYCLE5_SOURCES,
        )
    )
)
TRAINING_WORLDS = WORLDS[:5]
DATA_FILES = ("X", "observed_labels", "is_fraud", "part", "event_ids", "case_ids")


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def _check_protocol(protocol):
    candidate = protocol["candidate"]
    if (
        protocol["status"] != "prefit_frozen_before_projection"
        or protocol["feature_width"] != 96
        or len(GLOBAL_CONTEXT_FEATURE_NAMES) != 11
        or tuple(protocol["new_feature_names"]) != GLOBAL_CONTEXT_FEATURE_NAMES
        or tuple(protocol["training_worlds"]) != TRAINING_WORLDS
        or tuple(protocol["worlds"]) != WORLDS
        or candidate["name"] != "global_context_96_heads_xgb"
        or candidate["paired_baseline"] != "heads_85_xgb"
        or candidate["maximum_outer_fit_attempts"] != 1
        or candidate["maximum_inner_classifier_fits"] != 2
        or protocol["source"]["global_context_source_sha256"]
        != digest(ROOT / "scripts/phase4/lab_quality_global_context.py")
    ):
        raise ValueError("cycle11 feature schema, source, worlds or fit schedule changed")


def _parents(cycle7, cycle8, cycle10, protocol):
    cycle7, cycle8, cycle10 = (Path(path).resolve() for path in (cycle7, cycle8, cycle10))
    frozen7, index7, _ = verify_cycle7_fit_freeze(cycle7)
    parent8, _, _ = verify_cycle8_freeze(cycle8)
    source = protocol["source"]
    observed = {
        "cycle7_protocol_sha256": digest(CYCLE7_PROTOCOL),
        "cycle7_preregistration_sha256": digest(cycle7 / "preregistration.json"),
        "cycle7_fit_preregistration_sha256": digest(cycle7 / "fit-preregistration.json"),
        "cycle7_worlds_index_sha256": digest(cycle7 / "worlds-index.json"),
        "cycle8_selection_sha256": digest(cycle8 / "selection.json"),
        "paired_cycle8_heads_xgb_manifest_sha256": digest(cycle8 / "candidates/heads_85_xgb/manifest.json"),
        "paired_cycle8_heads_xgb_resource_sha256": digest(cycle8 / "resources-fit-heads_85_xgb.json"),
        "cycle10_selection_sha256": digest(cycle10 / "selection.json"),
    }
    if any(source[name] != value for name, value in observed.items()):
        raise ValueError("cycle11 frozen parent artifact changed")
    baseline = read_json(cycle8 / "candidates/heads_85_xgb/manifest.json")
    if (
        parent8 != cycle7
        or set(index7) != set(WORLDS)
        or len(frozen7["feature_names"]) != 85
        or read_json(cycle8 / "selection.json")["selected"] is not None
        or read_json(cycle10 / "selection.json")["selected"] is not None
        or read_json(cycle8 / "resources-fit-heads_85_xgb.json")["status"] != "succeeded"
        or digest(cycle8 / "candidates/heads_85_xgb/pipeline.joblib") != baseline["pipeline_sha256"]
    ):
        raise ValueError("cycle11 baseline, prior negative result or public worlds changed")
    cycle5 = Path(frozen7["cycle5_path"])
    if digest(cycle5 / "fit-preregistration.json") != frozen7["cycle5_fit_preregistration_sha256"]:
        raise ValueError("cycle11 cycle5 source changed")
    return cycle7, cycle8, cycle10, cycle5, frozen7


def register(cycle7, cycle8, cycle10, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle11 requires a fresh output directory")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    cycle7, cycle8, cycle10, cycle5, frozen7 = _parents(cycle7, cycle8, cycle10, protocol)
    output.mkdir(parents=True)
    (output / "worlds").mkdir()
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle11.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    record = {
        "status": "registered_before_any_cycle11_projection_or_fit",
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "cycle7_path": str(cycle7),
        "cycle8_path": str(cycle8),
        "cycle10_path": str(cycle10),
        "cycle5_path": str(cycle5),
        "feature_names": [*frozen7["feature_names"], *GLOBAL_CONTEXT_FEATURE_NAMES],
        "environment": runtime_context(),
        "versions": _versions(),
    }
    write_json(output / "registration.json", record)
    return record


def verify_registration(output, *, full_parent=False):
    output = Path(output).resolve()
    registered = read_json(output / "registration.json")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    if (
        registered["protocol_sha256"] != digest(PROTOCOL)
        or registered["source_sha256"] != source_hashes()
        or len(registered["feature_names"]) != 96
        or tuple(registered["feature_names"][85:]) != GLOBAL_CONTEXT_FEATURE_NAMES
        or registered["versions"] != _versions()
    ):
        raise ValueError("cycle11 registered protocol, feature source or runtime changed")
    for name, expected in registered["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError(f"cycle11 source snapshot changed: {name}")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle11.json") != registered["protocol_sha256"]:
        raise ValueError("cycle11 protocol snapshot changed")
    if full_parent:
        _parents(*(registered[f"cycle{number}_path"] for number in (7, 8, 10)), protocol)
    return registered, protocol


def append_context_96(source85, events, logins, reports, destination):
    """Keep old columns and identities exact while projecting public context."""
    density = project_report_density(events, logins, reports)
    appended = project_global_report_context(events, reports, density)
    if appended.shape != (len(events), 11) or not np.isfinite(appended).all():
        raise ValueError("cycle11 public context shape or finite contract changed")
    with np.load(source85, allow_pickle=False) as saved:
        if (
            saved["X"].shape != (len(events), 85)
            or saved["event_ids"].tolist() != [row["event_id"] for row in events]
            or not np.array_equal(saved["X"][:, 71:85], density)
        ):
            raise AssertionError("cycle11 saved 85-column public density/event parity changed")
        values = {name: saved[name] for name in DATA_FILES}
        values["X"] = np.concatenate((saved["X"], appended), axis=1)
        np.savez_compressed(destination, **values)
    return {
        "rows": len(events),
        "old_85_preserved": True,
        "old_density_14_exact": True,
        "new_feature_names": list(GLOBAL_CONTEXT_FEATURE_NAMES),
        "nonzero_context_rows": int(np.count_nonzero(np.any(appended != 0, axis=1))),
        "public_events": len(events),
        "public_receiver_logins": len(logins),
        "public_receiver_reports": len(reports),
    }


def prepare_world(output, kind):
    output = Path(output).resolve()
    registered, _ = verify_registration(output)
    if kind not in WORLDS:
        raise ValueError("cycle11 unregistered world")
    cycle7, cycle5 = Path(registered["cycle7_path"]), Path(registered["cycle5_path"])
    original7 = cycle7 / "worlds" / kind
    rows7 = read_json(original7 / "datasets.json")
    original5 = _world_source(cycle5, kind)
    by_id5 = {row["dataset_id"]: row for row in _world_records(original5, kind)}
    destination = output / "worlds" / kind
    if destination.exists():
        raise ValueError("cycle11 world projection already attempted")
    (destination / "matrices").mkdir(parents=True)
    (destination / "audits").mkdir()
    prepared = []
    for row7 in rows7:
        name = row7["dataset_id"]
        row5 = by_id5[name]
        if row7["source_matrix_sha256"] != row5["matrix_sha256"]:
            raise ValueError("cycle11 parent 71/85 lineage differs")
        source85 = original7 / row7["matrix"]
        if digest(source85) != row7["matrix_sha256"]:
            raise ValueError("cycle11 frozen 85-column matrix changed")
        events, logins, reports = _public_inputs(cycle5, original5, kind, row5)
        matrix = destination / "matrices" / f"{name}.npz"
        audit = append_context_96(source85, events, logins, reports, matrix)
        audit.update(world=kind, dataset_id=name, source85_sha256=row7["matrix_sha256"])
        audit_path = destination / "audits" / f"{name}.json"
        write_json(audit_path, audit)
        prepared.append(
            {
                "dataset_id": name,
                "prevalence": row7["prevalence"],
                "seed": row7["seed"],
                "source85_sha256": row7["matrix_sha256"],
                "matrix": matrix.relative_to(destination).as_posix(),
                "matrix_sha256": digest(matrix),
                "audit": audit_path.relative_to(destination).as_posix(),
                "audit_sha256": digest(audit_path),
            }
        )
        write_json(destination / "progress.json", prepared)
    write_json(destination / "datasets.json", prepared)
    return {"world": kind, "groups": len(prepared), "datasets_index_sha256": digest(destination / "datasets.json")}


def finish_preparation(output):
    output = Path(output).resolve()
    verify_registration(output, full_parent=True)
    if (output / "worlds-index.json").exists():
        raise ValueError("cycle11 preparation already frozen")
    index = {}
    for kind in WORLDS:
        path = output / "worlds" / kind / "datasets.json"
        rows = read_json(path)
        expected = 2 if kind == "single_use_recipients" else 6
        if len(rows) != expected:
            raise ValueError("cycle11 world group count differs")
        index[kind] = {"groups": expected, "datasets_index_sha256": digest(path)}
    write_json(output / "worlds-index.json", index)
    return verify_preparation(output)[1]


def verify_preparation(output):
    output = Path(output).resolve()
    registered, _ = verify_registration(output, full_parent=True)
    index = read_json(output / "worlds-index.json")
    if set(index) != set(WORLDS):
        raise ValueError("cycle11 world set incomplete")
    cycle7 = Path(registered["cycle7_path"])
    for kind in WORLDS:
        root = output / "worlds" / kind
        if digest(root / "datasets.json") != index[kind]["datasets_index_sha256"]:
            raise ValueError("cycle11 world index changed")
        rows = read_json(root / "datasets.json")
        parent_rows = read_json(cycle7 / "worlds" / kind / "datasets.json")
        expected = 2 if kind == "single_use_recipients" else 6
        if len(rows) != expected or index[kind]["groups"] != expected:
            raise ValueError("cycle11 group count changed")
        for row, parent in zip(rows, parent_rows, strict=True):
            if (
                row["dataset_id"] != parent["dataset_id"]
                or row["source85_sha256"] != parent["matrix_sha256"]
                or digest(root / row["matrix"]) != row["matrix_sha256"]
                or digest(root / row["audit"]) != row["audit_sha256"]
            ):
                raise ValueError(f"cycle11 material changed: {kind}:{row['dataset_id']}")
    return registered, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", nargs=4, metavar=("CYCLE7", "CYCLE8", "CYCLE10", "OUTPUT"))
    parser.add_argument("--verify-registration", type=Path)
    parser.add_argument("--prepare-world", nargs=2, metavar=("OUTPUT", "WORLD"))
    parser.add_argument("--finish-preparation", type=Path)
    parser.add_argument("--verify-preparation", type=Path)
    args = parser.parse_args()
    if args.register:
        result = register(*(Path(value) for value in args.register))
    elif args.verify_registration:
        verify_registration(args.verify_registration, full_parent=True)
        result = {"verified": True}
    elif args.prepare_world:
        result = prepare_world(Path(args.prepare_world[0]), args.prepare_world[1])
    elif args.finish_preparation:
        result = finish_preparation(args.finish_preparation)
    elif args.verify_preparation:
        result = verify_preparation(args.verify_preparation)[1]
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
