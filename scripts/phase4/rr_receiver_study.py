"""RR-B execution through the qualified common runner; never generates inputs."""

import argparse
import json
import os
import sys
from pathlib import Path

from scripts.phase4.rr_receiver_metrics import (
    CHECK_REVISION,
    CHECK_SEEDS,
    PAIRS,
    PROFILES,
    REGISTRATION,
    STRESSES,
    receiver_check_gate,
    select_receiver,
)

ROOT = Path(__file__).resolve().parents[2]
VIEWS = ("sender_receiver", "sender_receiver_incident")
B_SOURCE_FILES = (
    "scripts/phase4/rr_receiver_study.py",
    "scripts/phase4/rr_receiver_metrics.py",
    "scripts/phase4/rr_receiver.py",
    "scripts/phase4/receiver_information.py",
)
REGISTRATION_FILES = tuple(
    "docs/phase4/risk-receiver/" + name
    for name in (
        "REGISTRATION.json",
        "PROTOCOL.md",
        "LEGAL_PROFILE.json",
        "LEGAL_PROFILE.md",
        "CHECK_REVISION_R2.json",
        "CHECK_REVISION_R2.md",
    )
)
EFFECTIVE_REGISTRATION_ID = "+".join((REGISTRATION["id"], "RR01-L1", CHECK_REVISION["id"]))
CHECK_REVISION_ROOT_COMMIT = "ab5275afe536afea4bb8255a6607457799e3c4a7"
CHECK_REVISION_SOURCE_PINS = {
    "CHECK_REVISION_R2.json": "03a44364d0cc748359daa261f392d24a9f6e6917b2efc77c74f0def6f622e093",
    "CHECK_REVISION_R2.md": "cf20f59bfbffad58981872e18af423776a477e29a139217b614b33c992993cb6",
}


def registration_source_hashes():
    return {name: _digest(ROOT / name) for name in REGISTRATION_FILES}


def registration_identity():
    """Match the C4 producer identity before importing any common execution code."""
    directory = ROOT / "docs/phase4/risk-receiver"
    _require(
        all(_digest(directory / name) == digest for name, digest in CHECK_REVISION_SOURCE_PINS.items()),
        "published_effective_registration_revision_bytes_required",
    )
    return {
        "id": EFFECTIVE_REGISTRATION_ID,
        "check_revision_id": CHECK_REVISION["id"],
        "check_revision_root_commit": CHECK_REVISION_ROOT_COMMIT,
        "check_revision_json_sha256": CHECK_REVISION_SOURCE_PINS["CHECK_REVISION_R2.json"],
        "check_revision_md_sha256": CHECK_REVISION_SOURCE_PINS["CHECK_REVISION_R2.md"],
    }


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _hash_pin(value):
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def ensure_scientific_check_allowed():
    # A dedicated scientific process cannot also host a unit framework. This
    # process-wide boundary survives thread dispatch and a completed TestCase.
    unit_framework_loaded = any(
        name in ("pytest", "unittest", "django.test") or name.startswith(("_pytest.", "unittest.", "django.test."))
        for name in tuple(sys.modules)
    )
    _require(
        not os.environ.get("PYTEST_CURRENT_TEST") and not unit_framework_loaded,
        "scientific_check_forbidden_in_ordinary_unit_context",
    )


def _point(value):
    pair = tuple(value.get("selected_thresholds") or ())
    index = value.get("selected_index")
    exact_types = len(pair) == 2 and type(pair[0]) is int and (pair[1] is None or type(pair[1]) is int)
    _require(
        exact_types and pair in PAIRS and type(index) is int and 0 <= index < len(PAIRS) and PAIRS[index] == pair,
        "registered_frozen_point_required",
    )
    return pair


