"""Workflow admission controls use tiny opaque fixtures, never study labels."""

import json
import sys

import pytest

from scripts.phase4 import rr_study
from scripts.phase4.rr_admission import registration_identity
from scripts.phase4.rr_core import ACTION_PROFILES, LEGAL_PROFILE
from scripts.phase4.rr_run import sha256


def test_selection_rejects_development_manifest_before_input_decode(tmp_path, monkeypatch):
    qualification = tmp_path / "qualification.json"
    rr_study.write_json(qualification, {"status": "QUALIFIED", "source_hashes": rr_study.source_hashes(),
                                       "effective_registration": registration_identity(),
                                       "profiles_qualified": list(ACTION_PROFILES)})
    inputs = tmp_path / "inputs" / "opaque.inputs.jsonl"
    inputs.parent.mkdir()
    inputs.write_text("not a decoded study input", encoding="utf-8")
    rr_study.write_json(inputs.parent / "DATA_MANIFEST.json", {"split": "development", "sha256": sha256(inputs)})
    monkeypatch.setattr(sys, "argv", ["rr_study", "selection", "--output", str(tmp_path / "selection" / LEGAL_PROFILE),
                                      "--qualification", str(qualification), "--profile", LEGAL_PROFILE,
                                      "--inputs", str(inputs)])
    with pytest.raises(ValueError, match="input manifest split mismatch"):
        rr_study.main()
    assert not list(tmp_path.rglob("*.raw.jsonl"))


@pytest.mark.parametrize("mutation", ["stale_source", "missing_control", "failed_control"])
def test_bank_qualification_requires_current_sources_and_all_l1_controls(mutation):
    parity = {"tiny_money": "expected"}
    witness = {"status": "PASS", "canonical_parity": parity, "profiles_qualified": list(ACTION_PROFILES),
               "source_sha256": {"bank/rr_policy.py": rr_study.source_hashes()["bank/rr_policy.py"]},
               "legal_profile_controls": {name: {"status": "PASS"} for name in (
                   "calendar_anchor", "immediate_valid_confirmation", "proper_information", "challenge_refresh",
                   "real_B_positive_floor", "latest_retraction", "terminal_zero_reserve")}}
    if mutation == "stale_source":
        witness["source_sha256"]["bank/rr_policy.py"] = "0" * 64
    elif mutation == "missing_control":
        del witness["legal_profile_controls"]["real_B_positive_floor"]
    else:
        witness["legal_profile_controls"]["calendar_anchor"]["status"] = "FAIL"
    with pytest.raises(ValueError, match="bank witness"):
        rr_study.validate_bank_witness(witness, parity)


def test_json_evidence_bytes_are_portable_lf(tmp_path):
    path = tmp_path / "new.json"
    rr_study.write_json(path, {"profile": LEGAL_PROFILE})
    assert b"\r" not in path.read_bytes()
    assert json.loads(path.read_text(encoding="utf-8"))["profile"] == LEGAL_PROFILE


def test_check_rejects_a_development_sender_freeze_before_generation(tmp_path, monkeypatch):
    def forbidden_generator(*args, **kwargs):
        raise AssertionError("protected generator dispatch must not occur in this unit fixture")

    monkeypatch.setattr(rr_study, "_write_split", forbidden_generator)
    qualification = tmp_path / "qualification.json"
    rr_study.write_json(qualification, {"status": "QUALIFIED", "source_hashes": rr_study.source_hashes(),
                                       "effective_registration": registration_identity(),
                                       "profiles_qualified": list(ACTION_PROFILES)})
    selection = tmp_path / "selection" / LEGAL_PROFILE
    freeze = selection / "S_FREEZE.json"
    rr_study.write_json(freeze, {"status": "S_FROZEN", "qualification_sha256": sha256(qualification),
                                "action_profile": LEGAL_PROFILE, "split": "development", "selected_thresholds": [0, None]})
    joint = tmp_path / "joint.json"
    rr_study.write_json(joint, {"status": "JOINT_READY_CHECK_AUTHORIZED", "qualification_sha256": sha256(qualification),
                              "sender_freeze_sha256_by_profile": {LEGAL_PROFILE: sha256(freeze)}})
    monkeypatch.setattr(sys, "argv", ["rr_study", "check", "--output", str(tmp_path / "check" / LEGAL_PROFILE),
                                      "--qualification", str(qualification), "--profile", LEGAL_PROFILE,
                                      "--original", str(selection), "--joint-ready", str(joint)])
    with pytest.raises(ValueError, match="selection sender freeze required"):
        rr_study.main()
    assert not list(tmp_path.rglob("check.inputs.jsonl"))
