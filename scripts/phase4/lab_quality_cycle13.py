"""Materialize a frozen public instruction-verification observation world."""

import argparse
import ast
import copy
import json
import shutil
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json, read_jsonl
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
from scripts.phase4.lab_quality_instruction import (
    INSTRUCTION_FEATURE_NAMES,
    make_instruction_world,
    project_instruction_observations,
)
from scripts.phase4.lab_quality_report_density import project_report_density

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle13.json"
_SEED_SOURCES = tuple(
    dict.fromkeys(
        (
            "scripts/phase4/lab_quality_cycle13.py",
            "scripts/phase4/lab_quality_cycle13_fit.py",
            "scripts/phase4/lab_quality_cycle13_supervise.py",
            "scripts/phase4/lab_quality_cycle11_heads.py",
            "scripts/phase4/test_lab_quality_cycle13.py",
            "scripts/phase4/lab_quality_cycle13_sensitivity.py",
            "scripts/phase4/test_lab_quality_cycle13_sensitivity.py",
            "scripts/phase4/lab_quality_instruction.py",
            "scripts/phase4/test_lab_quality_instruction.py",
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


def _source_closure(seeds):
    """Include every statically imported repository module in the frozen snapshot."""
    pending = list(seeds)
    found = set()
    while pending:
        name = pending.pop()
        if name in found:
            continue
        path = ROOT / name
        if not path.is_file():
            raise ValueError(f"cycle13 source missing: {name}")
        found.add(name)
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            modules = (
                [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else []
            )
            for module in modules:
                if module.split(".")[0] not in {"scripts", "safeflow"}:
                    continue
                candidate = module.replace(".", "/") + ".py"
                if (ROOT / candidate).is_file():
                    pending.append(candidate)
                parts = module.split(".")
                for end in range(1, len(parts) + 1):
                    init = "/".join(parts[:end]) + "/__init__.py"
                    if (ROOT / init).is_file():
                        pending.append(init)
    return tuple(sorted(found))


SOURCE_FILES = _source_closure(_SEED_SOURCES)
FEATURE_WIDTH = 85 + len(INSTRUCTION_FEATURE_NAMES)
TRAINING_WORLDS = WORLDS[:5]
OBSERVATION_ONLY_WORLDS = frozenset(
    {
        "quarter_manager_device_rotation",
        "delayed_noisy_reports",
        "more_stolen_keys",
        "all_receiver_devices_fresh",
        "all_reports_unavailable",
    }
)
DATA_FILES = ("X", "observed_labels", "is_fraud", "part", "event_ids", "case_ids")


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def candidate_plan(protocol):
    """Accept at most three predeclared channel ablations, retaining head routing."""
    candidates = protocol.get("candidates", [])
    if not 1 <= len(candidates) <= 3:
        raise ValueError("cycle13 requires one to three fixed candidates")
    plans = {}
    for item in candidates:
        name, indices = item.get("name"), item.get("selected_indices")
        if (
            not isinstance(name, str)
            or not name
            or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in name)
            or name in plans
            or not isinstance(indices, list)
            or indices[:85] != list(range(85))
            or any(type(index) is not int or index < 0 or index >= FEATURE_WIDTH for index in indices)
            or indices != sorted(set(indices))
            or len(indices) <= 85
            or item.get("paired_baseline") != "heads_85_xgb"
            or item.get("maximum_outer_fit_attempts") != 1
            or item.get("maximum_inner_classifier_fits") != 2
        ):
            raise ValueError("cycle13 invalid fixed candidate or public-column selection")
        plans[name] = item
    primary = protocol.get("primary_candidate")
    if primary not in plans or plans[primary]["selected_indices"] != list(range(FEATURE_WIDTH)):
        raise ValueError("cycle13 primary must be the predeclared combined arm")
    return plans


def _check_protocol(protocol):
    candidate_plan(protocol)
    if (
        protocol["status"] != "prefit_frozen_before_projection"
        or protocol["feature_width"] != FEATURE_WIDTH
        or tuple(protocol["new_feature_names"]) != INSTRUCTION_FEATURE_NAMES
        or tuple(protocol["training_worlds"]) != TRAINING_WORLDS
        or tuple(protocol["worlds"]) != WORLDS
        or protocol["source"]["instruction_source_sha256"] != digest(ROOT / "scripts/phase4/lab_quality_instruction.py")
    ):
        raise ValueError("cycle13 feature schema, source, worlds or fit schedule changed")


def _parents(cycle7, cycle8, cycle12, protocol):
    cycle7, cycle8, cycle12 = (Path(path).resolve() for path in (cycle7, cycle8, cycle12))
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
        "cycle12_selection_sha256": digest(cycle12 / "selection.json"),
    }
    if any(source[name] != value for name, value in observed.items()):
        raise ValueError("cycle13 frozen parent artifact changed")
    baseline = read_json(cycle8 / "candidates/heads_85_xgb/manifest.json")
    if (
        parent8 != cycle7
        or set(index7) != set(WORLDS)
        or len(frozen7["feature_names"]) != 85
        or read_json(cycle8 / "selection.json")["selected"] is not None
        or read_json(cycle12 / "selection.json")["selected"] is not None
        or read_json(cycle8 / "resources-fit-heads_85_xgb.json")["status"] != "succeeded"
        or digest(cycle8 / "candidates/heads_85_xgb/pipeline.joblib") != baseline["pipeline_sha256"]
    ):
        raise ValueError("cycle13 baseline, prior negative result or public worlds changed")
    cycle5 = Path(frozen7["cycle5_path"])
    if digest(cycle5 / "fit-preregistration.json") != frozen7["cycle5_fit_preregistration_sha256"]:
        raise ValueError("cycle13 cycle5 source changed")
    return cycle7, cycle8, cycle12, cycle5, frozen7


def register(cycle7, cycle8, cycle12, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle13 requires a fresh output directory")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    cycle7, cycle8, cycle12, cycle5, frozen7 = _parents(cycle7, cycle8, cycle12, protocol)
    output.mkdir(parents=True)
    (output / "worlds").mkdir()
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle13.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    record = {
        "status": "registered_before_any_cycle13_projection_or_fit",
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "cycle7_path": str(cycle7),
        "cycle8_path": str(cycle8),
        "cycle12_path": str(cycle12),
        "cycle5_path": str(cycle5),
        "feature_names": [*frozen7["feature_names"], *INSTRUCTION_FEATURE_NAMES],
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
        or len(registered["feature_names"]) != FEATURE_WIDTH
        or tuple(registered["feature_names"][85:]) != INSTRUCTION_FEATURE_NAMES
        or registered["versions"] != _versions()
    ):
        raise ValueError("cycle13 registered protocol, feature source or runtime changed")
    for name, expected in registered["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError(f"cycle13 source snapshot changed: {name}")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle13.json") != registered["protocol_sha256"]:
        raise ValueError("cycle13 protocol snapshot changed")
    if full_parent:
        _parents(*(registered[f"cycle{number}_path"] for number in (7, 8, 12)), protocol)
    return registered, protocol


def load_saved_85(source85, events, logins, reports):
    """Read only aligned frozen arrays; never regenerate the historical baseline."""
    with np.load(source85, allow_pickle=False) as saved:
        if saved["X"].shape != (len(events), 85) or saved["event_ids"].tolist() != [row["event_id"] for row in events]:
            raise ValueError("cycle13 saved 85-column event parity changed")
        density = project_report_density(events, logins, reports)
        if not np.array_equal(saved["X"][:, 71:85], density):
            raise ValueError("cycle13 saved public density parity changed")
        values = {name: saved[name].copy() for name in DATA_FILES}
        if any(len(value) != len(events) for value in values.values()):
            raise ValueError("cycle13 saved arrays are not aligned")
        return values


def append_instruction_features(source85, events, logins, reports, journal, destination):
    values = load_saved_85(source85, events, logins, reports)
    appended = project_instruction_observations(events, journal)
    if appended.shape != (len(events), len(INSTRUCTION_FEATURE_NAMES)) or not np.isfinite(appended).all():
        raise ValueError("cycle13 instruction feature shape or finite contract changed")
    values["X"] = np.concatenate((values["X"], appended), axis=1)
    np.savez_compressed(destination, **values)
    return {
        "rows": len(events),
        "old_85_preserved": True,
        "old_density_14_exact": True,
        "new_feature_names": list(INSTRUCTION_FEATURE_NAMES),
        "public_events": len(events),
        "public_instruction_records": len(journal),
    }


def _reconcile_case_targets(events, case_by_event, original_plans):
    """Carry cycle5's public recipient retargeting into prepayment plans."""
    targets = {}
    for event in events:
        case = case_by_event[event["event_id"]]
        target = event["target_account_id"]
        if case in targets and targets[case] != target:
            raise ValueError("a case has multiple public recipient accounts")
        targets[case] = target
    revised = []
    changed = 0
    for original in original_plans:
        plan = copy.deepcopy(original)
        public = plan["public"]
        case = public["case_id"]
        if case not in targets:
            raise ValueError("case plan lacks a public payment")
        target = targets[case]
        if public["target_account_id"] != target:
            changed += 1
            public["target_account_id"] = target
            beneficiary = [action for action in public["actions"] if action["kind"] == "beneficiary_registration"]
            if len(beneficiary) != 1:
                raise ValueError("retargeted case lacks a unique beneficiary action")
            beneficiary[0]["subject_id"] = target
        revised.append(plan)
    if {plan["public"]["case_id"] for plan in revised} != set(targets):
        raise ValueError("public payment cases and prepayment plans differ")
    return revised, changed


def _plan_source(cycle5, original5, kind, row5):
    """Resolve the archived H3 source or cycle5's independent single-use world."""
    if kind == "single_use_recipients":
        return original5 / row5["source_path"]
    return Path(read_json(cycle5 / "preregistration.json")["h3_source"]) / row5["source_path"]


def _plan_record(cycle5, kind, row5):
    """Use nominal case plans for stress rows that change observations only."""
    if "source_path" in row5 and "source_hashes" in row5:
        return row5
    if kind not in OBSERVATION_ONLY_WORLDS:
        raise ValueError("cycle13 source-less world is not observation-only")
    matches = [row for row in read_json(cycle5 / "paired-datasets.json") if row["dataset_id"] == row5["dataset_id"]]
    if len(matches) != 1 or "source_path" not in matches[0] or "source_hashes" not in matches[0]:
        raise ValueError("cycle13 observation-only source cannot be paired")
    return matches[0]


def load_public_inputs(cycle7, cycle5, kind, row7):
    """Load a hash-checked paired public source for projection or sensitivity controls.

    The caller must verify the registered parent chain before using its rows.
    This loader independently rechecks matrix, observation and plan file hashes.
    """
    cycle7, cycle5 = Path(cycle7), Path(cycle5)
    if kind not in WORLDS:
        raise ValueError("cycle13 unregistered world")
    original7 = cycle7 / "worlds" / kind
    original5 = _world_source(cycle5, kind)
    matches = [row for row in _world_records(original5, kind) if row["dataset_id"] == row7["dataset_id"]]
    if len(matches) != 1:
        raise ValueError("cycle13 parent dataset must be unique")
    row5 = matches[0]
    if row7["source_matrix_sha256"] != row5["matrix_sha256"]:
        raise ValueError("cycle13 parent 71/85 lineage differs")
    source85 = original7 / row7["matrix"]
    if digest(source85) != row7["matrix_sha256"]:
        raise ValueError("cycle13 frozen 85-column matrix changed")
    events, logins, reports = _public_inputs(cycle5, original5, kind, row5)
    arrays = load_saved_85(source85, events, logins, reports)
    plan_record = _plan_record(cycle5, kind, row5)
    source = _plan_source(cycle5, original5, kind, plan_record)
    for filename in ("case-plans.jsonl", "world.json"):
        if digest(source / filename) != plan_record["source_hashes"][filename]:
            raise ValueError(f"cycle13 original plan changed: {kind}:{row7['dataset_id']}:{filename}")
    case_ids = dict(zip(arrays["event_ids"].tolist(), arrays["case_ids"].tolist(), strict=True))
    plans, changed = _reconcile_case_targets(events, case_ids, read_jsonl(source / "case-plans.jsonl"))
    return {
        "source85": source85,
        "events": events,
        "logins": logins,
        "reports": reports,
        "case_ids": case_ids,
        "plans": plans,
        "world": read_json(source / "world.json"),
        "provenance": {
            "retargeted_count": changed,
            "plan_sha256": plan_record["source_hashes"]["case-plans.jsonl"],
            "world_sha256": plan_record["source_hashes"]["world.json"],
            "source85_sha256": row7["matrix_sha256"],
        },
    }


def prepare_world(output, kind):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output)
    if kind not in WORLDS:
        raise ValueError("cycle13 unregistered world")
    cycle7, cycle5 = Path(registered["cycle7_path"]), Path(registered["cycle5_path"])
    rows7 = read_json(cycle7 / "worlds" / kind / "datasets.json")
    destination = output / "worlds" / kind
    if destination.exists():
        raise ValueError("cycle13 world already attempted")
    for subdir in ("matrices", "audits", "instruction-journals"):
        (destination / subdir).mkdir(parents=True)
    prepared = []
    for row7 in rows7:
        name = row7["dataset_id"]
        inputs = load_public_inputs(cycle7, cycle5, kind, row7)
        journal, generation_audit = make_instruction_world(
            inputs["events"], inputs["case_ids"], inputs["plans"], inputs["world"], **protocol["instruction_world"]
        )
        journal_path = destination / "instruction-journals" / f"{name}.jsonl"
        write_jsonl(journal_path, journal)
        matrix = destination / "matrices" / f"{name}.npz"
        audit = append_instruction_features(
            inputs["source85"], inputs["events"], inputs["logins"], inputs["reports"], journal, matrix
        )
        audit.update(
            generation=generation_audit,
            retargeted_plan_count=inputs["provenance"]["retargeted_count"],
            prepayment_plan_sha256=inputs["provenance"]["plan_sha256"],
            world_registry_source_sha256=inputs["provenance"]["world_sha256"],
            instruction_journal_sha256=digest(journal_path),
            world=kind,
            dataset_id=name,
            source85_sha256=row7["matrix_sha256"],
        )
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
                "journal": journal_path.relative_to(destination).as_posix(),
                "journal_sha256": digest(journal_path),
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
        raise ValueError("cycle13 preparation already frozen")
    index = {}
    for kind in WORLDS:
        path = output / "worlds" / kind / "datasets.json"
        rows = read_json(path)
        expected = 2 if kind == "single_use_recipients" else 6
        if len(rows) != expected:
            raise ValueError("cycle13 world group count differs")
        index[kind] = {"groups": expected, "datasets_index_sha256": digest(path)}
    write_json(output / "worlds-index.json", index)
    return verify_preparation(output)[1]


def verify_preparation(output):
    output = Path(output).resolve()
    registered, _ = verify_registration(output, full_parent=True)
    index = read_json(output / "worlds-index.json")
    if set(index) != set(WORLDS):
        raise ValueError("cycle13 world set incomplete")
    cycle7 = Path(registered["cycle7_path"])
    for kind in WORLDS:
        root = output / "worlds" / kind
        if digest(root / "datasets.json") != index[kind]["datasets_index_sha256"]:
            raise ValueError("cycle13 world index changed")
        rows = read_json(root / "datasets.json")
        parent_rows = read_json(cycle7 / "worlds" / kind / "datasets.json")
        expected = 2 if kind == "single_use_recipients" else 6
        if len(rows) != expected or index[kind]["groups"] != expected:
            raise ValueError("cycle13 group count changed")
        for row, parent in zip(rows, parent_rows, strict=True):
            if (
                row["dataset_id"] != parent["dataset_id"]
                or row["source85_sha256"] != parent["matrix_sha256"]
                or digest(root / row["matrix"]) != row["matrix_sha256"]
                or digest(root / row["journal"]) != row["journal_sha256"]
                or digest(root / row["audit"]) != row["audit_sha256"]
            ):
                raise ValueError(f"cycle13 material changed: {kind}:{row['dataset_id']}")
    return registered, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", nargs=4, metavar=("CYCLE7", "CYCLE8", "CYCLE12", "OUTPUT"))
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