def verify_bindings(
    qualification,
    sender_freeze,
    *,
    stage,
    profile,
    qualification_sha256,
    sender_freeze_sha256,
    B_source_hashes,
    receiver_freeze=None,
    receiver_freeze_sha256=None,
    joint_ready=None,
):
    """Reject changed metadata before importing the executor or decoding inputs."""
    _require(
        stage in ("development", "selection", "check", "reproduce") and profile in PROFILES,
        "registered_stage_and_profile_required",
    )
    _require(
        qualification.get("id") == EFFECTIVE_REGISTRATION_ID
        and qualification.get("contract") == "RR01-C4"
        and qualification.get("status") == "QUALIFIED"
        and type(qualification.get("fit")) is int
        and qualification["fit"] == 0
        and set(qualification.get("profiles_qualified", ())) == set(PROFILES)
        and bool(qualification.get("source_hashes")),
        "qualified_common_effective_R1_L1_R2_producer_required",
    )
    identity = registration_identity()
    _require(qualification.get("effective_registration") == identity, "qualification_effective_registration_mismatch")
    _require(
        all(
            qualification["source_hashes"].get(name) == digest for name, digest in registration_source_hashes().items()
        ),
        "current_effective_registration_source_pins_required",
    )
    _require(
        sender_freeze.get("action_profile") == profile
        and sender_freeze.get("split") == "selection"
        and sender_freeze.get("qualification_sha256") == qualification_sha256
        and sender_freeze.get("source_hashes") == qualification["source_hashes"],
        "same_profile_qualified_sender_freeze_required",
    )
    _require(sender_freeze.get("effective_registration") == identity, "sender_effective_registration_mismatch")
    _require(_hash_pin(sender_freeze.get("data_sha256")), "sender_selection_data_pin_required")
    if sender_freeze.get("status") == "INSUFFICIENT_BASELINE_B_NOT_EXECUTED":
        _require(sender_freeze.get("selected_thresholds") is None, "insufficient_sender_cannot_supply_a_point")
        return {"status": "INSUFFICIENT_BASELINE_B_NOT_EXECUTED"}
    _require(sender_freeze.get("status") == "S_FROZEN", "eligible_sender_freeze_required")
    _point(sender_freeze)
    if stage in ("check", "reproduce"):
        _require(receiver_freeze is not None and receiver_freeze_sha256 is not None, "saved_receiver_freeze_required")
        _require(receiver_freeze.get("effective_registration") == identity, "receiver_effective_registration_mismatch")
        _require(_hash_pin(receiver_freeze.get("data_sha256")), "receiver_freeze_selection_data_pin_required")
        _require(
            receiver_freeze.get("status") == "RECEIVER_SELECTION_COMPLETE"
            and receiver_freeze.get("split") == "selection"
            and receiver_freeze.get("action_profile") == profile
            and receiver_freeze.get("qualification_sha256") == qualification_sha256
            and receiver_freeze.get("sender_freeze_sha256") == sender_freeze_sha256
            and receiver_freeze.get("data_sha256") == sender_freeze.get("data_sha256")
            and receiver_freeze.get("B_source_hashes") == B_source_hashes,
            "receiver_freeze_source_sender_or_profile_mismatch",
        )
        _require(set(receiver_freeze.get("views", {})) == set(VIEWS), "both_registered_receiver_views_required")
        for value in receiver_freeze["views"].values():
            if value.get("status") == "B_FROZEN":
                _point(value)
            else:
                _require(
                    value.get("status") == "FAIL_NO_ELIGIBLE_RECEIVER_POINT"
                    and value.get("selected_thresholds") is None,
                    "invalid_receiver_selection_cannot_execute_check",
                )
        _require(
            joint_ready is not None
            and joint_ready.get("status") == "JOINT_READY_CHECK_AUTHORIZED"
            and joint_ready.get("qualification_sha256") == qualification_sha256,
            "root_joint_ready_required",
        )
        _require(joint_ready.get("effective_registration") == identity, "joint_effective_registration_mismatch")
        for kind in ("sender", "receiver"):
            values = joint_ready.get(kind + "_freeze_sha256_by_profile", {})
            _require(
                set(values) == set(PROFILES) and all(_hash_pin(value) for value in values.values()),
                "both_profiles_joint_" + kind + "_freezes_required",
            )
        _require(
            joint_ready.get("sender_freeze_sha256_by_profile", {}).get(profile) == sender_freeze_sha256,
            "joint_sender_freeze_mismatch",
        )
        _require(
            joint_ready.get("receiver_freeze_sha256_by_profile", {}).get(profile) == receiver_freeze_sha256,
            "joint_receiver_freeze_mismatch",
        )
    return {"status": "READY"}


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_development(report, *, profile, qualification_sha256, sender_freeze_sha256, B_source_hashes):
    _require(
        isinstance(report, dict)
        and report.get("status") == "DEVELOPMENT_EXECUTION_COMPLETE_NOT_FROZEN"
        and report.get("split") == "development"
        and report.get("action_profile") == profile
        and report.get("qualification_sha256") == qualification_sha256
        and report.get("sender_freeze_sha256") == sender_freeze_sha256
        and report.get("B_source_hashes") == B_source_hashes
        and report.get("effective_registration") == registration_identity()
        and _hash_pin(report.get("data_sha256"))
        and _hash_pin(report.get("public_sources_sha256")),
        "same_source_profile_completed_development_required",
    )
    candidates = report.get("candidate_summary_sha256", {})
    _require(
        set(candidates) == {str(index) for index in range(len(PAIRS))}
        and all(_hash_pin(value) for value in candidates.values()),
        "full_saved_development_grid_required",
    )


