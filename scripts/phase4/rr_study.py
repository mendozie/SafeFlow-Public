"""Prospective RR01 workflow CLI: qualification, development, selection and gated check."""

import argparse
import importlib.metadata
import json
import platform
import subprocess
import sys
from pathlib import Path

from scripts.phase4.rr_admission import ensure_check_outside_unit_context, registration_identity, validate_data_manifest
from scripts.phase4.rr_core import ACTION_PROFILES, DIAGNOSTIC_PROFILE, THRESHOLD_PAIRS, Instruction
from scripts.phase4.rr_metrics import a_gate, select_sender
from scripts.phase4.rr_money import FastBank
from scripts.phase4.rr_receiver import ReceiverInformationPlugin
from scripts.phase4.rr_run import canonical_json, run_split, sha256, verify_saved_run
from scripts.phase4.rr_world import ROOT, STRESSES, _write_split, write_split

SOURCE_FILES = (
    ".gitattributes",
    "scripts/phase4/rr_admission.py",
    "scripts/phase4/rr_core.py", "scripts/phase4/rr_money.py", "scripts/phase4/rr_world.py",
    "scripts/phase4/rr_run.py", "scripts/phase4/rr_metrics.py", "scripts/phase4/rr_study.py",
    "bank/rr_policy.py", "bank/rr_settings.py", "bank/services.py", "bank/authorization.py",
    "scripts/phase4/rr_bank_witness.py", "safeflow/rules.py", "safeflow/features.py", "safeflow/contracts.py",
    "docs/phase4/risk-receiver/REGISTRATION.json", "docs/phase4/risk-receiver/PROTOCOL.md",
    "docs/phase4/risk-receiver/CORE_CONTRACT.md",
    "docs/phase4/risk-receiver/LEGAL_PROFILE.md", "docs/phase4/risk-receiver/LEGAL_PROFILE.json",
    "docs/phase4/risk-receiver/CHECK_REVISION_R2.md", "docs/phase4/risk-receiver/CHECK_REVISION_R2.json",
    "scripts/phase4/rr_receiver.py", "scripts/phase4/receiver_information.py",
    "scripts/phase4/receiver_information_bank.py", "scripts/phase4/receiver_information_settings.py",
    "scripts/phase4/receiver_observation_v1.py",
    "bank/models.py", "bank/authorization_models.py", "bank/authorization_demo_urls.py",
    "bank/financial_events.py", "bank/financial_models.py", "bank/login_context.py", "bank/login_context_models.py",
    "bank/authentication.py", "bank/urls.py", "bank/settings.py",
)


def source_hashes():
    return {name: sha256(ROOT / name) for name in SOURCE_FILES}


