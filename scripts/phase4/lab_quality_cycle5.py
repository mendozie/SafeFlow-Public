"""Prepare paired public confirmation and receiver-history research matrices."""

import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

import numpy as np

from safeflow.access_generator import EpisodePlan, execute_access_plans, truth_for_plans
from safeflow.auth_features import AUTH_EXTRA_NAMES, AUTH_FEATURE_NAMES, auth_feature_rows
from safeflow.auth_generator import AuthGeneratorConfig, generate_auth
from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from scripts.phase2.auth_datasets import save_dataset
from scripts.phase4.lab_quality_confirmation import (
    CONFIRMATION_FEATURE_NAMES,
    make_confirmation_overlay,
)
from scripts.phase4.lab_quality_mixed_receivers import plan_mixed_receivers
from scripts.phase4.lab_quality_receiver_graph import (
    RECEIVER_FEATURE_NAMES,
    make_receiver_observations,
    project_receiver_graph,
)

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle5.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle5.py",
    "scripts/phase4/lab_quality_confirmation.py",
    "scripts/phase4/lab_quality_receiver_graph.py",
    "scripts/phase4/lab_quality_mixed_receivers.py",
    "safeflow/access_generator.py",
    "safeflow/auth_generator.py",
    "safeflow/recipient_generator.py",
    "safeflow/auth_features.py",
    "safeflow/auth_contracts.py",
    "safeflow/contracts.py",
    "safeflow/generator.py",
    "safeflow/replay.py",
    "safeflow/order_ablation.py",
    "safeflow/network_features.py",
    "safeflow/context_features.py",
    "safeflow/features.py",
    "safeflow/telemetry.py",
    "safeflow/observation_projection.py",
    "safeflow/experiment.py",
    "safeflow/research_selection.py",
    "safeflow/evaluation.py",
    "scripts/phase2/access_development.py",
    "scripts/phase2/auth_datasets.py",
    "scripts/phase2/order_development.py",
    "scripts/phase4/issue9_supervisor.py",
    "scripts/phase4/lab_quality_cycle5_fit.py",
    "scripts/phase4/lab_quality_cycle5_supervise.py",
    "scripts/phase4/test_lab_quality_confirmation.py",
    "scripts/phase4/test_lab_quality_receiver_graph.py",
    "scripts/phase4/test_lab_quality_mixed_receivers.py",
    "scripts/phase4/test_lab_quality_cycle5_fit.py",
)
REQUIRED_H3_FILES = (
    "events.jsonl", "truth.jsonl", "case-ids.json", "case-plans.jsonl",
    "recipient-traces.jsonl", "world.json", "auth-logs.jsonl",
    "payment-access-links.jsonl", "observations.jsonl", "matrix.npz", "schema.json",
    "config.json",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def _variant_parameters(protocol, variant):
    mixed = protocol["mixed_use"]
    if variant == "primary":
        return mixed["primary_seed"], mixed["primary_lawful_service_fraction"], mixed["primary_fraud_fraction"]
    if variant == "increased_mixed_use":
        return mixed["stress_seed"], mixed["stress_lawful_service_fraction"], mixed["stress_fraud_fraction"]
    if variant == "pure_h3":
        return mixed["primary_seed"], 0.0, 0.0
    raise ValueError("unknown receiver-world variant")


def _overlay_parameters(protocol, kind):
    confirmation = dict(protocol["transaction_confirmation"])
    receiver = dict(protocol["receiver_telemetry"])
    stress = protocol["development_stress"]
    if kind == "quarter_manager_device_rotation":
        receiver["manager_rotation_fraction"] = stress[kind]["fraction_of_managers"]
        receiver["manager_rotation_seed"] = stress[kind]["seed"]
    elif kind == "delayed_noisy_reports":
        values = stress[kind]
        receiver.update(report_seed=values["seed"],
                        report_coverage_per_account=values["report_coverage_per_account"],
                        fraud_case_report_probability=values["fraud_case_report_probability"],
                        lawful_case_false_report_probability=values["lawful_case_false_report_probability"],
                        minimum_report_delay_hours=values["minimum_report_delay_hours"],
                        maximum_report_delay_hours=values["maximum_report_delay_hours"])
    elif kind == "more_stolen_keys":
        values = stress[kind]
        confirmation.update(attacker_seed=values["seed"],
                            attacker_key_possession_per_source=values[
                                "attacker_key_possession_per_source"])
    elif kind == "all_receiver_devices_fresh":
        receiver.update(manager_rotation_fraction=1.0,
                        manager_rotation_seed=stress["quarter_manager_device_rotation"]["seed"])
    elif kind == "all_reports_unavailable":
        receiver["report_coverage_per_account"] = 0.0
    elif kind != "nominal":
        raise ValueError("unknown cycle5 observable stress")
    return confirmation, receiver


def _audit_slices(events, truth, parts, matrix):
    names = [*AUTH_FEATURE_NAMES, *CONFIRMATION_FEATURE_NAMES, *RECEIVER_FEATURE_NAMES]
    indices = {name: names.index(name) for name in (*CONFIRMATION_FEATURE_NAMES, *RECEIVER_FEATURE_NAMES)}
    first_receiver = []
    seen = set()
    for event in events:
        target = event["target_account_id"]
        first_receiver.append(target not in seen)
        seen.add(target)
    summary = {}
    for part in ("train", "validation", "test"):
        for scenario in ("legitimate", "ato", "social_engineering"):
            selected = np.asarray([p == part and t["scenario"] == scenario
                                   for p, t in zip(parts, truth, strict=True)])
            chosen = matrix[selected]
            key = f"{part}:{scenario}"
            summary[key] = {
                "rows": int(selected.sum()),
                "first_receiver_account_rows": int(np.sum(np.asarray(first_receiver)[selected])),
                "prior_direct_report_rows": int(np.sum(chosen[:, indices["receiver_direct_reports"]] > 0)),
                "prior_linked_report_rows": int(np.sum(chosen[:, indices["receiver_linked_reports"]] > 0)),
                "confirmation_invalid_or_missing_rows": int(np.sum(
                    (chosen[:, indices["confirmation_invalid"]]
                     + chosen[:, indices["confirmation_missing"]]) > 0)),
                "receiver_device_degree_p50_p90_p99_max": [
                    float(value) for value in np.quantile(
                        chosen[:, indices["receiver_max_device_degree"]],
                        (0.5, 0.9, 0.99, 1.0),
                    )
                ] if len(chosen) else None,
            }
    return summary


def materialize_group(h3, output, record, protocol, variant, overlay_kind="nominal"):
    source = h3 / record["path"]
    for name in REQUIRED_H3_FILES:
        if digest(source / name) != record["file_hashes"][name]:
            raise ValueError(f"H3 file hash mismatch: {record['dataset_id']}:{name}")
    if read_json(source / "schema.json")["feature_names"] != list(AUTH_FEATURE_NAMES):
        raise ValueError("H3 61-column public schema changed")
    original_events, truth = read_jsonl(source / "events.jsonl"), read_jsonl(source / "truth.jsonl")
    world = read_json(source / "world.json")
    plans, traces = read_jsonl(source / "case-plans.jsonl"), read_jsonl(source / "recipient-traces.jsonl")
    clients = {row["account_id"]: row["client_id"] for row in world["accounts"]}
    seed, lawful, fraud = _variant_parameters(protocol, variant)
    revised_plans, revised_traces, mixed_audit = plan_mixed_receivers(
        plans, traces, clients, seed=seed, lawful_fraction=lawful, fraud_fraction=fraud,
        recent_hours=protocol["mixed_use"]["recent_receipt_hours"],
    )
    private_plans = [EpisodePlan.model_validate(value) for value in revised_plans]
    replay = execute_access_plans(world, [item.public for item in private_plans])
    reproduced_truth = truth_for_plans(replay, private_plans)
    events = [row.model_dump(mode="json") for row in replay.events]
    observations = [row.model_dump(mode="json") for row in replay.observations]
    if ([row["event_id"] for row in original_events] != [row["event_id"] for row in events]
            or [row["event_id"] for row in truth] != [row["event_id"] for row in events]
            or replay.event_case_ids != read_json(source / "case-ids.json")):
        raise AssertionError("mixed replay changed event identity, order or case membership")
    if any(
        any(old[field] != new[field] for field in
            ("source_account_id", "occurred_at", "money", "device_changed"))
        for old, new in zip(original_events, events, strict=True)
    ):
        raise AssertionError("mixed replay changed source payment or device facts")
    if any((reproduced.scenario != saved["scenario"]
            or reproduced.is_fraud != saved["is_fraud"]
            or (str(reproduced.episode_id) if reproduced.episode_id else None) != saved["episode_id"])
           for reproduced, saved in zip(reproduced_truth, truth, strict=True)):
        raise AssertionError("mixed receiver target changed private case truth")
    original_x = np.load(source / "matrix.npz", allow_pickle=False)
    try:
        if original_x["event_ids"].tolist() != [row["event_id"] for row in events]:
            raise AssertionError("archived H3 matrix identity differs")
        if original_x["is_fraud"].tolist() != [int(row["is_fraud"]) for row in truth]:
            raise AssertionError("archived truth differs")
        auth_logs = read_jsonl(source / "auth-logs.jsonl")
        payment_links = read_jsonl(source / "payment-access-links.jsonl")
        if ([link["event_id"] for link in payment_links] != [row["event_id"] for row in events]
                or any(link["source_account_id"] != event["source_account_id"]
                       or link["authenticated_at"] >= event["occurred_at"]
                       for link, event in zip(payment_links, events, strict=True))):
            raise AssertionError("mixed replay changed source payment authentication linkage")
        base_rows = auth_feature_rows(events, observations, auth_logs,
                                      payment_links,
                                      world["timezone_offset_minutes"])
        base = np.asarray([[row[name] for name in AUTH_FEATURE_NAMES] for row in base_rows],
                          dtype=np.float64)
        if not np.array_equal(base[:, -len(AUTH_EXTRA_NAMES):],
                              original_x["X"][:, -len(AUTH_EXTRA_NAMES):], equal_nan=True):
            raise AssertionError("unchanged source authentication changed in mixed replay")
        if variant == "pure_h3" and not np.array_equal(base, original_x["X"], equal_nan=True):
            raise AssertionError("zero-retarget public replay differs from frozen H3 61 columns")
        confirmation_config, receiver_config = _overlay_parameters(protocol, overlay_kind)
        confirmed, confirmation_logs, confirmation_audit = make_confirmation_overlay(
            events, truth, replay.event_case_ids,
            seed=confirmation_config["seed"],
            service_coverage=confirmation_config["service_coverage"],
            owner_key_available=confirmation_config["owner_key_available_per_source_case"],
            attacker_key_possession=confirmation_config["attacker_key_possession_per_source"],
            attacker_seed=confirmation_config.get("attacker_seed"),
        )
        logins, reports, receiver_audit = make_receiver_observations(
            events, truth, revised_traces, client_by_account=clients,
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
        receiver = project_receiver_graph(events, logins, reports)
        matrix = np.concatenate((base, confirmed, receiver), axis=1)
        if matrix.shape != (len(events), 71):
            raise AssertionError("cycle5 public matrix width differs")
        name = record["dataset_id"]
        matrix_path = output / "matrices" / f"{name}.npz"
        np.savez_compressed(matrix_path, X=matrix, observed_labels=original_x["observed_labels"],
                            is_fraud=original_x["is_fraud"], part=original_x["part"],
                            event_ids=original_x["event_ids"], case_ids=original_x["case_ids"])
        public_path = output / "public" / name
        public_path.mkdir(parents=True)
        for filename, values in (("events.jsonl", events), ("observations.jsonl", observations),
                                 ("receiver-logins.jsonl", logins),
                                 ("receiver-reports.jsonl", reports),
                                 ("confirmation-results.jsonl", confirmation_logs)):
            write_jsonl(public_path / filename, values)
        private_path = output / "private" / name
        private_path.mkdir(parents=True)
        write_jsonl(private_path / "revised-recipient-traces.jsonl", revised_traces)
        audit = {"dataset_id": name, "variant": variant, "overlay_kind": overlay_kind,
                 "mixed_use": mixed_audit,
                 "confirmation": confirmation_audit, "receiver": receiver_audit,
                 "feature_slices": _audit_slices(events, truth, original_x["part"].tolist(), matrix),
                 "case_scenarios": dict(Counter(row["scenario"] for row in truth)),
                 "source_truth_is_separate": True, "private_ids_in_X": False}
        audit_path = output / "audits" / f"{name}.json"
        write_json(audit_path, audit)
        return {"dataset_id": name, "prevalence": record["prevalence"], "seed": record["seed"],
                "variant": variant, "overlay_kind": overlay_kind,
                "source_path": record["path"],
                "source_hashes": {n: record["file_hashes"][n] for n in REQUIRED_H3_FILES},
                "matrix": matrix_path.relative_to(output).as_posix(),
                "matrix_sha256": digest(matrix_path),
                "audit": audit_path.relative_to(output).as_posix(), "audit_sha256": digest(audit_path),
                "public": {p.name: digest(p) for p in public_path.iterdir()},
                "private_traces_sha256": digest(private_path / "revised-recipient-traces.jsonl")}
    finally:
        original_x.close()


def prepare(h3, output, *, variant="primary", one_group=None):
    if output.exists():
        raise ValueError("cycle5 preparation requires a fresh output directory")
    h3 = h3.resolve()
    protocol = read_json(PROTOCOL)
    if digest(h3 / "datasets.json") != protocol["source"]["h3_index_sha256"]:
        raise ValueError("cycle5 H3 dataset index changed")
    groups = [row for row in read_json(h3 / "datasets.json")
              if row["condition"] == "capability"]
    if len(groups) != 6 or {(r["prevalence"], r["seed"]) for r in groups} != {
        (prevalence, seed) for prevalence in ("0.01", "0.05")
        for seed in (83001, 83002, 83003)
    }:
        raise ValueError("six exact H3 capability development groups required")
    if one_group is not None:
        groups = [row for row in groups if row["dataset_id"] == one_group]
        if len(groups) != 1:
            raise ValueError("unknown cycle5 probe group")
    output.mkdir(parents=True)
    for name in ("matrices", "audits", "public", "private", "source-snapshot"):
        (output / name).mkdir()
    registration = {"status": "development_preparation_before_fit",
                    "variant": variant, "one_group_probe": one_group,
                    "protocol_sha256": digest(PROTOCOL),
                    "source_sha256": source_hashes(),
                    "h3_index_sha256": digest(h3 / "datasets.json"),
                    "h3_source": str(h3), "environment": runtime_context(),
                    "feature_names": [*AUTH_FEATURE_NAMES, *CONFIRMATION_FEATURE_NAMES,
                                      *RECEIVER_FEATURE_NAMES]}
    write_json(output / "preregistration.json", registration)
    for name in (*SOURCES, "configs/phase4/lab-quality-cycle5.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    records = []
    for group in groups:
        records.append(materialize_group(h3, output, group, protocol, variant))
        print(f"prepared {group['dataset_id']} variant={variant}", flush=True)
    write_json(output / "paired-datasets.json", records)
    return records


def verify_preparation(output, *, allow_probe=False):
    output = Path(output).resolve()
    frozen = read_json(output / "preregistration.json")
    if (frozen["protocol_sha256"] != digest(PROTOCOL)
            or frozen["source_sha256"] != source_hashes()
            or frozen["h3_index_sha256"] != digest(Path(frozen["h3_source"]) / "datasets.json")):
        raise ValueError("cycle5 protocol, code or H3 index changed after preparation")
    if frozen["one_group_probe"] is not None and not allow_probe:
        raise ValueError("one-group probe cannot supply a fit or full stress")
    for name, expected in frozen["source_sha256"].items():
        if digest(output / "source-snapshot" / name) != expected:
            raise ValueError(f"cycle5 source snapshot changed: {name}")
    if digest(output / "source-snapshot/configs/phase4/lab-quality-cycle5.json") != frozen["protocol_sha256"]:
        raise ValueError("cycle5 protocol snapshot changed")
    records = read_json(output / "paired-datasets.json")
    if len(records) != (1 if allow_probe and frozen["one_group_probe"] else 6):
        raise ValueError("cycle5 requires six exact development groups")
    for record in records:
        if (digest(output / record["matrix"]) != record["matrix_sha256"]
                or digest(output / record["audit"]) != record["audit_sha256"]
                or digest(output / "private" / record["dataset_id"] /
                          "revised-recipient-traces.jsonl") != record["private_traces_sha256"]):
            raise ValueError("cycle5 prepared matrix, audit or private trace changed")
        public_dir = output / "public" / record["dataset_id"]
        if {name: digest(public_dir / name) for name in record["public"]} != record["public"]:
            raise ValueError("cycle5 public records changed")
    if frozen["feature_names"] != [*AUTH_FEATURE_NAMES, *CONFIRMATION_FEATURE_NAMES,
                                   *RECEIVER_FEATURE_NAMES]:
        raise ValueError("cycle5 public schema changed")
    return frozen, records


def _stress_materialize(primary, destination, record, protocol, kind):
    source = Path(read_json(primary / "preregistration.json")["h3_source"]) / record["source_path"]
    for name in ("truth.jsonl", "world.json", "case-ids.json"):
        if digest(source / name) != record["source_hashes"][name]:
            raise ValueError(f"cycle5 stress source changed: {name}")
    events = read_jsonl(primary / "public" / record["dataset_id"] / "events.jsonl")
    truth = read_jsonl(source / "truth.jsonl")
    traces_path = primary / "private" / record["dataset_id"] / "revised-recipient-traces.jsonl"
    if digest(traces_path) != record["private_traces_sha256"]:
        raise ValueError("cycle5 stress receiving-manager source changed")
    traces = read_jsonl(traces_path)
    world = read_json(source / "world.json")
    clients = {row["account_id"]: row["client_id"] for row in world["accounts"]}
    case_ids = read_json(source / "case-ids.json")
    confirmation_config, receiver_config = _overlay_parameters(protocol, kind)
    confirmation, confirmation_logs, confirmation_audit = make_confirmation_overlay(
        events, truth, case_ids, seed=confirmation_config["seed"],
        service_coverage=confirmation_config["service_coverage"],
        owner_key_available=confirmation_config["owner_key_available_per_source_case"],
        attacker_key_possession=confirmation_config["attacker_key_possession_per_source"],
        attacker_seed=confirmation_config.get("attacker_seed"),
    )
    logins, reports, receiver_audit = make_receiver_observations(
        events, truth, traces, client_by_account=clients, seed=receiver_config["seed"],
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
    receiver = project_receiver_graph(events, logins, reports)
    saved_public = primary / "public" / record["dataset_id"]
    if kind == "more_stolen_keys":
        if (logins != read_jsonl(saved_public / "receiver-logins.jsonl")
                or reports != read_jsonl(saved_public / "receiver-reports.jsonl")):
            raise AssertionError("stolen-key stress changed receiver telemetry")
        base_confirm = read_jsonl(saved_public / "confirmation-results.jsonl")
        if any(now != before for now, before, row in
               zip(confirmation_logs, base_confirm, truth, strict=True)
               if row["scenario"] != "ato"):
            raise AssertionError("stolen-key stress changed owner confirmation policy")
    else:
        if confirmation_logs != read_jsonl(saved_public / "confirmation-results.jsonl"):
            raise AssertionError("receiver stress changed confirmation result")
        if kind == "delayed_noisy_reports" and logins != read_jsonl(saved_public / "receiver-logins.jsonl"):
            raise AssertionError("report stress changed receiver login stream")
        if kind in ("quarter_manager_device_rotation", "all_receiver_devices_fresh") \
                and reports != read_jsonl(saved_public / "receiver-reports.jsonl"):
            raise AssertionError("device stress changed complaint stream")
    with np.load(primary / record["matrix"], allow_pickle=False) as base:
        if base["event_ids"].tolist() != [row["event_id"] for row in events]:
            raise AssertionError("stress input event order differs")
        matrix = np.concatenate((base["X"][:, :61], confirmation, receiver), axis=1)
        if kind == "more_stolen_keys" and not np.array_equal(matrix[:, 65:], base["X"][:, 65:]):
            raise AssertionError("stolen-key stress changed receiver features")
        if kind != "more_stolen_keys" and not np.array_equal(matrix[:, 61:65], base["X"][:, 61:65]):
            raise AssertionError("receiver stress changed confirmation features")
        target = destination / "matrices" / f"{record['dataset_id']}.npz"
        np.savez_compressed(target, X=matrix, observed_labels=base["observed_labels"],
                            is_fraud=base["is_fraud"], part=base["part"],
                            event_ids=base["event_ids"], case_ids=base["case_ids"])
        slices = _audit_slices(events, truth, base["part"].tolist(), matrix)
    audit_path = destination / "audits" / f"{record['dataset_id']}.json"
    write_json(audit_path, {"dataset_id": record["dataset_id"], "stress": kind,
                            "confirmation": confirmation_audit, "receiver": receiver_audit,
                            "feature_slices": slices,
                            "revised_receiver_traces_sha256": record["private_traces_sha256"]})
    return {"dataset_id": record["dataset_id"], "prevalence": record["prevalence"],
            "seed": record["seed"], "matrix": target.relative_to(destination).as_posix(),
            "matrix_sha256": digest(target), "audit": audit_path.relative_to(destination).as_posix(),
            "audit_sha256": digest(audit_path)}


def _stress_split(dataset, start_seq, min_scored):
    cases = {}
    for event in dataset.events:
        cases.setdefault(dataset.event_case_ids[str(event.event_id)], []).append(event)
    scored = {str(event.event_id) for values in cases.values()
              if min(event.event_seq for event in values) > start_seq for event in values}
    if len(scored) < min_scored:
        raise ValueError("cycle5 single-use scored group below frozen minimum")
    return {"parts": {"stress": [str(event.event_id) for event in dataset.events
                                 if str(event.event_id) in scored]},
            "excluded": [{"event_id": str(event.event_id),
                          "reason": "history_prefix_or_whole_case_guard"}
                         for event in dataset.events if str(event.event_id) not in scored],
            "first_scored_event_seq_exclusive": start_seq,
            "minimum_scored_rows": min_scored, "whole_case": True}


def prepare_stress(primary):
    primary = Path(primary).resolve()
    frozen, records = verify_preparation(primary)
    protocol = read_json(PROTOCOL)
    output = primary / "development-stress"
    if output.exists() or (primary / "fit-preregistration.json").exists():
        raise ValueError("development stress must be prepared once before any fit")
    output.mkdir()
    write_json(output / "preregistration.json", {
        "primary_preregistration_sha256": digest(primary / "preregistration.json"),
        "protocol_sha256": frozen["protocol_sha256"], "source_sha256": frozen["source_sha256"],
        "status": "all_declared_development_stress_before_fit",
    })
    indexed = {}
    h3 = Path(frozen["h3_source"])
    for kind in ("increased_mixed_use", "quarter_manager_device_rotation",
                 "delayed_noisy_reports", "more_stolen_keys", "all_receiver_devices_fresh",
                 "all_reports_unavailable", "pure_h3_role_exclusive"):
        directory = output / kind
        directory.mkdir()
        for name in ("matrices", "audits", "public", "private"):
            (directory / name).mkdir()
        values = []
        for record in records:
            if kind in ("increased_mixed_use", "pure_h3_role_exclusive"):
                h3_record = next(row for row in read_json(h3 / "datasets.json")
                                 if row["dataset_id"] == record["dataset_id"])
                variant = "increased_mixed_use" if kind == "increased_mixed_use" else "pure_h3"
                values.append(materialize_group(h3, directory, h3_record, protocol, variant))
            else:
                values.append(_stress_materialize(primary, directory, record, protocol, kind))
            write_json(directory / "progress.json", values)
        write_json(directory / "datasets.json", values)
        indexed[kind] = {"datasets_index_sha256": digest(directory / "datasets.json"),
                         "groups": len(values)}
        print(f"prepared cycle5 stress {kind}: {len(values)} groups", flush=True)
    kind = "single_use_recipients"
    directory = output / kind
    directory.mkdir()
    for name in ("datasets", "matrices", "audits", "public", "private"):
        (directory / name).mkdir()
    stress = protocol["development_stress"][kind]
    h3_first = next(row for row in read_json(h3 / "datasets.json")
                    if row["dataset_id"] == "dev-capability-p0.01-seed83001")
    source_config = h3 / h3_first["path"] / "config.json"
    if digest(source_config) != h3_first["file_hashes"]["config.json"]:
        raise ValueError("cycle5 single-use generator base config changed")
    base = read_json(source_config)
    values = []
    for group in stress["groups"]:
        config = AuthGeneratorConfig(**{**base, **stress["generator_overrides"],
                                        "condition": "capability", "seed": group["seed"],
                                        "fraud_ratio": group["fraud_ratio"]})
        generated = generate_auth(config)
        split = _stress_split(generated, stress["history_prefix_attempts"]
                              + stress["whole_case_guard_attempts"],
                              stress["minimum_scored_attempts_per_group"])
        record = save_dataset(directory, group["name"], config.condition, config, generated, split)
        values.append(materialize_group(directory, directory, record, protocol, "primary"))
        write_json(directory / "progress.json", values)
    write_json(directory / "datasets.json", values)
    indexed[kind] = {"datasets_index_sha256": digest(directory / "datasets.json"),
                     "groups": len(values)}
    write_json(output / "stress-index.json", indexed)
    return indexed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--h3", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--variant", choices=("primary", "increased_mixed_use", "pure_h3"),
                        default="primary")
    parser.add_argument("--one-group")
    parser.add_argument("--prepare-stress", type=Path)
    args = parser.parse_args()
    if args.prepare_stress:
        print(json.dumps(prepare_stress(args.prepare_stress), ensure_ascii=False))
    else:
        if args.h3 is None or args.output is None:
            parser.error("--h3 and --output required for group preparation")
        records = prepare(args.h3, args.output, variant=args.variant, one_group=args.one_group)
        print(json.dumps({"prepared_groups": len(records), "variant": args.variant}, ensure_ascii=False))


if __name__ == "__main__":
    main()
