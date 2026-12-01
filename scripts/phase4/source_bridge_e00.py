"""Deterministic source intake; no generator, model, selection or data adapter."""

import argparse
import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.phase4.receiver_observation_v1 import (
    ObservationCutoff,
    ReceiverSourceSnapshot,
    SettledTransferObservation,
    project_receiver_observations,
)

READINESS_GAPS = {
    "rights": "ACCESS_LIMITED",
    "version": "VERSION_UNBOUND",
    "rows": "ACCESS_LIMITED",
    "keys": "SCHEMA_GAPS",
    "settlement": "SEMANTIC_GAPS",
    "timing": "TIMING_ASSUMPTIONS",
    "labels": "LABEL_GAPS",
    "coverage": "COVERAGE_UNKNOWN",
    "entitlement": "ENTITLEMENT_UNVERIFIED",
    "target": "INAPPLICABLE_TARGET",
}


def source_readiness(checks):
    """Preserve verified/unknown/failed dimensions and require all evidence."""
    if type(checks) is not dict or set(checks) != set(READINESS_GAPS):
        raise ValueError("complete_readiness_dimensions_required")
    if any(value is not None and type(value) is not bool for value in checks.values()):
        raise ValueError("boolean_or_unknown_evidence_required")
    statuses = list(dict.fromkeys(gap for name, gap in READINESS_GAPS.items() if checks[name] is not True))
    return {
        "dimensions": dict(checks),
        "statuses": statuses or ["SOURCE_READY_WITHIN_SCOPE"],
        "source_ready_within_scope": not statuses,
    }


def literal_asof_examples():
    """Worked examples of the existing contract, never an FCA row sample."""
    now = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
    cutoff = ObservationCutoff(now, 100)
    source = ReceiverSourceSnapshot("literal-ledger", "bank-A", "receiver", cutoff)
    row = SettledTransferObservation(
        "event-1",
        "past-1",
        "sender",
        "receiver",
        100,
        now - timedelta(minutes=10),
        now - timedelta(minutes=10),
        1,
        "literal-ledger",
        "bank-A",
    )

    def project(rows, snapshot=source, **updates):
        return project_receiver_observations(
            rows,
            receiver_account_id=updates.get("receiver", "receiver"),
            candidate_instruction_id="candidate",
            cutoff=cutoff,
            source=snapshot,
        )

    examples = []

    def check(name, actual, expected):
        examples.append({"name": name, "actual": actual, "expected": expected, "passed": actual == expected})

    observed = project([row])
    late = replace(
        row, event_id="event-2", instruction_id="past-2", amount_minor=10000, observed_at=now + timedelta(minutes=1)
    )

    def layers(extra):
        rows = [row, extra]
        return {
            "canonical_records": len(rows),
            "bank_prefix_records": sum(
                (item.observed_at, item.ingestion_sequence) < (cutoff.at, cutoff.ingestion_sequence) for item in rows
            ),
            "projection": project(rows),
        }

    check(
        "late_receipt_changes_oracle_but_not_available_prefix",
        layers(late),
        {"canonical_records": 2, "bank_prefix_records": 1, "projection": observed},
    )
    old = replace(row, event_id="event-3", instruction_id="past-3", occurred_at=now - timedelta(days=35))
    check(
        "available_old_record_changes_prefix_but_not_57_windows",
        layers(old),
        {"canonical_records": 2, "bank_prefix_records": 2, "projection": observed},
    )
    check(
        "at_cutoff_sequence_is_excluded",
        project([replace(row, observed_at=now, ingestion_sequence=100)])["incoming_observed_count_1h"],
        0,
    )
    check(
        "earlier_sequence_at_same_time_is_available",
        project([replace(row, observed_at=now, ingestion_sequence=99)])["incoming_observed_count_1h"],
        1,
    )
    check(
        "current_instruction_is_not_history",
        project([replace(row, instruction_id="candidate")])["incoming_observed_count_1h"],
        0,
    )
    check("unknown_source_is_not_zero", project([], None)["incoming_total_count_1h"], None)
    check("partial_empty_source_is_not_proven_zero", project([])["incoming_total_count_1h"], None)
    complete = replace(source, coverage_from=now - timedelta(days=31), incoming_complete=True)
    check("verified_complete_empty_window_is_zero", project([], complete)["incoming_total_count_1h"], 0)
    check(
        "partial_observation_is_lower_bound",
        {key: observed[key] for key in ("incoming_observed_count_1h", "incoming_total_count_1h")},
        {"incoming_observed_count_1h": 1, "incoming_total_count_1h": None},
    )
    check("foreign_onward_unknown_without_established_feed", project([])["outgoing_observed_count_1h"], None)

    def error(call):
        try:
            call()
        except ValueError as exc:
            return str(exc)
        return "accepted"

    check(
        "global_join_key_does_not_bypass_bank_view",
        error(lambda: project([replace(row, observing_bank_id="bank-B")])),
        "record_source_mismatch",
    )
    check("revisions_need_separate_adapter_contract", error(lambda: replace(row, revision=1)), "unsupported_revision")
    check(
        "mutable_history_not_silently_replayed",
        error(lambda: replace(source, immutable_settlements=False)),
        "unsupported_mutable_source",
    )
    check(
        "unknown_receiver_is_not_zero",
        project([], replace(source, receiver_account_id=None), receiver=None)["incoming_observed_count_1h"],
        None,
    )
    return {
        "scope": "14_literal_contract_examples_no_FCA_rows_no_population_inference",
        "status": "passed" if all(row["passed"] for row in examples) else "failed",
        "examples": examples,
    }


