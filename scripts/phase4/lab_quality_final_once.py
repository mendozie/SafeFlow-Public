"""One-time reserved cycle-5 final on 85 public features.

Only a development-and-resource-eligible saved candidate can reserve the ten
groups. The shared lock is written before the first generation. Every score
uses one frozen threshold; no final label can change model selection.
"""

import argparse
import hashlib
import json
import os
import secrets
import sys
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, runtime_context, write_json, write_jsonl
from scripts.phase4.lab_quality_cycle5 import (
    PROTOCOL,
    ROOT,
    materialize_group,
    read_json,
    read_jsonl,
)

REQUIRED_STRESS = (
    "increased_mixed_use",
    "quarter_manager_device_rotation",
    "delayed_noisy_reports",
    "more_stolen_keys",
    "single_use_recipients",
)
FINAL_ROOT = ROOT / ".local/phase4/lab-quality/reserved-final-cycle5-once"
FINAL_LOCK = ROOT / ".local/phase4/lab-quality/reserved-final-cycle5-once.lock"
SUPPORTED_RUNS = {
    "cycle8": ROOT / ".local/phase4/lab-quality/cycle8-20260927",
    "cycle9": ROOT / ".local/phase4/lab-quality/cycle9-20260927",
    "cycle10": ROOT / ".local/phase4/lab-quality/cycle10-20260927",
}
CYCLE10_RECOVERY_HASHES = {
    "original_freeze_fit_report_sha256": "a1e60400e2b834d621c03011a847e54f2852806b86095f1ad946fbbe73b63ebf",
    "original_supervision_summary_sha256": "4bd7a6389d69028f79076f602f13c81b9abb432ed86b6730fb91adc210081ca8",
    "fit_preregistration_sha256": "106225a3df7518f8dd5efefaf4b908a7f13386e18c6c45f56d6fcfaf2531a0e1",
    "registration_sha256": "db3461173b941eb3e27ec8bf43bcc8571747be741afbce6eb72be3911864af74",
    "supervision_registration_sha256": "e19d1fcc3e0bcc2ee1b54b2f31418ce1c409966eaf54d3cf88f2363838fb0c41",
    "continuation_script_sha256": "64242804fea5bbc60f808c855443a279c7d1fcc59870a18e5d64d3970acd7fee",
    "addendum_sha256": "3583edf89dda1f442f7751734f91af3c9a33c3aedb0b3ff9318ab5bf27a7a554",
}
SOURCE_FILES = (
    "scripts/phase4/lab_quality_final_once.py",
    "scripts/phase4/lab_quality_cycle5.py",
    "scripts/phase4/lab_quality_mixed_receivers.py",
    "scripts/phase4/lab_quality_confirmation.py",
    "scripts/phase4/lab_quality_receiver_graph.py",
    "scripts/phase4/lab_quality_report_density.py",
    "scripts/phase4/issue9_supervisor.py",
    "scripts/phase2/auth_datasets.py",
    "scripts/phase2/order_development.py",
    "safeflow/auth_generator.py",
    "safeflow/auth_features.py",
    "safeflow/research_selection.py",
    "safeflow/evaluation.py",
    "configs/phase4/lab-quality-cycle5.json",
)


def whole_case_final_split(dataset, *, history_rows, guard_rows, minimum_scored_rows, expected_rows):
    """Score only cases beginning after the event-sequence history and guard."""
    events = dataset.events
    if (
        len(events) != expected_rows
        or history_rows <= 0
        or guard_rows <= 0
        or history_rows + guard_rows >= expected_rows
    ):
        raise ValueError("final event count or history/guard contract changed")
    ids = [str(event.event_id) for event in events]
    if (
        len(set(ids)) != expected_rows
        or [event.event_seq for event in events] != list(range(1, expected_rows + 1))
        or set(dataset.event_case_ids) != set(ids)
    ):
        raise ValueError("final event identities, sequence or case membership changed")
    cases = {}
    for event in events:
        cases.setdefault(dataset.event_case_ids[str(event.event_id)], []).append(event)
    cutoff = history_rows + guard_rows
    scored = {
        str(event.event_id)
        for members in cases.values()
        if min(member.event_seq for member in members) > cutoff
        for event in members
    }
    if len(scored) < minimum_scored_rows:
        raise ValueError("final scored group below frozen minimum")
    return {
        "parts": {"test": [event_id for event_id in ids if event_id in scored]},
        "excluded": [
            {"event_id": event_id, "reason": "history_guard_or_crossing_case"}
            for event_id in ids
            if event_id not in scored
        ],
        "history_prefix_attempts": history_rows,
        "whole_case_guard_attempts": guard_rows,
        "first_scored_event_seq_exclusive": cutoff,
        "minimum_scored_rows": minimum_scored_rows,
        "whole_case": True,
    }


def reserved_specs(protocol, base_config):
    """Expand only the ten frozen world/prevalence combinations."""
    final = protocol["fresh_final_reserved"]
    names = (
        "new_participants",
        "short_sessions",
        "stronger_attacker",
        "lawful_changes",
        "single_use_recipient",
    )
    worlds = final["worlds"]
    if (
        protocol["protocol_version"] != "lab-quality-cycle5.v2"
        or final["prevalences"] != ["0.01", "0.05"]
        or final["generated_attempts_per_group"] != 42000
        or final["history_prefix_attempts"] != 6000
        or final["whole_case_guard_attempts"] != 4000
        or final["minimum_scored_attempts_per_group"] != 30000
        or [world["name"] for world in worlds] != list(names)
        or [world["seed"] for world in worlds] != list(range(125001, 125006))
    ):
        raise ValueError("reserved ten-group final contract changed")
    specs = []
    for world in worlds:
        overlay = world["overlay"]
        if (
            set(overlay)
            != {
                "mixed_use_seed",
                "lawful_service_fraction",
                "fraud_fraction",
                "confirmation_seed",
                "attacker_key_possession_per_source",
                "receiver_seed",
                "report_coverage",
                "fraud_report_probability",
                "lawful_false_report_probability",
                "report_delay_hours",
                "manager_rotation_fraction",
            }
            or len(overlay["report_delay_hours"]) != 2
        ):
            raise ValueError("reserved final overlay schema changed")
        for prevalence in final["prevalences"]:
            values = {
                **base_config,
                **world["overrides"],
                "generator_version": "generator.v5",
                "condition": "capability",
                "n": 42000,
                "seed": world["seed"],
                "fraud_ratio": prevalence,
            }
            specs.append(
                {
                    "dataset_id": f"fresh-{world['name']}-p{prevalence}-seed{world['seed']}",
                    "world": world["name"],
                    "seed": world["seed"],
                    "prevalence": prevalence,
                    "generator": values,
                    "overlay": deepcopy(overlay),
                }
            )
    if len({row["dataset_id"] for row in specs}) != 10:
        raise ValueError("reserved final dataset IDs collide")
    return specs


def overlay_protocol(protocol, overlay):
    """Apply frozen per-world public overlay values without changing cycle5."""
    result = deepcopy(protocol)
    mixed = result["mixed_use"]
    mixed.update(
        primary_seed=overlay["mixed_use_seed"],
        primary_lawful_service_fraction=overlay["lawful_service_fraction"],
        primary_fraud_fraction=overlay["fraud_fraction"],
    )
    confirmation = result["transaction_confirmation"]
    confirmation.update(
        seed=overlay["confirmation_seed"],
        attacker_key_possession_per_source=overlay["attacker_key_possession_per_source"],
    )
    receiver = result["receiver_telemetry"]
    receiver.update(
        seed=overlay["receiver_seed"],
        report_seed=overlay["receiver_seed"],
        report_coverage_per_account=overlay["report_coverage"],
        fraud_case_report_probability=overlay["fraud_report_probability"],
        lawful_case_false_report_probability=overlay["lawful_false_report_probability"],
        minimum_report_delay_hours=overlay["report_delay_hours"][0],
        maximum_report_delay_hours=overlay["report_delay_hours"][1],
        manager_rotation_fraction=overlay["manager_rotation_fraction"],
        manager_rotation_seed=0,
    )
    return result