def _digest(path):
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def B_source_hashes():
    return {name: _digest(ROOT / name) for name in B_SOURCE_FILES}


def _common(qualification):
    # Import only after metadata guards, and execute only this checkout's source.
    from scripts.phase4 import rr_run, rr_study

    _require(
        Path(rr_run.__file__).resolve().parents[2] == ROOT and Path(rr_study.__file__).resolve().parents[2] == ROOT,
        "common_runner_must_be_integrated_into_this_checkout",
    )
    rr_study.verify_qualified(qualification)
    return rr_run, rr_study


def _groups(result, arm):
    return {stress: result["groups"][arm + "/" + stress] for stress in STRESSES}


def _save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")


def _run(common, args, anchor, name, arms, *, joint=None):
    runner, _workflow = common
    summary, raw = args.output / (name + ".json"), args.output / (name + ".raw.jsonl")
    if args.stage == "reproduce":
        _require(not summary.exists() and not raw.exists(), "fresh_reproduction_cannot_reuse_cached_run")
    if summary.exists():
        result = _json(summary)
        runner.verify_saved_run(
            result,
            args.inputs,
            raw,
            args.public_sources,
            producer_anchor=anchor,
            arms=arms,
            stresses=STRESSES,
            action_profile=args.profile,
        )
    else:
        result = runner.run_split(
            args.inputs,
            raw,
            arms=arms,
            stresses=STRESSES,
            receiver_plugin=_receiver_plugin(),
            joint_ready=joint,
            public_source_path=args.public_sources,
            producer_anchor=anchor,
            action_profile=args.profile,
        )
        _save(summary, result)
    return result


def _receiver_plugin():
    from scripts.phase4.rr_receiver import ReceiverInformationPlugin

    return ReceiverInformationPlugin()


def verify_fresh_reproduction(result, original):
    for report in (result, original):
        process = report.get("execution_process", {})
        _require(
            type(process.get("pid")) is int
            and process["pid"] > 0
            and type(process.get("created_at_unix")) in (int, float)
            and process["created_at_unix"] > 0,
            "fresh_process_identity_required",
        )
    identities = [
        (report["execution_process"]["pid"], report["execution_process"]["created_at_unix"])
        for report in (result, original)
    ]
    _require(identities[0] != identities[1], "fresh_process_required")
    excluded = ("execution_process", "fresh_process_exact_semantic_parity")
    semantic = [{key: value for key, value in report.items() if key not in excluded} for report in (result, original)]
    _require(semantic[0] == semantic[1], "fresh_receiver_reproduction_mismatch")
    return True


def _process_identity():
    import psutil

    process = psutil.Process()
    return {"pid": process.pid, "created_at_unix": process.create_time()}