def write_json(path, value):
    path = Path(path)
    if path.exists():
        raise ValueError("preserve existing evidence: " + path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")


def fast_parity():
    result = {}
    for name, action, possession in (("allow", "allow", None), ("key", "independent_challenge", True),
                                      ("wrong_key", "independent_challenge", False), ("no_key", "independent_challenge", None),
                                      ("decline", "final_decline", None), ("legacy", "legacy_confirm", None)):
        bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
        item = Instruction("w", "p", "s", "r", 12345, 10000000, 50)
        bank.create(item, action, "owner", policy={"version": "RR01-C2"})
        if action == "independent_challenge":
            options = bank.options("p", "owner", wall_at=0)
            if possession is not None:
                from scripts.phase4.rr_money import MoneyError
                try:
                    bank.complete("p", "owner", bank.actor_assertion(options, possesses_key=possession), wall_at=2, now=10000002)
                except MoneyError as error:
                    if str(error) != "independent_credential_proof_rejected":
                        raise
        if action == "legacy_confirm":
            bank.confirm("p", "owner", 10000002)
        bank.advance(10000000 + 48 * 3600)
        receipt = bank.receipt("p")
        result[name] = {"state": receipt["state"], "source_delta_minor": receipt["balances"]["s"] - 100000,
                        "recipient_delta_minor": receipt["balances"]["r"] - 20000, "reserved_minor": receipt["reserved"],
                        "target_ledger_count": receipt["ledger_count"], "target_ledger_sum_minor": receipt["ledger_sum"]}
    return result


def verify_qualified(qualification):
    if qualification["status"] != "QUALIFIED" or qualification["source_hashes"] != source_hashes():
        raise ValueError("qualification source pins changed")
    if qualification.get("effective_registration") != registration_identity():
        raise ValueError("qualification effective registration changed")


def validate_bank_witness(bank, parity):
    if bank.get("status") != "PASS" or bank.get("canonical_parity") != parity:
        raise ValueError("bank witness monetary parity qualification failed")
    if set(bank.get("profiles_qualified", ())) != set(ACTION_PROFILES):
        raise ValueError("bank witness qualification for both registered profiles required")
    controls = bank.get("legal_profile_controls", {})
    required = ("calendar_anchor", "immediate_valid_confirmation", "proper_information", "challenge_refresh",
                "real_B_positive_floor", "latest_retraction", "terminal_zero_reserve")
    if any(controls.get(name, {}).get("status") != "PASS" for name in required):
        raise ValueError("bank witness L1 controls incomplete or failing")
    pins = bank.get("source_sha256", {})
    if not pins or any(not (ROOT / name).is_file() or sha256(ROOT / name) != digest for name, digest in pins.items()):
        raise ValueError("bank witness source pins changed")


def validate_joint_ready(joint, qualification_sha256):
    if (joint.get("status") != "JOINT_READY_CHECK_AUTHORIZED"
            or joint.get("qualification_sha256") != qualification_sha256
            or joint.get("effective_registration") != registration_identity()):
        raise ValueError("joint-ready receipt does not match current producer and effective registration")
    for name in ("sender_freeze_sha256_by_profile", "receiver_freeze_sha256_by_profile"):
        pins = joint.get(name, {})
        if (set(pins) != set(ACTION_PROFILES)
                or any(type(value) is not str or len(value) != 64
                       or any(character not in "0123456789abcdef" for character in value) for value in pins.values())):
            raise ValueError("joint-ready requires frozen A/B hashes for both profiles")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("qualify", "development", "selection", "check", "reproduce"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--qualification", type=Path)
    parser.add_argument("--bank-witness", type=Path)
    parser.add_argument("--test-evidence", type=Path)
    parser.add_argument("--review-evidence", type=Path)
    parser.add_argument("--joint-ready", type=Path)
    parser.add_argument("--original", type=Path)
    parser.add_argument("--profile", choices=ACTION_PROFILES)
    parser.add_argument("--inputs", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.action == "qualify":
        for value in (args.bank_witness, args.test_evidence, args.review_evidence):
            if value is None or not value.is_file():
                raise ValueError("actual bank/test/independent review evidence required")
        bank = json.loads(args.bank_witness.read_text(encoding="utf-8"))
        parity = fast_parity()
        validate_bank_witness(bank, parity)
        if "passed" not in args.test_evidence.read_text(encoding="utf-8") or "failed" in args.test_evidence.read_text(encoding="utf-8"):
            raise ValueError("failing or absent test evidence")
        # Parent inspects the referenced independent report and resolutions before this command.
        qualification = {"id": registration_identity()["id"], "contract": "RR01-C4", "status": "QUALIFIED", "fit": 0,
                         "effective_registration": registration_identity(),
                         "profiles_qualified": list(ACTION_PROFILES),
                         "legal_profile_root_commit": "9072b5d0716ae722b9e2a4c00e8afae50a889ef2",
                         "receiver_provider_root_commit": "f9f72ad17ac3909fad78012bd2b8ac6537d341f5",
                         "source_hashes": source_hashes(), "canonical_parity": parity,
                         "bank_witness_sha256": sha256(args.bank_witness), "test_evidence_sha256": sha256(args.test_evidence),
                         "review_evidence_sha256": sha256(args.review_evidence),
                         "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                         "python": sys.version, "platform": platform.platform(),
                         "versions": {n: importlib.metadata.version(n) for n in ("Django", "fido2", "cryptography", "psycopg", "pytest", "psutil")},
                         "boundary": "conditional_memory; actual_postgresql_tiny_parity; no_population_or_concurrency_claim"}
        write_json(args.output / "QUALIFICATION.json", qualification)
        print("QUALIFIED: six actual-bank terminal money parity controls; source pins saved")
        return
    if args.qualification is None:
        raise ValueError("--qualification required")
    qualification = json.loads(args.qualification.read_text(encoding="utf-8"))
    verify_qualified(qualification)
    if args.profile is None or args.profile not in qualification.get("profiles_qualified", ()):
        raise ValueError("qualified --profile required for every scientific run")
    profile = args.profile
    plugin = ReceiverInformationPlugin()
    producer_anchor = {"source_hashes": qualification["source_hashes"], "qualification_sha256": sha256(args.qualification)}
    split = args.action
    joint = None
    if args.action in ("check", "reproduce"):
        if args.joint_ready is None:
            raise ValueError("root joint-ready receipt required before check")
        joint = json.loads(args.joint_ready.read_text(encoding="utf-8"))
        if joint.get("status") != "JOINT_READY_CHECK_AUTHORIZED" or joint.get("qualification_sha256") != sha256(args.qualification):
            raise ValueError("joint-ready receipt does not match producer qualification")
        if args.original is None:
            raise ValueError("--original selection/check directory required")
        frozen_path = (args.original / "S_FREEZE.json" if args.action == "check"
                       else args.original.parents[1] / "selection" / profile / "S_FREEZE.json")
        frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
        if frozen["status"] != "S_FROZEN" or frozen["qualification_sha256"] != sha256(args.qualification):
            raise ValueError("eligible frozen S required")
        if frozen.get("split") != "selection":
            raise ValueError("selection sender freeze required")
        if frozen["action_profile"] != profile:
            raise ValueError("profile-specific frozen S required")
        if frozen.get("effective_registration") != qualification["effective_registration"]:
            raise ValueError("sender freeze effective registration mismatch")
        validate_joint_ready(joint, sha256(args.qualification))
        approved_freezes = joint.get("sender_freeze_sha256_by_profile", {})
        if approved_freezes.get(profile) != sha256(frozen_path):
            raise ValueError("joint-ready sender freeze mismatch")
        split = "check"
    input_path = args.inputs or args.output.parent / "inputs" / (split + ".inputs.jsonl")
    if split == "check":
        ensure_check_outside_unit_context("workflow generation or decoding")
    input_dir = input_path.parent
    public_source_path = input_dir / "public-sources.jsonl"
    if args.action == "reproduce":
        input_path = args.inputs or args.original.parent / "inputs/check.inputs.jsonl"
        input_dir = input_path.parent
        public_source_path = args.output / "public-sources.jsonl"
        dataset = json.loads((input_dir / "DATA_MANIFEST.json").read_text(encoding="utf-8"))
        validate_data_manifest(dataset, split)
        if dataset["sha256"] != sha256(input_path):
            raise ValueError("saved input changed")
        dataset = {**dataset, "saved_input_replay": True}
    elif not input_path.exists():
        dataset = (_write_split(split, input_path) if split == "check" else write_split(split, input_path, qualification))
        write_json(input_dir / "DATA_MANIFEST.json", dataset)
    else:
        dataset = json.loads((input_dir / "DATA_MANIFEST.json").read_text(encoding="utf-8"))
        validate_data_manifest(dataset, split)
        if dataset["sha256"] != sha256(input_path):
            raise ValueError("saved input changed")
    validate_data_manifest(dataset, split)
    summary_path = args.output / "BASELINES.json"
    if not summary_path.exists():
        arms = {"legacy": (0, None), "challenge_all": (0, None)}
        if split == "check":
            arms["sender"] = tuple(frozen["selected_thresholds"])
        baseline = run_split(input_path, args.output / "baselines.raw.jsonl", arms=arms,
                             stresses=(*STRESSES, "stolen_key_ato"), joint_ready=joint,
                             public_source_path=public_source_path, producer_anchor=producer_anchor,
                             receiver_plugin=plugin, action_profile=profile)
        write_json(summary_path, baseline)
    else:
        baseline = json.loads(summary_path.read_text(encoding="utf-8"))
        arms = {"legacy": (0, None), "challenge_all": (0, None)}
        if split == "check":
            arms["sender"] = tuple(frozen["selected_thresholds"])
        verify_saved_run(baseline, input_path, args.output / "baselines.raw.jsonl", public_source_path,
                         producer_anchor=producer_anchor, arms=arms, stresses=(*STRESSES, "stolen_key_ato"), action_profile=profile)
    if split in ("development", "selection"):
        candidates = []
        for index, thresholds in enumerate(THRESHOLD_PAIRS):
            candidate_path = args.output / f"candidate-{index}.json"
            if not candidate_path.exists():
                result = run_split(input_path, args.output / f"candidate-{index}.raw.jsonl", arms={"sender": thresholds},
                                   public_source_path=public_source_path, producer_anchor=producer_anchor,
                                   receiver_plugin=plugin, action_profile=profile)
                write_json(candidate_path, result)
            else:
                result = json.loads(candidate_path.read_text(encoding="utf-8"))
                verify_saved_run(result, input_path, args.output / f"candidate-{index}.raw.jsonl", public_source_path,
                                 producer_anchor=producer_anchor, arms={"sender": thresholds}, stresses=STRESSES, action_profile=profile)
            candidates.append((thresholds, {stress: result["groups"]["sender/" + stress] for stress in STRESSES}))
            print(f"{split}: candidate {index+1}/9 saved", flush=True)
        all_groups = {stress: baseline["groups"]["challenge_all/" + stress] for stress in STRESSES}
        freeze = select_sender(candidates, all_groups)
        if freeze["selected_thresholds"] is not None:
            freeze["A_gate"] = a_gate(candidates[freeze["selected_index"]][1], all_groups)
        freeze.update(qualification_sha256=sha256(args.qualification), data_sha256=dataset["sha256"],
                      effective_registration=qualification["effective_registration"],
                      source_hashes=qualification["source_hashes"], split=split, action_profile=profile,
                      interpretation="DIAGNOSTIC_ONLY" if profile == DIAGNOSTIC_PROFILE else "FUNCTIONAL_L1_CONDITIONAL")
        write_json(args.output / ("S_FREEZE.json" if split == "selection" else "DEVELOPMENT.json"), freeze)
        print(canonical_json({key: freeze[key] for key in ("status", "selected_thresholds", "split")}))
    else:
        all_groups = {stress: baseline["groups"]["challenge_all/" + stress] for stress in STRESSES}
        s_groups = {stress: baseline["groups"]["sender/" + stress] for stress in STRESSES}
        result = {"id": "RR01-A-R1+L1", "action_profile": profile, "gate": a_gate(s_groups, all_groups),
                  "effective_registration": qualification["effective_registration"],
                  "interpretation": "DIAGNOSTIC_ONLY" if profile == DIAGNOSTIC_PROFILE else "FUNCTIONAL_L1_CONDITIONAL",
                  "selected_thresholds": frozen["selected_thresholds"], "data_sha256": dataset["sha256"],
                  "qualification_sha256": sha256(args.qualification), "raw_sha256": baseline["raw_sha256"],
                  "public_sources_sha256": baseline["public_sources_sha256"], "support": baseline["support"]}
        if args.action == "reproduce":
            original = json.loads((args.original / "A_RESULT.json").read_text(encoding="utf-8"))
            result["fresh_process_exact_semantic_parity"] = all(result[key] == original[key] for key in
                ("gate", "selected_thresholds", "data_sha256", "raw_sha256", "public_sources_sha256", "support"))
            if not result["fresh_process_exact_semantic_parity"]:
                raise ValueError("fresh process result mismatch")
        write_json(args.output / "A_RESULT.json", result)
        print(canonical_json({"status": result["gate"]["status"], "thresholds": result["selected_thresholds"],
                              "fresh_process_parity": result.get("fresh_process_exact_semantic_parity")}))


if __name__ == "__main__":
    main()