def check_development_controls(path, threshold):
    """Recompute all 32 required development groups at one frozen threshold."""
    from safeflow.research_selection import (
        apply_operating_point,
        choose_grouped_operating_point,
        evaluate_acceptance,
    )

    if type(threshold) not in (int, float) or not np.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("finite unit common threshold required")
    controls = {}
    counts = {}
    with np.load(path, allow_pickle=False) as saved:
        for kind in ("nominal", *REQUIRED_STRESS):
            values = {name: saved[f"{kind}_{name}"] for name in ("scores", "labels", "truth", "groups", "event_ids")}
            n = len(values["scores"])
            if (
                n == 0
                or any(len(value) != n for value in values.values())
                or not np.isfinite(values["scores"]).all()
                or np.any((values["scores"] < 0) | (values["scores"] > 1))
                or not set(values["labels"].tolist()) <= {0, 1}
                or not set(values["truth"].tolist()) <= {0, 1}
                or len(set(zip(values["groups"].tolist(), values["event_ids"].tolist(), strict=True))) != n
            ):
                raise ValueError(f"invalid development controls: {kind}")
            groups = sorted(set(values["groups"].tolist()))
            if len(groups) != (2 if kind == "single_use_recipients" else 6):
                raise ValueError(f"development group count changed: {kind}")
            controls[kind] = values
            counts[kind] = len(groups)
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(),
        nominal["scores"].tolist(),
        nominal["groups"].tolist(),
        max_fpr=0.005,
        min_precision=0.50,
    )
    if not choice["feasible"] or choice["threshold"] != threshold:
        raise ValueError("frozen threshold differs from nominal validation selection")
    evaluation = {}
    for kind, values in controls.items():
        decisions = apply_operating_point(choice, values["scores"].tolist())
        by_group = {}
        for group in sorted(set(values["groups"].tolist())):
            indices = np.flatnonzero(values["groups"] == group)
            result = evaluate_acceptance(
                values["truth"][indices].tolist(),
                [decisions[index] for index in indices],
                min_recall=0.60,
                max_fpr=0.005,
                min_precision=0.50,
            )
            if not result["passed"]:
                raise ValueError(f"development gate failed: {kind}:{group}")
            by_group[group] = result
        evaluation[kind] = {"all_groups_passed": True, "by_group": by_group}
    return {"choice": choice, "evaluation": evaluation, "group_counts": counts, "all_passed": True}