def execute(args):
    qualification, sender = _json(args.qualification), _json(args.sender_selection / "S_FREEZE.json")
    q_hash, s_hash = _digest(args.qualification), _digest(args.sender_selection / "S_FREEZE.json")
    b_pins = B_source_hashes()
    frozen = _json(args.receiver_freeze) if args.receiver_freeze is not None else None
    joint = _json(args.joint_ready) if args.joint_ready is not None else None
    binding = verify_bindings(
        qualification,
        sender,
        stage=args.stage,
        profile=args.profile,
        qualification_sha256=q_hash,
        sender_freeze_sha256=s_hash,
        B_source_hashes=b_pins,
        receiver_freeze=frozen,
        receiver_freeze_sha256=_digest(args.receiver_freeze) if frozen is not None else None,
        joint_ready=joint,
    )
    if binding["status"] != "READY":
        _save(
            args.output / "B_NOT_EXECUTED.json",
            {
                **binding,
                "action_profile": args.profile,
                "qualification_sha256": q_hash,
                "sender_freeze_sha256": s_hash,
                "effective_registration": registration_identity(),
            },
        )
        return binding
    if args.stage in ("check", "reproduce"):
        ensure_scientific_check_allowed()
    if args.stage == "reproduce":
        _require(
            args.original is not None and (args.original / "B_RESULT.json").is_file(),
            "original_receiver_result_required",
        )
        _require(not args.output.exists() or not any(args.output.iterdir()), "fresh_reproduction_output_must_be_empty")
    if args.stage == "selection":
        _require(
            args.development_report is not None and args.development_report.is_file(),
            "completed_development_report_required",
        )
        development = _json(args.development_report)
        verify_development(
            development,
            profile=args.profile,
            qualification_sha256=q_hash,
            sender_freeze_sha256=s_hash,
            B_source_hashes=b_pins,
        )
        for index, digest in development["candidate_summary_sha256"].items():
            candidate = args.development_report.parent / f"receiver-candidate-{index}.json"
            _require(candidate.is_file() and _digest(candidate) == digest, "saved_development_candidate_changed")
    common = _common(qualification)
    anchor = {"source_hashes": qualification["source_hashes"], "qualification_sha256": q_hash}
    manifest = _json(args.inputs.parent / "DATA_MANIFEST.json")
    split = "check" if args.stage == "reproduce" else args.stage
    _require(manifest.get("effective_registration") == registration_identity(), "input_effective_registration_mismatch")
    _require(
        manifest.get("split") == split and manifest.get("sha256") == _digest(args.inputs),
        "shared_input_manifest_mismatch",
    )
    _require(args.public_sources.is_file(), "saved_common_public_sources_required")
    _require(B_source_hashes() == b_pins, "B_source_changed_before_execution")
    if args.stage == "selection":
        _require(manifest["sha256"] == sender["data_sha256"], "receiver_and_sender_selection_inputs_must_match")
        index = sender["selected_index"]
        baseline = _json(args.sender_selection / f"candidate-{index}.json")
        common[0].verify_saved_run(
            baseline,
            args.inputs,
            args.sender_selection / f"candidate-{index}.raw.jsonl",
            args.public_sources,
            producer_anchor=anchor,
            arms={"sender": tuple(sender["selected_thresholds"])},
            stresses=STRESSES,
            action_profile=args.profile,
        )
    else:
        baseline = _run(
            common, args, anchor, "sender-reference", {"sender": tuple(sender["selected_thresholds"])}, joint=joint
        )
    reference = _groups(baseline, "sender")
    report = {
        "id": "RR01-B-R1+L1+CHECK-R2",
        "effective_registration": registration_identity(),
        "effective_registration_id": EFFECTIVE_REGISTRATION_ID,
        "effective_registration_source_sha256": registration_source_hashes(),
        "effective_check_seeds": list(CHECK_SEEDS),
        "split": split,
        "action_profile": args.profile,
        "interpretation": "FUNCTIONAL_L1_CONDITIONAL" if args.profile == PROFILES[0] else "DIAGNOSTIC_ONLY",
        "qualification_sha256": q_hash,
        "source_hashes": qualification["source_hashes"],
        "B_source_hashes": b_pins,
        "sender_freeze_sha256": s_hash,
        "data_sha256": manifest["sha256"],
        "public_sources_sha256": _digest(args.public_sources),
        "sender_reference_raw_sha256": baseline["raw_sha256"],
        "views": {},
        "execution_process": _process_identity(),
    }
    if args.stage in ("development", "selection"):
        candidates = {view: [] for view in VIEWS}
        for index, pair in enumerate(PAIRS):
            result = _run(common, args, anchor, f"receiver-candidate-{index}", {view: pair for view in VIEWS})
            for view in VIEWS:
                candidates[view].append((pair, _groups(result, view)))
            print(f"{args.stage}: receiver pair {index + 1}/9 saved", flush=True)
        report["candidate_summary_sha256"] = {
            str(index): _digest(args.output / f"receiver-candidate-{index}.json") for index in range(len(PAIRS))
        }
        if args.stage == "selection":
            report["views"] = {view: select_receiver(rows, reference) for view, rows in candidates.items()}
            statuses = {value["status"] for value in report["views"].values()}
            report["status"] = next(
                (status for status in ("INVALID", "INSUFFICIENT") if status in statuses), "RECEIVER_SELECTION_COMPLETE"
            )
            report["development_report_sha256"] = _digest(args.development_report)
            _require(B_source_hashes() == b_pins, "B_source_changed_during_selection")
            common[1].verify_qualified(qualification)
            _save(args.output / "B_FREEZE.json", report)
        else:
            report.update(status="DEVELOPMENT_EXECUTION_COMPLETE_NOT_FROZEN", candidate_views=list(VIEWS))
            _require(B_source_hashes() == b_pins, "B_source_changed_during_development")
            common[1].verify_qualified(qualification)
            _save(args.output / "B_DEVELOPMENT.json", report)
    else:
        raw_pins = {}
        for view in VIEWS:
            point = frozen["views"][view]
            if point["status"] != "B_FROZEN":
                report["views"][view] = {
                    "primary_status": "FAIL_NO_ELIGIBLE_RECEIVER_POINT",
                    "full_stress_status": "FAIL_NO_ELIGIBLE_RECEIVER_POINT",
                }
                continue
            result = _run(common, args, anchor, view, {view: tuple(point["selected_thresholds"])}, joint=joint)
            report["views"][view] = receiver_check_gate(_groups(result, view), reference, action_profile=args.profile)
            raw_pins[view] = result["raw_sha256"]
        incident_point = frozen["views"]["sender_receiver_incident"]
        if incident_point["status"] == "B_FROZEN":
            paired = _run(
                common,
                args,
                anchor,
                "receiver-at-incident-point",
                {"sender_receiver": tuple(incident_point["selected_thresholds"])},
                joint=joint,
            )
            report["receiver_at_incident_point"] = {
                "thresholds": incident_point["selected_thresholds"],
                "raw_sha256": paired["raw_sha256"],
                "groups": _groups(paired, "sender_receiver"),
                "interpretation": "fixed_threshold_nested_information_ablation_not_a_new_selected_point",
            }
            raw_pins["receiver_at_incident_point"] = paired["raw_sha256"]
        report.update(
            status="CHECK_EXECUTION_COMPLETE",
            receiver_freeze_sha256=_digest(args.receiver_freeze),
            raw_sha256_by_view=raw_pins,
            primary_status=report["views"]["sender_receiver_incident"]["primary_status"],
            full_stress_status=report["views"]["sender_receiver_incident"]["full_stress_status"],
        )
        _require(B_source_hashes() == b_pins, "B_source_changed_during_check")
        common[1].verify_qualified(qualification)
        if args.stage == "reproduce":
            _require(args.original is not None, "original_receiver_result_required")
            original = _json(args.original / "B_RESULT.json")
            report["fresh_process_exact_semantic_parity"] = verify_fresh_reproduction(report, original)
        _save(args.output / "B_RESULT.json", report)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("development", "selection", "check", "reproduce"))
    for name in ("qualification", "sender-selection", "inputs", "public-sources", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile", choices=PROFILES, required=True)
    for name in ("joint-ready", "receiver-freeze", "original", "development-report"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    target = args.output.resolve()
    boundary = (ROOT / ".local/phase4").resolve()
    _require(
        target.is_relative_to(boundary) and target != boundary and target.name.startswith("receiver-"),
        "dedicated_receiver_output_directory_required",
    )
    result = execute(args)
    print(
        json.dumps(
            {
                "status": result["status"],
                "action_profile": args.profile,
                "primary_status": result.get("primary_status"),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