def run_registered_intake(registration_path, expected_registration_sha256, result_path):
    """Verify the pinned read-only inputs before and after deterministic intake."""
    registration_path, result_path = Path(registration_path), Path(result_path)
    if (
        result_path.name != "result.json"
        or result_path.parent.resolve(strict=True) != registration_path.resolve(strict=True).parent
    ):
        raise ValueError("registered_output_directory_required")
    raw = registration_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_registration_sha256:
        raise ValueError("registration_sha256_mismatch")
    registration = json.loads(raw)
    if registration.get("schema") != "source-target-bridge.e00.registration.v1":
        raise ValueError("registered_intake_required")
    if any(type(registration[name]) is not int or registration[name] != 0 for name in ("fit_budget", "new_worlds")):
        raise ValueError("zero_fit_zero_worlds_required")
    pinned = registration["pinned_inputs"]
    if not pinned or len({row["name"] for row in pinned}) != len(pinned):
        raise ValueError("unique_pinned_inputs_required")

    def verify():
        for item in pinned:
            path = Path(item["path"])
            if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError("pinned_input_mismatch:" + item["name"])

    verify()
    bridge = json.loads(
        Path(next(item["path"] for item in pinned if item["name"] == "bridge-contract")).read_text(encoding="utf-8")
    )
    examples = literal_asof_examples()
    if examples["status"] != "passed":
        raise ValueError("literal_asof_contract_failed")
    result = {
        "schema": "source-target-bridge.e00.result.v1",
        "checked_on": bridge["checked_on"],
        "status": "intake_complete_with_gaps",
        "registration_sha256": expected_registration_sha256,
        "fits": 0,
        "new_worlds": 0,
        "inference": 0,
        "threshold_searches": 0,
        "final_evaluations": 0,
        "activation": False,
        "existing_source_rows_obtained": bridge["existing_source_rows_obtained"],
        "readiness": source_readiness(bridge["readiness_dimensions"]),
        "scope_targets": bridge["scope_targets"],
        "field_groups": bridge["field_groups"],
        "missing_contract": bridge["missing_contract"],
        "asof_examples": examples,
        "inputs": [{"name": item["name"], "sha256": item["sha256"]} for item in pinned],
        "evidence_scope": "Pinned document/schema preview and declared evidence assessment; no live DDL/rows, data adapter or provider certification",
    }
    verify()
    if registration_path.read_bytes() != raw:
        raise ValueError("registration_changed")
    with result_path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--registration", required=True, type=Path)
    parser.add_argument("--registration-sha256", required=True)
    parser.add_argument("--result", required=True, type=Path)
    args = parser.parse_args()
    run_registered_intake(args.registration, args.registration_sha256, args.result)