def reserve_once(output, lock_path, identity):
    """Persist a global attempt marker before any final directory can generate."""
    output, lock_path = Path(output), Path(lock_path)
    if output.exists():
        raise FileExistsError("reserved final output already exists")
    with lock_path.open("x", encoding="utf-8") as stream:
        json.dump({"output": str(output.resolve()), **identity}, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
    output.mkdir(parents=False, exist_ok=False)


def validate_resource_report(report, limits, stage, *, is_fit=True):
    """Fail closed on an incomplete or inconsistent supervised fit report."""
    if (
        report.get("status") != "succeeded"
        or report.get("stage") != stage
        or report.get("returncode") != 0
        or report.get("reason") is not None
        or report.get("limit_exceeded") is not None
        or report.get("monitor_error") is not None
        or report.get("descendants_after_worker_exit") is not False
        or report.get("descendants_after_cleanup") is not False
        or len(report.get("cpu_affinity", [])) != limits.logical_cpu_affinity
        or report.get("job_commit_limit_bytes") != limits.windows_job_commit_bytes
        or report.get("sampling_interval_seconds") != limits.sampling_interval_seconds
        or not 0 <= report.get("peak_rss_bytes", -1) <= limits.sampled_total_rss_bytes
        or not 0
        <= report.get("elapsed_seconds", -1)
        <= (limits.per_fit_wall_seconds if is_fit else limits.total_wall_seconds)
    ):
        raise ValueError(f"resource gate failed: {stage}")


def cycle10_expected_stages():
    """The registered data generation, projection, fit and selection sequence."""
    from scripts.phase4.lab_quality_cycle10 import NEW_IDS, TRAINING_WORLDS

    return [
        *(f"generate-{index}" for index in range(len(NEW_IDS))),
        "freeze-generation",
        *(
            f"project-{world_index}-{group_index}"
            for world_index in range(len(TRAINING_WORLDS))
            for group_index in range(len(NEW_IDS))
        ),
        "freeze-preparation",
        "freeze-fit",
        "fit",
        "selection",
    ]


def validate_cycle10_supervision(candidate_run, limits):
    """Require every registered stage, not merely the final model fit, to pass."""
    from scripts.phase4.lab_quality_cycle10 import PROTOCOL as CYCLE10_PROTOCOL

    registration = read_json(candidate_run / "supervision-registration.json")
    if registration != {
        "status": "registered_before_any_cycle10_generation_or_fit",
        "wrapper_sha256": digest(ROOT / "scripts/phase4/lab_quality_cycle10_supervise.py"),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "registration_sha256": digest(candidate_run / "registration.json"),
        "protocol_sha256": digest(CYCLE10_PROTOCOL),
        "old_cycle7_path": read_json(candidate_run / "registration.json")["cycle7_path"],
        "maximum_new_outer_fit_attempts": 1,
        "maximum_new_inner_classifier_fits": 2,
    }:
        raise ValueError("cycle10 full supervised sequence registration changed")
    summary = read_json(candidate_run / "supervision-summary.json")
    return _validate_cycle10_procedural_continuation(candidate_run, limits, summary, cycle10_expected_stages())


def _validate_cycle10_procedural_continuation(candidate_run, limits, original, expected):
    """Accept only the pinned metadata-stage recovery, then three successful Jobs."""
    if original["stages_consumed"] != 27:
        raise ValueError("cycle10 original metadata exception must remain immutable")
    pinned = CYCLE10_RECOVERY_HASHES
    paths = {
        "original_freeze_fit_report_sha256": candidate_run / "resources-freeze-fit.json",
        "original_supervision_summary_sha256": candidate_run / "supervision-summary.json",
        "fit_preregistration_sha256": candidate_run / "fit-preregistration.json",
        "registration_sha256": candidate_run / "registration.json",
        "supervision_registration_sha256": candidate_run / "supervision-registration.json",
        "continuation_script_sha256": candidate_run / "procedural-continuation.py",
        "addendum_sha256": candidate_run / "procedural-continuation.json",
    }
    if any(digest(path) != pinned[key] for key, path in paths.items()):
        raise ValueError("cycle10 procedural continuation or original source hash changed")
    freeze_fit = read_json(paths["original_freeze_fit_report_sha256"])
    if (
        original["stages_consumed"] != 27
        or original["fit_attempts_consumed"] != 0
        or original["maximum_new_outer_fit_attempts"] != 1
        or original["maximum_new_inner_classifier_fits"] != 2
        or [row["stage"] for row in original["reports"]] != expected[:27]
        or original["reports"][-1] != freeze_fit
        or not 0 <= original["elapsed_total_seconds"] <= limits.total_wall_seconds
        or freeze_fit["status"] != "incomplete"
        or freeze_fit["stage"] != "freeze-fit"
        or freeze_fit["reason"] != "descendants_after_worker_exit"
        or freeze_fit["returncode"] != 0
        or freeze_fit["limit_exceeded"] is not None
        or freeze_fit["monitor_error"] is not None
        or freeze_fit["descendants_after_worker_exit"] is not True
        or freeze_fit["descendants_after_cleanup"] is not False
    ):
        raise ValueError("cycle10 original metadata-only exception changed")
    for stage, report in zip(expected[:26], original["reports"][:26], strict=True):
        if report != read_json(candidate_run / f"resources-{stage}.json"):
            raise ValueError(f"cycle10 original preparation report changed: {stage}")
        validate_resource_report(report, limits, stage, is_fit=False)
    addendum = read_json(paths["addendum_sha256"])
    anchor = datetime.fromtimestamp(paths["supervision_registration_sha256"].stat().st_mtime, timezone.utc).isoformat()
    if (
        addendum["status"] != "registered_before_first_cycle10_fit"
        or addendum["reason"] != "unidentified_job_pids_after_freeze_fit_worker_exit"
        or any(addendum[key] != pinned[key] for key in pinned if key != "addendum_sha256")
        or addendum["original_wall_anchor_source"] != "supervision-registration.json filesystem mtime"
        or addendum["original_wall_anchor_utc"] != anchor
        or not 0 <= addendum["elapsed_at_addendum_seconds"] < limits.total_wall_seconds
        or addendum["max_total_wall_seconds"] != limits.total_wall_seconds
        or addendum["max_per_fit_wall_seconds"] != limits.per_fit_wall_seconds
        or addendum["prior_stages"] != 27
        or addendum["prior_fit_attempts"] != 0
        or addendum["required_recovery_stage"] != "verify-frozen-registration"
        or addendum["fit_command_module"] != "scripts.phase4.lab_quality_cycle10_fit"
        or addendum["fit_command_arguments"] != ["--fit", str(candidate_run)]
        or addendum["original_incomplete_report_preserved"] is not True
        or addendum["no_dataset_model_parameter_or_gate_change"] is not True
    ):
        raise ValueError("cycle10 frozen procedural addendum changed")
    stages = ("verify-frozen-registration", "fit", "selection")
    continuation = read_json(candidate_run / "continuation-summary.json")
    reports = {stage: read_json(candidate_run / f"resources-{stage}.json") for stage in stages}
    if (
        continuation["status"] != "complete"
        or continuation["addendum_sha256"] != pinned["addendum_sha256"]
        or continuation["original_supervision_summary_sha256"] != pinned["original_supervision_summary_sha256"]
        or continuation["original_freeze_fit_report_sha256"] != pinned["original_freeze_fit_report_sha256"]
        or continuation["report_sha256"]
        != {stage: digest(candidate_run / f"resources-{stage}.json") for stage in stages}
        or continuation["resource_statuses"] != {stage: "succeeded" for stage in stages}
        or continuation["fit_attempts_consumed"] != 1
        or continuation["original_wall_anchor_utc"] != anchor
        or continuation["maximum_total_wall_seconds"] != limits.total_wall_seconds
        or not addendum["elapsed_at_addendum_seconds"]
        <= continuation["elapsed_total_seconds"]
        <= limits.total_wall_seconds
        or abs(
            continuation["remaining_total_wall_seconds"]
            - (limits.total_wall_seconds - continuation["elapsed_total_seconds"])
        )
        > 1e-6
        or continuation["fit_exploratory_only"] is not False
    ):
        raise ValueError("cycle10 continuation verifier, fit or selection record incomplete")
    completed_at = datetime.fromisoformat(continuation["completed_at_utc"])
    if (
        completed_at.tzinfo is None
        or abs((completed_at - datetime.fromisoformat(anchor)).total_seconds() - continuation["elapsed_total_seconds"])
        > 5
    ):
        raise ValueError("cycle10 original 3600-second wall anchor changed")
    for stage in stages:
        validate_resource_report(reports[stage], limits, stage, is_fit=stage == "fit")
    return continuation


def _source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def _base_config(cycle7):
    """Read one hash-verified archived development config, never old final."""
    cycle5 = Path(read_json(cycle7 / "preregistration.json")["cycle5_path"])
    frozen = read_json(cycle5 / "preregistration.json")
    if frozen["protocol_sha256"] != digest(PROTOCOL):
        raise ValueError("frozen cycle5 protocol differs before final")
    h3 = Path(frozen["h3_source"])
    if digest(h3 / "datasets.json") != frozen["h3_index_sha256"]:
        raise ValueError("archived development source index changed")
    records = read_json(cycle5 / "paired-datasets.json")
    selected = [row for row in records if row["dataset_id"] == "dev-capability-p0.01-seed83001"]
    if len(selected) != 1:
        raise ValueError("frozen development base config missing")
    record = selected[0]
    source = h3 / record["source_path"] / "config.json"
    if digest(source) != record["source_hashes"]["config.json"]:
        raise ValueError("archived development base config changed")
    base = read_json(source)
    if base["generator_version"] != "generator.v5" or base["condition"] != "capability":
        raise ValueError("wrong generator version or capability base")
    return base, {
        "cycle5_path": str(cycle5),
        "h3_config_sha256": digest(source),
        "h3_index_sha256": digest(h3 / "datasets.json"),
    }


def _candidate_gate(candidate_run, family, limits):
    """Verify saved selection, model reload, all development groups and Job."""
    from safeflow.auth_features import AUTH_FEATURE_NAMES
    from scripts.phase4.lab_quality_confirmation import CONFIRMATION_FEATURE_NAMES
    from scripts.phase4.lab_quality_receiver_graph import RECEIVER_FEATURE_NAMES
    from scripts.phase4.lab_quality_report_density import REPORT_DENSITY_FEATURE_NAMES

    candidate_run = Path(candidate_run).resolve()
    if family not in SUPPORTED_RUNS or candidate_run != SUPPORTED_RUNS[family].resolve():
        raise ValueError("only the registered cycle8 or cycle9 run can enter final")
    selection_path = candidate_run / "selection.json"
    selection = read_json(selection_path)
    candidate = selection.get("selected")
    if (
        selection.get("status") != "development_gates_passed_final_still_closed"
        or not candidate
        or selection.get("threshold") is None
    ):
        raise ValueError("final closed: no frozen eligible development candidate")
    if family == "cycle8":
        from scripts.phase4.lab_quality_cycle8_fit import (
            CANDIDATES,
            choose_candidate,
            verify_candidate,
            verify_freeze,
        )

        cycle7, frozen, _ = verify_freeze(candidate_run)
        manifests, resources = {}, {}
        for name in CANDIDATES:
            directory = candidate_run / "candidates" / name
            manifest_path = directory / "manifest.json"
            resource_path = candidate_run / f"resources-fit-{name}.json"
            if (
                digest(manifest_path) != selection["candidate_manifest_sha256"][name]
                or digest(resource_path) != selection["resource_report_sha256"][name]
            ):
                raise ValueError("cycle8 selection source hashes changed")
            if read_json(directory / "state.json") != {"status": "complete", "candidate_id": name}:
                raise ValueError("cycle8 selection contains an incomplete candidate")
            verify_candidate(directory, digest(manifest_path))
            manifests[name] = read_json(manifest_path)
            resources[name] = read_json(resource_path)
            if resources[name].get("stage") != f"fit-{name}":
                raise ValueError("cycle8 selection resource stage changed")
            if resources[name].get("status") == "succeeded":
                validate_resource_report(resources[name], limits, f"fit-{name}")
        if (
            candidate != choose_candidate(manifests, resources, CANDIDATES)
            or selection["protocol_sha256"] != frozen["protocol_sha256"]
            or candidate not in CANDIDATES
        ):
            raise ValueError("cycle8 frozen candidate ranking changed")
        directory = candidate_run / "candidates" / candidate
        manifest = manifests[candidate]
        resource = resources[candidate]
        resource_path = candidate_run / f"resources-fit-{candidate}.json"
        model_path = directory / "pipeline.joblib"
        expected_model_hash = manifest["pipeline_sha256"]
        expected_features = frozen["feature_names"]
    elif family == "cycle9":
        from scripts.phase4.lab_quality_cycle9_fit import (
            CANDIDATE,
            verify_candidate,
            verify_fit_freeze,
        )

        cycle7, frozen, _, _, fit = verify_fit_freeze(candidate_run)
        if (
            candidate != CANDIDATE
            or selection.get("scientifically_eligible") is not True
            or selection.get("operationally_eligible") is not True
            or selection.get("fit_preregistration_sha256") != digest(candidate_run / "fit-preregistration.json")
            or selection.get("protocol_sha256") != fit["protocol_sha256"]
        ):
            raise ValueError("cycle9 frozen candidate selection changed")
        directory = candidate_run / "candidates" / candidate
        manifest_path = directory / "manifest.json"
        resource_path = candidate_run / f"resources-fit-{candidate}.json"
        if (
            digest(manifest_path) != selection["candidate_manifest_sha256"]
            or digest(resource_path) != selection["resource_report_sha256"]
        ):
            raise ValueError("cycle9 candidate or resource hash changed")
        verify_candidate(directory, digest(manifest_path))
        manifest, resource = read_json(manifest_path), read_json(resource_path)
        prep = read_json(candidate_run / "resources-prepare-tail-pairs.json")
        summary = read_json(candidate_run / "supervision-summary.json")
        validate_resource_report(prep, limits, "prepare-tail-pairs", is_fit=False)
        if (
            summary["preparation"] != prep
            or summary["fit"] != resource
            or summary["fit_attempts_consumed"] != 1
            or summary["maximum_new_fit_attempts"] != 1
        ):
            raise ValueError("cycle9 supervised single-fit sequence changed")
        model_path = directory / "ranker.joblib"
        expected_model_hash = manifest["ranker_sha256"]
        expected_features = frozen["feature_names"]
    elif family == "cycle10":
        from scripts.phase4.lab_quality_cycle10_fit import CANDIDATE, verify_candidate, verify_fit_freeze

        registered, frozen = verify_fit_freeze(candidate_run)
        validate_cycle10_supervision(candidate_run, limits)
        directory = candidate_run / "candidates" / CANDIDATE
        manifest_path = directory / "manifest.json"
        resource_path = candidate_run / "resources-fit.json"
        reload_path = directory / "reload.json"
        if (
            candidate != CANDIDATE
            or selection.get("scientifically_eligible") is not True
            or selection.get("operationally_eligible") is not True
            or selection.get("candidate_manifest_sha256") != digest(manifest_path)
            or selection.get("candidate_reload_sha256") != digest(reload_path)
            or selection.get("resource_report_sha256") != digest(resource_path)
            or selection.get("paired_cycle8_manifest_sha256") != frozen["paired_cycle8_manifest_sha256"]
            or selection.get("identity_audit_sha256") != frozen["identity_audit_sha256"]
            or selection.get("protocol_sha256") != frozen["protocol_sha256"]
            or read_json(reload_path).get("verified") is not True
        ):
            raise ValueError("cycle10 frozen candidate selection or supervised lineage changed")
        verify_candidate(directory, digest(manifest_path))
        manifest, resource = read_json(manifest_path), read_json(resource_path)
        cycle7 = Path(registered["cycle7_path"])
        model_path = directory / "pipeline.joblib"
        expected_model_hash = manifest["pipeline_sha256"]
        expected_features = registered["feature_names"]
    else:
        raise ValueError("only registered cycle8, cycle9 or cycle10 candidates are supported")
    if (
        read_json(directory / "state.json") != {"status": "complete", "candidate_id": candidate}
        or manifest["candidate_id"] != candidate
        or manifest["globally_eligible"] is not True
        or expected_features
        != [
            *AUTH_FEATURE_NAMES,
            *CONFIRMATION_FEATURE_NAMES,
            *RECEIVER_FEATURE_NAMES,
            *REPORT_DENSITY_FEATURE_NAMES,
        ]
        or manifest["feature_names"] != expected_features
        or digest(model_path) != expected_model_hash
    ):
        raise ValueError("candidate artifact or 85-feature contract changed")
    validate_resource_report(resource, limits, "fit" if family == "cycle10" else f"fit-{candidate}")
    controls_path = directory / "validation-controls.npz"
    gate = check_development_controls(controls_path, selection["threshold"])
    if manifest["selection"] != gate["choice"] or any(
        manifest["evaluation"][kind] != gate["evaluation"][kind] for kind in gate["evaluation"]
    ):
        raise ValueError("candidate development metrics differ from saved controls")
    base, base_source = _base_config(cycle7)
    specs = reserved_specs(read_json(PROTOCOL), base)
    return {
        "family": family,
        "candidate_run": str(candidate_run),
        "candidate_id": candidate,
        "threshold": selection["threshold"],
        "cycle7_path": str(cycle7),
        "selection_sha256": digest(selection_path),
        "manifest_sha256": digest(directory / "manifest.json"),
        "controls_sha256": digest(controls_path),
        "model_sha256": digest(model_path),
        "resource_sha256": digest(resource_path),
        "feature_names": expected_features,
        "base_config": base,
        "base_source": base_source,
        "final_specs": specs,
        "development_group_counts": gate["group_counts"],
    }


def _limits():
    from scripts.phase4.issue9_supervisor import ResourceLimits

    return ResourceLimits.from_protocol(read_json(PROTOCOL)["resources"])


def preflight(candidate_run, family, output=FINAL_ROOT, lock_path=FINAL_LOCK):
    """Read-only gate. It must pass before reserving or generating final data."""
    import psutil

    from scripts.phase4.issue9_supervisor import check_preflight

    output, lock_path = Path(output).resolve(), Path(lock_path).resolve()
    if output.exists() or lock_path.exists():
        raise FileExistsError("reserved final was already attempted")
    limits = _limits()
    gate = _candidate_gate(candidate_run, family, limits)
    if gate["development_group_counts"] != {
        "nominal": 6,
        "increased_mixed_use": 6,
        "quarter_manager_device_rotation": 6,
        "delayed_noisy_reports": 6,
        "more_stolen_keys": 6,
        "single_use_recipients": 2,
    }:
        raise ValueError("all 32 required development groups must pass")
    if len(psutil.Process().cpu_affinity()) < limits.logical_cpu_affinity:
        raise ValueError("insufficient CPU affinity before final")
    check_preflight(output, limits)
    return gate


def register_final(candidate_run, family, worker_token_hash, output=FINAL_ROOT, lock_path=FINAL_LOCK):
    """Freeze candidate and create a permanent shared marker before generation."""
    output, lock_path = Path(output).resolve(), Path(lock_path).resolve()
    gate = preflight(candidate_run, family, output, lock_path)
    source_hashes = _source_hashes()
    identity = {
        "family": family,
        "candidate_id": gate["candidate_id"],
        "selection_sha256": gate["selection_sha256"],
        "protocol_sha256": digest(PROTOCOL),
    }
    reserve_once(output, lock_path, identity)
    registration = {
        "status": "reserved_before_first_final_event",
        "gate": gate,
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes,
        "runtime": runtime_context(),
        "manager_rotation_seed_when_unspecified": 0,
        "worker_token_sha256": worker_token_hash,
        "lock_path": str(lock_path),
    }
    write_json(output / "registration.json", registration)
    return registration


def verify_registration(output, *, require_worker=False):
    """Check the attempt marker and every development source before a worker."""
    output = Path(output).resolve()
    record = read_json(output / "registration.json")
    if require_worker:
        token = os.environ.get("SAFEFLOW_FINAL_WORKER_TOKEN", "")
        if not token or hashlib.sha256(token.encode()).hexdigest() != record["worker_token_sha256"]:
            raise ValueError("final worker is not attached to the registered supervisor")
    gate = record["gate"]
    lock = read_json(record["lock_path"])
    if (
        record["status"] != "reserved_before_first_final_event"
        or record["protocol_sha256"] != digest(PROTOCOL)
        or record["source_sha256"] != _source_hashes()
        or record["manager_rotation_seed_when_unspecified"] != 0
        or lock
        != {
            "output": str(output),
            "family": gate["family"],
            "candidate_id": gate["candidate_id"],
            "selection_sha256": gate["selection_sha256"],
            "protocol_sha256": record["protocol_sha256"],
        }
        or gate != _candidate_gate(gate["candidate_run"], gate["family"], _limits())
    ):
        raise ValueError("one-time final registration or development gate changed")
    return record


def generate_final(output):
    """Materialize the ten registered groups; never reenter a partial attempt."""
    from safeflow.auth_generator import AuthGeneratorConfig, generate_auth
    from scripts.phase2.auth_datasets import save_dataset
    from scripts.phase4.lab_quality_receiver_graph import project_receiver_graph
    from scripts.phase4.lab_quality_report_density import project_report_density

    output = Path(output).resolve()
    registration = verify_registration(output, require_worker=True)
    if (output / "source").exists() or (output / "dataset-index.json").exists():
        raise ValueError("one-time final generation already attempted")
    source, overlay, worlds = (output / name for name in ("source", "overlay", "worlds"))
    (source / "datasets").mkdir(parents=True)
    for name in ("matrices", "audits", "public", "private"):
        (overlay / name).mkdir(parents=True)
    (worlds / "matrices").mkdir(parents=True)
    protocol = read_json(PROTOCOL)
    final = protocol["fresh_final_reserved"]
    records = []
    for spec in registration["gate"]["final_specs"]:
        config = AuthGeneratorConfig(**spec["generator"])
        dataset = generate_auth(config)
        split = whole_case_final_split(
            dataset,
            history_rows=final["history_prefix_attempts"],
            guard_rows=final["whole_case_guard_attempts"],
            minimum_scored_rows=final["minimum_scored_attempts_per_group"],
            expected_rows=final["generated_attempts_per_group"],
        )
        source_record = save_dataset(source, spec["dataset_id"], config.condition, config, dataset, split)
        overlay_record = materialize_group(
            source,
            overlay,
            source_record,
            overlay_protocol(protocol, spec["overlay"]),
            "primary",
        )
        public = overlay / "public" / spec["dataset_id"]
        events = read_jsonl(public / "events.jsonl")
        logins = read_jsonl(public / "receiver-logins.jsonl")
        reports = read_jsonl(public / "receiver-reports.jsonl")
        receiver = project_receiver_graph(events, logins, reports)
        density = project_report_density(events, logins, reports)
        with np.load(overlay / overlay_record["matrix"], allow_pickle=False) as saved:
            if (
                saved["X"].shape != (42000, 71)
                or density.shape != (42000, 14)
                or not np.isfinite(density).all()
                or not np.array_equal(saved["X"][:, 65:71], receiver)
                or saved["event_ids"].tolist() != [row["event_id"] for row in events]
            ):
                raise ValueError("final public projection or source identity changed")
            matrix = np.concatenate((saved["X"], density), axis=1)
            target = worlds / "matrices" / f"{spec['dataset_id']}.npz"
            np.savez_compressed(
                target,
                X=matrix,
                observed_labels=saved["observed_labels"],
                is_fraud=saved["is_fraud"],
                part=saved["part"],
                event_ids=saved["event_ids"],
                case_ids=saved["case_ids"],
            )
        records.append(
            {
                "dataset_id": spec["dataset_id"],
                "world": spec["world"],
                "seed": spec["seed"],
                "prevalence": spec["prevalence"],
                "source": source_record,
                "overlay": overlay_record,
                "matrix": target.relative_to(worlds).as_posix(),
                "matrix_sha256": digest(target),
                "scored_rows": len(split["parts"]["test"]),
            }
        )
        write_json(output / "generation-progress.json", records)
        print(f"generated {spec['dataset_id']}", flush=True)
    write_json(
        output / "dataset-index.json",
        {
            "registration_sha256": digest(output / "registration.json"),
            "groups": records,
            "status": "ten_groups_generated_before_scoring",
        },
    )
    return records


def verify_generation(output):
    """Read back all ten 85-column groups before a single score is produced."""
    from types import SimpleNamespace

    from scripts.phase4.lab_quality_receiver_graph import project_receiver_graph
    from scripts.phase4.lab_quality_report_density import project_report_density

    output = Path(output).resolve()
    registration = verify_registration(output)
    index = read_json(output / "dataset-index.json")
    records = index["groups"]
    specs = registration["gate"]["final_specs"]
    if (
        index["registration_sha256"] != digest(output / "registration.json")
        or index["status"] != "ten_groups_generated_before_scoring"
        or len(records) != 10
        or [row["dataset_id"] for row in records] != [spec["dataset_id"] for spec in specs]
    ):
        raise ValueError("reserved ten-group final index changed")
    final = read_json(PROTOCOL)["fresh_final_reserved"]
    for record, spec in zip(records, specs, strict=True):
        if any(record[key] != spec[key] for key in ("world", "seed", "prevalence")):
            raise ValueError("reserved final group identity changed")
        source_record = record["source"]
        source_dir = output / "source" / source_record["path"]
        if (
            source_record["dataset_id"] != spec["dataset_id"]
            or source_record["rows"] != 42000
            or any(digest(source_dir / name) != expected for name, expected in source_record["file_hashes"].items())
        ):
            raise ValueError("final source files changed")
        split = read_json(source_dir / "split.json")
        events = read_jsonl(source_dir / "events.jsonl")
        case_ids = read_json(source_dir / "case-ids.json")
        replay = whole_case_final_split(
            SimpleNamespace(events=[SimpleNamespace(**row) for row in events], event_case_ids=case_ids),
            history_rows=final["history_prefix_attempts"],
            guard_rows=final["whole_case_guard_attempts"],
            minimum_scored_rows=final["minimum_scored_attempts_per_group"],
            expected_rows=final["generated_attempts_per_group"],
        )
        if split != replay or record["scored_rows"] != len(replay["parts"]["test"]):
            raise ValueError("final whole-case score mask changed")
        overlay_record = record["overlay"]
        public = output / "overlay/public" / spec["dataset_id"]
        if (
            digest(output / "overlay" / overlay_record["matrix"]) != overlay_record["matrix_sha256"]
            or digest(output / "overlay" / overlay_record["audit"]) != overlay_record["audit_sha256"]
            or any(digest(public / name) != expected for name, expected in overlay_record["public"].items())
            or digest(output / "overlay/private" / spec["dataset_id"] / "revised-recipient-traces.jsonl")
            != overlay_record["private_traces_sha256"]
        ):
            raise ValueError("final public overlay changed")
        observed = read_jsonl(public / "events.jsonl")
        logins = read_jsonl(public / "receiver-logins.jsonl")
        reports = read_jsonl(public / "receiver-reports.jsonl")
        if digest(output / "worlds" / record["matrix"]) != record["matrix_sha256"] or [
            row["event_id"] for row in observed
        ] != [row["event_id"] for row in events]:
            raise ValueError("final 85-feature matrix or event identities changed")
        with (
            np.load(output / "worlds" / record["matrix"], allow_pickle=False) as matrix,
            np.load(output / "overlay" / overlay_record["matrix"], allow_pickle=False) as older,
        ):
            if (
                matrix["X"].shape != (42000, 85)
                or matrix["event_ids"].tolist() != [row["event_id"] for row in events]
                or not np.array_equal(matrix["X"][:, :71], older["X"], equal_nan=True)
                or not np.array_equal(matrix["X"][:, 65:71], project_receiver_graph(observed, logins, reports))
                or not np.array_equal(matrix["X"][:, 71:85], project_report_density(observed, logins, reports))
                or not np.array_equal(matrix["is_fraud"], older["is_fraud"])
                or not np.array_equal(matrix["observed_labels"], older["observed_labels"])
                or not np.array_equal(matrix["part"], older["part"])
                or int(np.sum(matrix["part"] == "test")) != record["scored_rows"]
            ):
                raise ValueError("final 85-column public projection or score mask changed")
    return records


def score_candidate(family, model, matrix):
    """Return raw ranker values, if any, and the frozen unit-scale score."""
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] != 85 or not len(matrix):
        raise ValueError("final scoring requires nonempty 85-column public matrix")
    if family in ("cycle8", "cycle10"):
        probabilities = np.asarray(model.predict_proba(matrix), dtype=np.float64)
        if probabilities.shape != (len(matrix), 2):
            raise ValueError("final classifier probability shape changed")
        raw, scores = None, probabilities[:, 1]
    elif family == "cycle9":
        from scripts.phase4.lab_quality_cycle9 import raw_to_unit_scores

        raw = ranker_raw(model, matrix)
        scores = raw_to_unit_scores(raw)
    else:
        raise ValueError("unsupported final candidate family")
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("final score nonfinite or outside unit interval")
    return raw, scores


def ranker_raw(model, matrix):
    """Keep the uncalibrated raw value separate from its fixed display scale."""
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] != 85 or not len(matrix):
        raise ValueError("final ranker requires nonempty 85-column public matrix")
    if not isinstance(model, dict) or model.get("score_semantics") != "fixed_sigmoid_of_raw_uncalibrated_ranking_score":
        raise ValueError("final ranker score semantics changed")
    raw = np.asarray(model["ranker"].predict(model["observed_columns"].transform(matrix)), dtype=np.float64)
    if raw.shape != (len(matrix),) or not np.isfinite(raw).all():
        raise ValueError("final raw ranker score shape or values changed")
    return raw


def ranker_raw_boundary(directory, threshold):
    """Resolve the saved nominal score that defines the common raw boundary."""
    directory = Path(directory)
    manifest = read_json(directory / "manifest.json")
    raw_path = directory / "raw-controls.npz"
    if digest(raw_path) != manifest["raw_controls_sha256"]:
        raise ValueError("frozen ranker raw development controls changed")
    with (
        np.load(raw_path, allow_pickle=False) as raw_saved,
        np.load(directory / "validation-controls.npz", allow_pickle=False) as scored_saved,
    ):
        raw = raw_saved["nominal_raw_scores"]
        scored = scored_saved["nominal_scores"]
    if raw.shape != scored.shape:
        raise ValueError("ranker raw and unit nominal controls differ")
    selected = raw[scored == threshold]
    if not len(selected) or not np.all(selected == selected[0]):
        raise ValueError("frozen ranker threshold lacks one raw nominal boundary")
    return float(selected[0])


def check_ranker_raw_mapping(parts, *, raw_boundary, threshold):
    """Reject a collision anywhere, including at the nominal decision boundary."""
    from scripts.phase4.lab_quality_cycle9 import raw_to_unit_scores

    if not parts:
        raise ValueError("no final ranker raw groups")
    combined = np.concatenate([np.asarray([raw_boundary], dtype=np.float64), *parts])
    unit = raw_to_unit_scores(combined)
    if unit[0] != threshold or not np.array_equal(combined[1:] >= raw_boundary, unit[1:] >= threshold):
        raise ValueError("final raw and frozen unit-threshold decisions differ")


def persist_and_guard_ranker_raw(score_dir, rows, *, raw_boundary, threshold):
    """Save all group raw values before checking cross-group sigmoid collisions."""
    score_dir = Path(score_dir)
    raw_dir = score_dir / "raw"
    raw_dir.mkdir(exist_ok=False)
    entries, parts = [], []
    for name, event_ids, values in rows:
        raw = np.asarray(values, dtype=np.float64)
        if (
            not name
            or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-_." for char in name)
            or raw.ndim != 1
            or not len(raw)
            or len(raw) != len(event_ids)
            or len(set(event_ids)) != len(event_ids)
            or not np.isfinite(raw).all()
        ):
            raise ValueError("invalid final ranker raw group")
        path = raw_dir / f"{name}.npz"
        np.savez_compressed(path, event_ids=np.asarray(event_ids), raw_scores=raw)
        entries.append({"dataset_id": name, "path": path.relative_to(score_dir).as_posix(), "sha256": digest(path)})
        parts.append(raw)
    index = {
        "status": "all_raw_preserved_before_unit_mapping_guard",
        "raw_boundary": float(raw_boundary),
        "threshold": float(threshold),
        "groups": entries,
    }
    write_json(score_dir / "raw-index.json", index)
    check_ranker_raw_mapping(parts, raw_boundary=raw_boundary, threshold=threshold)
    write_json(
        score_dir / "ranker-mapping-guard.json",
        {
            "status": "cross_group_mapping_and_threshold_parity_passed",
            "raw_index_sha256": digest(score_dir / "raw-index.json"),
        },
    )
    return index


def score_final(output):
    """Score all ten generated groups once with the selected saved bundle."""
    import joblib

    from safeflow.evaluation import classification_metrics
    from safeflow.quality_metrics import supplemental_metrics
    from safeflow.research_selection import apply_operating_point, evaluate_acceptance
    from scripts.phase2.order_development import case_uncertainty
    from scripts.phase4.lab_quality_cycle9 import raw_to_unit_scores

    output = Path(output).resolve()
    registration = verify_registration(output, require_worker=True)
    records = verify_generation(output)
    score_dir = output / "final-scores"
    if score_dir.exists() or (output / "score-index.json").exists():
        raise ValueError("one-time final score already attempted")
    score_dir.mkdir()
    gate = registration["gate"]
    candidate_dir = Path(gate["candidate_run"]) / "candidates" / gate["candidate_id"]
    model_path = candidate_dir / ("ranker.joblib" if gate["family"] == "cycle9" else "pipeline.joblib")
    if digest(model_path) != gate["model_sha256"]:
        raise ValueError("frozen final model changed before scoring")
    model = joblib.load(model_path)
    choice = {"feasible": True, "threshold": gate["threshold"]}
    raw_index = None
    if gate["family"] == "cycle9":
        boundary = ranker_raw_boundary(candidate_dir, gate["threshold"])

        def raw_rows():
            for record in records:
                with np.load(output / "worlds" / record["matrix"], allow_pickle=False) as saved:
                    mask = saved["part"] == "test"
                    yield (
                        record["dataset_id"],
                        saved["event_ids"][mask].tolist(),
                        ranker_raw(model, saved["X"][mask]),
                    )

        raw_index = persist_and_guard_ranker_raw(
            score_dir, raw_rows(), raw_boundary=boundary, threshold=gate["threshold"]
        )
        if [row["dataset_id"] for row in raw_index["groups"]] != [row["dataset_id"] for row in records]:
            raise ValueError("all ten final raw groups required before unit scoring")
    reports = []
    for record in records:
        name = record["dataset_id"]
        with np.load(output / "worlds" / record["matrix"], allow_pickle=False) as saved:
            mask = saved["part"] == "test"
            matrix = saved["X"][mask]
            event_ids = saved["event_ids"][mask].tolist()
            cases = saved["case_ids"][mask].tolist()
            labels = saved["is_fraud"][mask].astype(np.int64).tolist()
        if raw_index is None:
            raw, scores = score_candidate(gate["family"], model, matrix)
        else:
            raw_record = next(row for row in raw_index["groups"] if row["dataset_id"] == name)
            raw_path = score_dir / raw_record["path"]
            if digest(raw_path) != raw_record["sha256"]:
                raise ValueError("preserved final ranker raw group changed")
            with np.load(raw_path, allow_pickle=False) as preserved:
                raw = preserved["raw_scores"].copy()
                if preserved["event_ids"].tolist() != event_ids:
                    raise ValueError("preserved final ranker raw row order changed")
            scores = raw_to_unit_scores(raw)
        frozen_decisions = apply_operating_point(choice, scores.tolist())
        decisions = [
            {"event_id": event_id, **decision} for event_id, decision in zip(event_ids, frozen_decisions, strict=True)
        ]
        flags = [decision["flagged"] for decision in decisions]
        source = output / "source" / record["source"]["path"]
        original_events = {row["event_id"]: row for row in read_jsonl(source / "events.jsonl")}
        truth_by_id = {row["event_id"]: row for row in read_jsonl(source / "truth.jsonl")}
        public_events = read_jsonl(output / "overlay/public" / name / "events.jsonl")
        public_by_id = {row["event_id"]: row for row in public_events}
        if len(original_events) != 42000 or len(truth_by_id) != 42000 or len(public_by_id) != 42000:
            raise ValueError("final event or truth identity changed")
        events = [public_by_id[event_id] for event_id in event_ids]
        truth = [truth_by_id[event_id] for event_id in event_ids]
        if any(int(row["is_fraud"]) != label for row, label in zip(truth, labels, strict=True)):
            raise ValueError("final private truth differs from saved matrix")
        seen = set()
        first_receiver_ids = set()
        for event in public_events:
            target = event["target_account_id"]
            if target not in seen:
                first_receiver_ids.add(event["event_id"])
                seen.add(target)
        changed_ids = {
            event_id
            for event_id in event_ids
            if original_events[event_id]["target_account_id"] != public_by_id[event_id]["target_account_id"]
        }

        def slice_metrics(chosen):
            indices = [i for i, event_id in enumerate(event_ids) if event_id in chosen]
            return classification_metrics([labels[i] for i in indices], [decisions[i] for i in indices])

        acceptance = evaluate_acceptance(labels, decisions, min_recall=0.60, max_fpr=0.005, min_precision=0.50)
        result = {
            "dataset_id": name,
            "world": record["world"],
            "seed": record["seed"],
            "prevalence": record["prevalence"],
            "candidate_id": gate["candidate_id"],
            "family": gate["family"],
            "threshold": gate["threshold"],
            "score_semantics": (
                "uncalibrated_fixed_sigmoid_of_raw_ranker_score"
                if gate["family"] == "cycle9"
                else "classifier_positive_class_score"
            ),
            "selection_sha256": gate["selection_sha256"],
            "model_sha256": gate["model_sha256"],
            "matrix_sha256": record["matrix_sha256"],
            "acceptance": acceptance,
            "supplemental": supplemental_metrics(events, truth, decisions),
            "uncertainty": case_uncertainty(cases, labels, flags, repeats=500),
            "diagnostic_slices": {
                "first_receiver_account": slice_metrics(first_receiver_ids),
                "changed_target": slice_metrics(changed_ids),
            },
        }
        arrays = {
            "event_ids": np.asarray(event_ids),
            "case_ids": np.asarray(cases),
            "truth": np.asarray(labels, dtype=np.uint8),
            "scores": np.asarray(scores, dtype=np.float64),
            "flags": np.asarray(flags, dtype=np.uint8),
        }
        if raw is not None:
            arrays["raw_scores"] = raw
        np.savez_compressed(score_dir / f"{name}.npz", **arrays)
        write_jsonl(
            score_dir / f"{name}.errors.jsonl",
            [
                {
                    "event_id": event_id,
                    "case_id": case_id,
                    "is_fraud": bool(label),
                    "scenario": private["scenario"],
                    "score": float(score),
                    "flagged": bool(flag),
                }
                for event_id, case_id, label, private, score, flag in zip(
                    event_ids, cases, labels, truth, scores, flags, strict=True
                )
                if bool(label) != bool(flag)
            ],
        )
        result["scores_sha256"] = digest(score_dir / f"{name}.npz")
        result["errors_sha256"] = digest(score_dir / f"{name}.errors.jsonl")
        write_json(score_dir / f"{name}.json", result)
        reports.append(
            {"dataset_id": name, "report_sha256": digest(score_dir / f"{name}.json"), "passed": acceptance["passed"]}
        )
        write_json(output / "score-progress.json", reports)
        print(f"scored {name}", flush=True)
    write_json(
        output / "score-index.json",
        {
            "dataset_index_sha256": digest(output / "dataset-index.json"),
            "registration_sha256": digest(output / "registration.json"),
            "raw_index_sha256": digest(score_dir / "raw-index.json") if raw_index is not None else None,
            "ranker_mapping_guard_sha256": digest(score_dir / "ranker-mapping-guard.json")
            if raw_index is not None
            else None,
            "groups": reports,
            "status": "ten_groups_scored_once",
        },
    )
    return reports


def verify_final_report(output):
    """Read back the ten saved score arrays and frozen decisions."""
    import joblib

    from safeflow.research_selection import apply_operating_point, evaluate_acceptance

    output = Path(output).resolve()
    registration = verify_registration(output)
    generated = verify_generation(output)
    index = read_json(output / "score-index.json")
    reports = index["groups"]
    if (
        index["status"] != "ten_groups_scored_once"
        or index["dataset_index_sha256"] != digest(output / "dataset-index.json")
        or index["registration_sha256"] != digest(output / "registration.json")
        or len(reports) != 10
        or [item["dataset_id"] for item in reports] != [item["dataset_id"] for item in generated]
    ):
        raise ValueError("final score index incomplete or changed")
    gate = registration["gate"]
    candidate_dir = Path(gate["candidate_run"]) / "candidates" / gate["candidate_id"]
    model_path = candidate_dir / ("ranker.joblib" if gate["family"] == "cycle9" else "pipeline.joblib")
    if digest(model_path) != gate["model_sha256"]:
        raise ValueError("final reload model differs from frozen candidate")
    model = joblib.load(model_path)
    score_dir = output / "final-scores"
    ranker_raw_parts = []
    raw_index = None
    if gate["family"] == "cycle9":
        raw_path = score_dir / "raw-index.json"
        guard_path = score_dir / "ranker-mapping-guard.json"
        if digest(raw_path) != index["raw_index_sha256"] or digest(guard_path) != index["ranker_mapping_guard_sha256"]:
            raise ValueError("ranker raw preservation or mapping guard changed")
        raw_index = read_json(raw_path)
        guard = read_json(guard_path)
        if (
            raw_index["status"] != "all_raw_preserved_before_unit_mapping_guard"
            or raw_index["threshold"] != gate["threshold"]
            or raw_index["raw_boundary"] != ranker_raw_boundary(candidate_dir, gate["threshold"])
            or [item["dataset_id"] for item in raw_index["groups"]] != [item["dataset_id"] for item in generated]
            or guard
            != {
                "status": "cross_group_mapping_and_threshold_parity_passed",
                "raw_index_sha256": digest(raw_path),
            }
        ):
            raise ValueError("ranker common raw boundary or ten-group mapping changed")
    elif index.get("raw_index_sha256") is not None or index.get("ranker_mapping_guard_sha256") is not None:
        raise ValueError("classifier final unexpectedly contains ranker raw mapping")
    all_passed = True
    for group_index, (row, source) in enumerate(zip(reports, generated, strict=True)):
        name = row["dataset_id"]
        report_path = score_dir / f"{name}.json"
        report = read_json(report_path)
        if (
            digest(report_path) != row["report_sha256"]
            or digest(score_dir / f"{name}.npz") != report["scores_sha256"]
            or digest(score_dir / f"{name}.errors.jsonl") != report["errors_sha256"]
            or report["selection_sha256"] != gate["selection_sha256"]
            or report["model_sha256"] != gate["model_sha256"]
            or report["matrix_sha256"] != source["matrix_sha256"]
            or report["threshold"] != gate["threshold"]
        ):
            raise ValueError("final score or candidate provenance changed")
        with np.load(score_dir / f"{name}.npz", allow_pickle=False) as saved:
            with np.load(output / "worlds" / source["matrix"], allow_pickle=False) as prepared:
                mask = prepared["part"] == "test"
                raw, unit = score_candidate(gate["family"], model, prepared["X"][mask])
                if (
                    not np.array_equal(saved["scores"], unit)
                    or saved["event_ids"].tolist() != prepared["event_ids"][mask].tolist()
                    or saved["case_ids"].tolist() != prepared["case_ids"][mask].tolist()
                    or not np.array_equal(saved["truth"], prepared["is_fraud"][mask])
                    or (raw is None and "raw_scores" in saved.files)
                    or (
                        raw is not None
                        and ("raw_scores" not in saved.files or not np.array_equal(saved["raw_scores"], raw))
                    )
                ):
                    raise ValueError("final reload score or row parity differs")
                if raw_index is not None:
                    raw_record = raw_index["groups"][group_index]
                    preserved_path = score_dir / raw_record["path"]
                    if digest(preserved_path) != raw_record["sha256"]:
                        raise ValueError("ranker preserved raw source hash changed")
                    with np.load(preserved_path, allow_pickle=False) as preserved:
                        if preserved["event_ids"].tolist() != saved["event_ids"].tolist() or not np.array_equal(
                            preserved["raw_scores"], raw
                        ):
                            raise ValueError("ranker preserved raw row parity changed")
                    ranker_raw_parts.append(raw)
            decisions = apply_operating_point(
                {"feasible": True, "threshold": gate["threshold"]},
                saved["scores"].tolist(),
            )
            flags = [decision["flagged"] for decision in decisions]
            if (
                len(flags) != source["scored_rows"]
                or not np.array_equal(saved["flags"], flags)
                or saved["event_ids"].tolist() == []
            ):
                raise ValueError("final frozen decisions changed")
            acceptance = evaluate_acceptance(
                saved["truth"].astype(np.int64).tolist(),
                decisions,
                min_recall=0.60,
                max_fpr=0.005,
                min_precision=0.50,
            )
            if acceptance != report["acceptance"] or row["passed"] != acceptance["passed"]:
                raise ValueError("final acceptance readback differs")
            all_passed &= acceptance["passed"]
    if raw_index is not None:
        check_ranker_raw_mapping(ranker_raw_parts, raw_boundary=raw_index["raw_boundary"], threshold=gate["threshold"])
    result = {
        "groups": 10,
        "reload_max_abs_error": 0.0,
        "all_groups_passed": bool(all_passed),
        "status": "all_ten_groups_passed" if all_passed else "quality_target_not_met",
        "selection_sha256": gate["selection_sha256"],
        "score_index_sha256": digest(output / "score-index.json"),
    }
    return result


def run_all(candidate_run, family):
    """Reserve once, then supervise generation and scoring in serial Jobs."""
    from scripts.phase4.issue9_supervisor import supervise_stage

    token = secrets.token_hex(32)
    registration = register_final(candidate_run, family, hashlib.sha256(token.encode()).hexdigest())
    output = FINAL_ROOT
    limits = _limits()
    started = time.monotonic()
    previous = os.environ.get("SAFEFLOW_FINAL_WORKER_TOKEN")
    os.environ["SAFEFLOW_FINAL_WORKER_TOKEN"] = token
    try:
        for stage, action in (("final-generate", "--worker-generate"), ("final-score", "--worker-score")):
            report = supervise_stage(
                output,
                [sys.executable, "-m", "scripts.phase4.lab_quality_final_once", action, str(output)],
                limits=limits,
                stage=stage,
                total_started=started,
                is_fit=False,
            )
            write_json(
                output / "attempt-state.json",
                {
                    "registration_sha256": digest(output / "registration.json"),
                    "last_stage": stage,
                    "status": report["status"],
                    "resource_report_sha256": digest(output / f"resources-{stage}.json"),
                },
            )
            if report["status"] != "succeeded":
                raise RuntimeError(f"reserved final stopped at {stage}: {report['reason']}")
            validate_resource_report(report, limits, stage, is_fit=False)
    finally:
        if previous is None:
            os.environ.pop("SAFEFLOW_FINAL_WORKER_TOKEN", None)
        else:
            os.environ["SAFEFLOW_FINAL_WORKER_TOKEN"] = previous
    result = read_json(output / "result.json")
    if (
        result["selection_sha256"] != registration["gate"]["selection_sha256"]
        or result["score_index_sha256"] != digest(output / "score-index.json")
        or result["groups"] != 10
    ):
        raise ValueError("final result readback differs from frozen registration")
    write_json(
        output / "run-summary.json",
        {
            "result_sha256": digest(output / "result.json"),
            "generation_resource_sha256": digest(output / "resources-final-generate.json"),
            "scoring_resource_sha256": digest(output / "resources-final-score.json"),
            "status": result["status"],
        },
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--preflight", type=Path)
    actions.add_argument("--run", type=Path)
    actions.add_argument("--worker-generate", type=Path)
    actions.add_argument("--worker-score", type=Path)
    parser.add_argument("--family", choices=("cycle8", "cycle9", "cycle10"))
    args = parser.parse_args()
    if args.preflight is not None or args.run is not None:
        if args.family is None:
            parser.error("--family required for preflight or run")
        if args.preflight is not None:
            gate = preflight(args.preflight, args.family)
            result = {
                "eligible_before_generation": True,
                "candidate_id": gate["candidate_id"],
                "selection_sha256": gate["selection_sha256"],
                "development_group_counts": gate["development_group_counts"],
            }
        else:
            result = run_all(args.run, args.family)
    elif args.worker_generate is not None:
        generate_final(args.worker_generate)
        verify_generation(args.worker_generate)
        result = {"generated_groups": 10}
    else:
        score_final(args.worker_score)
        result = verify_final_report(args.worker_score)
        write_json(Path(args.worker_score) / "result.json", result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
