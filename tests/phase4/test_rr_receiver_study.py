"""Metadata gate controls, without any generated episodes or check data."""

import copy
import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts.phase4 import rr_receiver_study as study
from scripts.phase4.rr_receiver_study import verify_bindings

PROFILE = "ordinary_account_confirm"
REGISTRATION_IDENTITY = {
    "id": "RR01-R1+RR01-L1+RR01-CHECK-R2",
    "check_revision_id": "RR01-CHECK-R2",
    "check_revision_root_commit": "ab5275afe536afea4bb8255a6607457799e3c4a7",
    "check_revision_json_sha256": "03a44364d0cc748359daa261f392d24a9f6e6917b2efc77c74f0def6f622e093",
    "check_revision_md_sha256": "cf20f59bfbffad58981872e18af423776a477e29a139217b614b33c992993cb6",
}


def receipts():
    qualification = {
        "id": "RR01-R1+RR01-L1+RR01-CHECK-R2",
        "contract": "RR01-C4",
        "status": "QUALIFIED",
        "fit": 0,
        "profiles_qualified": [PROFILE, "diagnostic_permanent_decline"],
        "source_hashes": study.registration_source_hashes() | {"source": "a" * 64},
        "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
    }
    sender = {
        "status": "S_FROZEN",
        "split": "selection",
        "action_profile": PROFILE,
        "selected_thresholds": [0, None],
        "selected_index": 0,
        "qualification_sha256": "1" * 64,
        "source_hashes": qualification["source_hashes"],
        "data_sha256": "2" * 64,
        "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
    }
    receiver = {
        "status": "RECEIVER_SELECTION_COMPLETE",
        "split": "selection",
        "action_profile": PROFILE,
        "qualification_sha256": "1" * 64,
        "sender_freeze_sha256": "3" * 64,
        "data_sha256": "2" * 64,
        "B_source_hashes": {"b": "b" * 64},
        "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
        "views": {
            "sender_receiver": {"status": "B_FROZEN", "selected_thresholds": [1, None], "selected_index": 1},
            "sender_receiver_incident": {"status": "B_FROZEN", "selected_thresholds": [0, 6], "selected_index": 6},
        },
    }
    joint = {
        "status": "JOINT_READY_CHECK_AUTHORIZED",
        "qualification_sha256": "1" * 64,
        "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
        "sender_freeze_sha256_by_profile": {PROFILE: "3" * 64, "diagnostic_permanent_decline": "d" * 64},
        "receiver_freeze_sha256_by_profile": {PROFILE: "4" * 64, "diagnostic_permanent_decline": "e" * 64},
    }
    kwargs = {
        "stage": "check",
        "profile": PROFILE,
        "qualification_sha256": "1" * 64,
        "sender_freeze_sha256": "3" * 64,
        "receiver_freeze_sha256": "4" * 64,
        "B_source_hashes": {"b": "b" * 64},
        "receiver_freeze": receiver,
        "joint_ready": joint,
    }
    return qualification, sender, kwargs


def test_check_requires_joint_root_approval_of_the_exact_receiver_freeze():
    qualification, sender, kwargs = receipts()
    kwargs["joint_ready"]["receiver_freeze_sha256_by_profile"][PROFILE] = "9" * 64
    with pytest.raises(ValueError, match="receiver_freeze"):
        verify_bindings(qualification, sender, **kwargs)


def test_same_profile_freezes_and_pins_admit_the_saved_points():
    qualification, sender, kwargs = receipts()
    saved = copy.deepcopy((qualification, sender, kwargs))
    assert verify_bindings(qualification, sender, **kwargs)["status"] == "READY"
    assert (qualification, sender, kwargs) == saved


@pytest.mark.parametrize("field", ["action_profile", "qualification_sha256", "data_sha256", "B_source_hashes"])
def test_changed_receiver_freeze_metadata_cannot_be_reused_for_check(field):
    qualification, sender, kwargs = receipts()
    kwargs["receiver_freeze"][field] = "changed"
    with pytest.raises(ValueError, match="receiver_freeze"):
        verify_bindings(qualification, sender, **kwargs)


def test_missing_or_nonmatching_joint_ready_stays_closed():
    qualification, sender, kwargs = receipts()
    kwargs["joint_ready"] = None
    with pytest.raises(ValueError, match="joint_ready"):
        verify_bindings(qualification, sender, **kwargs)
    kwargs["joint_ready"] = {"status": "JOINT_READY_CHECK_AUTHORIZED", "qualification_sha256": "0" * 64}
    with pytest.raises(ValueError, match="joint_ready"):
        verify_bindings(qualification, sender, **kwargs)


def test_sender_freeze_from_another_profile_cannot_be_reused():
    qualification, sender, kwargs = receipts()
    sender["action_profile"] = "diagnostic_permanent_decline"
    with pytest.raises(ValueError, match="same_profile"):
        verify_bindings(qualification, sender, **kwargs)


def test_no_eligible_sender_leaves_B_unexecuted():
    qualification, sender, kwargs = receipts()
    sender.update(status="INSUFFICIENT_BASELINE_B_NOT_EXECUTED", selected_thresholds=None)
    assert verify_bindings(qualification, sender, **kwargs)["status"] == "INSUFFICIENT_BASELINE_B_NOT_EXECUTED"


def test_selection_needs_qualified_both_profile_source_even_before_check():
    qualification, sender, kwargs = receipts()
    kwargs.update(stage="selection", receiver_freeze=None, receiver_freeze_sha256=None, joint_ready=None)
    qualification["profiles_qualified"] = ["diagnostic_permanent_decline"]
    with pytest.raises(ValueError, match="qualified_common"):
        verify_bindings(qualification, sender, **kwargs)


def test_frozen_boolean_threshold_cannot_impersonate_the_registered_integer_pair():
    qualification, sender, kwargs = receipts()
    kwargs["receiver_freeze"]["views"]["sender_receiver"]["selected_thresholds"] = [True, None]
    with pytest.raises(ValueError, match="registered_frozen_point"):
        verify_bindings(qualification, sender, **kwargs)


def write_metadata(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_denied_check_does_not_import_the_common_executor_or_open_input_files(tmp_path, monkeypatch):
    qualification, sender, kwargs = receipts()
    q_path, s_path, b_path, joint_path = (
        tmp_path / "Q.json",
        tmp_path / "sender/S_FREEZE.json",
        tmp_path / "B.json",
        tmp_path / "JOINT.json",
    )
    q_hash = write_metadata(q_path, qualification)
    sender["qualification_sha256"] = q_hash
    s_hash = write_metadata(s_path, sender)
    receiver = kwargs["receiver_freeze"]
    receiver.update(qualification_sha256=q_hash, sender_freeze_sha256=s_hash, B_source_hashes=study.B_source_hashes())
    write_metadata(b_path, receiver)
    joint = kwargs["joint_ready"]
    joint.update(
        qualification_sha256=q_hash,
        sender_freeze_sha256_by_profile={PROFILE: s_hash, "diagnostic_permanent_decline": "d" * 64},
        receiver_freeze_sha256_by_profile={PROFILE: "9" * 64, "diagnostic_permanent_decline": "e" * 64},
    )
    write_metadata(joint_path, joint)
    opened = []
    original_read = study._json

    def read_metadata(path):
        opened.append(path)
        return original_read(path)

    def forbidden_executor(_qualification):
        raise AssertionError("executor imported before authorization")

    monkeypatch.setattr(study, "_json", read_metadata)
    monkeypatch.setattr(study, "_common", forbidden_executor)
    args = SimpleNamespace(
        stage="check",
        profile=PROFILE,
        qualification=q_path,
        sender_selection=s_path.parent,
        receiver_freeze=b_path,
        joint_ready=joint_path,
        inputs=tmp_path / "DO_NOT_READ_CHECK.jsonl",
        public_sources=tmp_path / "DO_NOT_READ_SOURCES.jsonl",
        output=tmp_path / "output",
        original=None,
    )
    with pytest.raises(ValueError, match="joint_receiver_freeze"):
        study.execute(args)
    assert opened == [q_path, s_path, b_path, joint_path]
    assert not args.output.exists()


def test_two_absent_selection_data_hashes_do_not_count_as_matching_saved_inputs():
    qualification, sender, kwargs = receipts()
    del sender["data_sha256"]
    del kwargs["receiver_freeze"]["data_sha256"]
    with pytest.raises(ValueError, match="selection_data_pin"):
        verify_bindings(qualification, sender, **kwargs)


def test_fresh_reproduction_cannot_reuse_an_existing_summary(tmp_path):
    path = tmp_path / "sender-reference.json"
    write_metadata(path, {"literal": True})
    calls = []

    class StubRunner:
        def verify_saved_run(self, *args, **kwargs):
            calls.append("verify_saved_run")

    args = SimpleNamespace(
        stage="reproduce",
        output=tmp_path,
        inputs=tmp_path / "unused-inputs",
        public_sources=tmp_path / "unused-sources",
        profile=PROFILE,
    )
    with pytest.raises(ValueError, match="fresh_reproduction"):
        study._run((StubRunner(), None), args, {}, "sender-reference", {"sender": (0, None)})
    assert not calls


def test_selection_cannot_skip_the_same_source_profile_development_stage():
    with pytest.raises(ValueError, match="development"):
        study.verify_development(
            None,
            profile=PROFILE,
            qualification_sha256="1" * 64,
            sender_freeze_sha256="3" * 64,
            B_source_hashes={"b": "b" * 64},
        )


def test_a_new_output_directory_does_not_prove_a_new_process():
    report = {"primary_status": "FAIL", "execution_process": {"pid": 101, "created_at_unix": 1.0}}
    with pytest.raises(ValueError, match="fresh_process"):
        study.verify_fresh_reproduction(copy.deepcopy(report), report)


def test_a_fresh_process_still_cannot_change_measured_semantics():
    original = {"primary_status": "FAIL", "execution_process": {"pid": 101, "created_at_unix": 1.0}}
    changed = {"primary_status": "PASS", "execution_process": {"pid": 102, "created_at_unix": 2.0}}
    with pytest.raises(ValueError, match="reproduction_mismatch"):
        study.verify_fresh_reproduction(changed, original)


def test_extra_process_metadata_cannot_impersonate_a_different_process():
    original = {
        "primary_status": "FAIL",
        "execution_process": {"pid": 101, "created_at_unix": 1.0, "note": "annotation"},
    }
    result = {"primary_status": "FAIL", "execution_process": {"pid": 101, "created_at_unix": 1.0}}
    with pytest.raises(ValueError, match="fresh_process"):
        study.verify_fresh_reproduction(result, original)


def test_ordinary_pytest_context_cannot_dispatch_scientific_check():
    with pytest.raises(ValueError, match="unit_context"):
        study.ensure_scientific_check_allowed()


def test_stale_C3_metadata_cannot_admit_the_effective_R2_experiment():
    qualification, sender, kwargs = receipts()
    qualification.update(id="RR01-R1+RR01-L1", contract="RR01-C3")
    with pytest.raises(ValueError, match="qualified_common"):
        verify_bindings(qualification, sender, **kwargs)


def test_joint_ready_cannot_omit_the_other_profile_freezes():
    qualification, sender, kwargs = receipts()
    kwargs["joint_ready"]["sender_freeze_sha256_by_profile"] = {PROFILE: "3" * 64}
    kwargs["joint_ready"]["receiver_freeze_sha256_by_profile"] = {PROFILE: "4" * 64}
    with pytest.raises(ValueError, match="both_profiles"):
        verify_bindings(qualification, sender, **kwargs)


@pytest.mark.parametrize("role", ["qualification", "sender", "receiver", "joint"])
def test_every_execution_binding_rejects_a_stale_effective_registration(role):
    qualification, sender, kwargs = receipts()
    receipt = {
        "qualification": qualification,
        "sender": sender,
        "receiver": kwargs["receiver_freeze"],
        "joint": kwargs["joint_ready"],
    }[role]
    receipt["effective_registration"]["check_revision_root_commit"] = "0" * 40
    with pytest.raises(ValueError, match="effective_registration"):
        verify_bindings(qualification, sender, **kwargs)


def test_stale_data_manifest_is_rejected_before_input_hash_or_decode(tmp_path, monkeypatch):
    qualification, sender, _kwargs = receipts()
    q_path = tmp_path / "metadata/Q.json"
    sender["qualification_sha256"] = write_metadata(q_path, qualification)
    s_path = tmp_path / "metadata/sender/S_FREEZE.json"
    write_metadata(s_path, sender)
    input_path = tmp_path / "markers/DO_NOT_OPEN.txt"
    write_metadata(input_path.parent / "DATA_MANIFEST.json", {"split": "development", "sha256": "a" * 64})
    monkeypatch.setattr(study, "_common", lambda value: (None, None))
    args = SimpleNamespace(
        stage="development",
        profile=PROFILE,
        qualification=q_path,
        sender_selection=s_path.parent,
        receiver_freeze=None,
        joint_ready=None,
        inputs=input_path,
        public_sources=tmp_path / "DO_NOT_OPEN_SOURCES.txt",
        output=tmp_path / "output",
        original=None,
        development_report=None,
    )
    with pytest.raises(ValueError, match="effective_registration"):
        study.execute(args)
    assert not args.output.exists()


def test_registration_identity_matches_the_actual_common_C4_contract():
    assert study.registration_identity() == REGISTRATION_IDENTITY


def test_effective_registration_cannot_accept_replaced_revision_bytes(monkeypatch):
    original_digest = study._digest
    monkeypatch.setattr(
        study, "_digest", lambda path: "0" * 64 if path.name == "CHECK_REVISION_R2.json" else original_digest(path)
    )
    with pytest.raises(ValueError, match="revision_bytes"):
        study.registration_identity()


@pytest.mark.parametrize("dispatch", ["case.run(unittest.TestResult())", "case.runTest()"])
def test_programmatic_unittest_runner_is_blocked_without_pytest_markers(dispatch):
    code = """
import json, unittest
from scripts.phase4.rr_receiver_study import ensure_scientific_check_allowed
class GuardCase(unittest.TestCase):
    def runTest(self):
        try:
            ensure_scientific_check_allowed()
            self.blocked = False
        except ValueError as error:
            self.blocked = 'unit_context' in str(error)
case = GuardCase()
DISPATCH
print(json.dumps({'blocked':case.blocked}))
""".replace("DISPATCH", dispatch)
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=study.ROOT, env=environment, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"blocked": True}


@pytest.mark.parametrize("dispatch", ["worker_thread", "after_case_returned"])
def test_unit_process_cannot_lose_its_context_in_workers_or_after_a_test(dispatch):
    code = """
import json, threading, unittest
from scripts.phase4.rr_receiver_study import ensure_scientific_check_allowed
result = {}
def attempt():
    try:
        ensure_scientific_check_allowed()
        result['blocked'] = False
    except ValueError as error:
        result['blocked'] = 'unit_context' in str(error)
class GuardCase(unittest.TestCase):
    def runTest(self):
        if DISPATCH == 'worker_thread':
            worker = threading.Thread(target=attempt)
            worker.start()
            worker.join()
case = GuardCase()
case.run(unittest.TestResult())
if DISPATCH == 'after_case_returned':
    attempt()
print(json.dumps(result))
""".replace("DISPATCH", repr(dispatch))
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=study.ROOT, env=environment, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"blocked": True}


def test_clean_child_process_can_probe_the_guard_without_executing_science():
    code = (
        "from scripts.phase4.rr_receiver_study import ensure_scientific_check_allowed; "
        "ensure_scientific_check_allowed(); print('guard_probe_only')"
    )
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=study.ROOT, env=environment, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "guard_probe_only"


def test_failed_A_quality_does_not_remove_the_eligible_frozen_S():
    qualification, sender, kwargs = receipts()
    sender["A_gate"] = {"status": "FAIL"}
    assert verify_bindings(qualification, sender, **kwargs)["status"] == "READY"


def test_literal_orchestration_keeps_two_freezes_and_reexecutes_fresh_replay(tmp_path, monkeypatch):
    """Inert markers + count stubs exercise control flow, never an episode executor."""
    from tests.phase4.test_rr_receiver_metrics import check_groups, edit_cell, groups

    qualification, sender, _kwargs = receipts()
    q_path = tmp_path / "METADATA_ONLY_QUALIFICATION.json"
    q_hash = write_metadata(q_path, qualification)
    inputs = {}
    sources = {}
    for split in ("development", "selection", "check"):
        directory = tmp_path / split / "markers"
        directory.mkdir(parents=True)
        inputs[split] = directory / "NOT_EPISODES.txt"
        inputs[split].write_text("inert unit-test marker; no episode data", encoding="utf-8")
        write_metadata(
            directory / "DATA_MANIFEST.json",
            {
                "split": split,
                "sha256": study._digest(inputs[split]),
                "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
            },
        )
        sources[split] = directory / "NOT_SOURCE_RECEIPTS.txt"
        sources[split].write_text("inert unit-test marker; no bank source", encoding="utf-8")
    sender.update(qualification_sha256=q_hash, data_sha256=study._digest(inputs["selection"]))
    s_path = tmp_path / "sender/S_FREEZE.json"
    s_hash = write_metadata(s_path, sender)

    class CountStub:
        def __init__(self):
            self.runs = []
            self.cache_reads = []

        def run_split(
            self,
            input_path,
            output_path,
            *,
            arms,
            stresses,
            public_source_path,
            producer_anchor,
            action_profile,
            **unused,
        ):
            self.runs.append(copy.deepcopy(arms))
            split = study._json(input_path.parent / "DATA_MANIFEST.json")["split"]
            result_groups = {}
            for arm, pair in arms.items():
                rows = (
                    check_groups(improved_seeds=0 if arm == "sender" else 12)
                    if split == "check"
                    else groups(split=split)
                )
                if split != "check":
                    if arm == "sender_receiver" and pair == (3, None):
                        edit_cell(
                            rows["clean"],
                            "app_repeat_mature",
                            settled_count=60,
                            settled_amount_minor=6000,
                            unauthorized_settled_count=60,
                            unauthorized_settled_amount_minor=6000,
                        )
                    if arm == "sender_receiver_incident" and pair == (0, 6):
                        edit_cell(
                            rows["clean"],
                            "app_repeat_mature",
                            settled_count=0,
                            settled_amount_minor=0,
                            unauthorized_settled_count=0,
                            unauthorized_settled_amount_minor=0,
                        )
                result_groups.update({arm + "/" + stress: rows[stress] for stress in stresses})
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                json.dumps({"literal_stub": True, "arms": arms, "split": split}, sort_keys=True), encoding="utf-8"
            )
            return {
                "groups": result_groups,
                "raw_sha256": study._digest(output_path),
                "input_sha256": study._digest(input_path),
                "public_sources_sha256": study._digest(public_source_path),
                "producer_anchor": producer_anchor,
                "execution_spec": {
                    "arms": {arm: list(pair) for arm, pair in arms.items()},
                    "stresses": list(stresses),
                    "action_profile": action_profile,
                },
            }

        def verify_saved_run(
            self, summary, input_path, raw, source_path, *, producer_anchor, arms, stresses, action_profile
        ):
            self.cache_reads.append(raw)
            assert summary["producer_anchor"] == producer_anchor
            assert summary["raw_sha256"] == study._digest(raw)
            assert summary["input_sha256"] == study._digest(input_path)
            assert summary["public_sources_sha256"] == study._digest(source_path)
            assert summary["execution_spec"] == {
                "arms": {arm: list(pair) for arm, pair in arms.items()},
                "stresses": list(stresses),
                "action_profile": action_profile,
            }

    class WorkflowStub:
        def verify_qualified(self, value):
            assert value == qualification  # Metadata/control-flow test only.

    runner = CountStub()
    monkeypatch.setattr(study, "_common", lambda value: (runner, WorkflowStub()))
    checked_dispatches = []
    monkeypatch.setattr(
        study, "ensure_scientific_check_allowed", lambda: checked_dispatches.append("literal_dispatch_sentinel")
    )
    monkeypatch.setattr(study, "_process_identity", lambda: {"pid": 101, "created_at_unix": 1.0})
    args = SimpleNamespace(
        stage="development",
        profile=PROFILE,
        qualification=q_path,
        sender_selection=s_path.parent,
        receiver_freeze=None,
        joint_ready=None,
        inputs=inputs["development"],
        public_sources=sources["development"],
        output=tmp_path / "B-development",
        original=None,
        development_report=None,
    )
    development = study.execute(args)
    assert development["status"] == "DEVELOPMENT_EXECUTION_COMPLETE_NOT_FROZEN"
    dev_path = args.output / "B_DEVELOPMENT.json"
    anchor = {"source_hashes": qualification["source_hashes"], "qualification_sha256": q_hash}
    baseline = runner.run_split(
        inputs["selection"],
        s_path.parent / "candidate-0.raw.jsonl",
        arms={"sender": (0, None)},
        stresses=study.STRESSES,
        public_source_path=sources["selection"],
        producer_anchor=anchor,
        action_profile=PROFILE,
    )
    write_metadata(s_path.parent / "candidate-0.json", baseline)
    runner.runs.clear()
    args = SimpleNamespace(
        **(
            vars(args)
            | {
                "stage": "selection",
                "inputs": inputs["selection"],
                "public_sources": sources["selection"],
                "output": tmp_path / "B-selection",
                "development_report": dev_path,
            }
        )
    )
    frozen = study.execute(args)
    assert frozen["views"]["sender_receiver"]["selected_thresholds"] == [3, None]
    assert frozen["views"]["sender_receiver_incident"]["selected_thresholds"] == [0, 6]
    assert len(runner.runs) == 9
    assert [list(row["sender_receiver"]) for row in runner.runs] == [
        [0, None],
        [1, None],
        [2, None],
        [3, None],
        [1, 5],
        [2, 5],
        [0, 6],
        [1, 6],
        [2, 6],
    ]
    assert all(set(row) == {"sender_receiver", "sender_receiver_incident"} for row in runner.runs)
    b_path = args.output / "B_FREEZE.json"
    joint_path = tmp_path / "METADATA_ONLY_JOINT.json"
    write_metadata(
        joint_path,
        {
            "status": "JOINT_READY_CHECK_AUTHORIZED",
            "qualification_sha256": q_hash,
            "effective_registration": copy.deepcopy(REGISTRATION_IDENTITY),
            "sender_freeze_sha256_by_profile": {PROFILE: s_hash, "diagnostic_permanent_decline": "d" * 64},
            "receiver_freeze_sha256_by_profile": {
                PROFILE: study._digest(b_path),
                "diagnostic_permanent_decline": "e" * 64,
            },
        },
    )
    args = SimpleNamespace(
        **(
            vars(args)
            | {
                "stage": "check",
                "inputs": inputs["check"],
                "public_sources": sources["check"],
                "receiver_freeze": b_path,
                "joint_ready": joint_path,
                "output": tmp_path / "B-check",
            }
        )
    )
    result = study.execute(args)
    assert result["receiver_at_incident_point"]["thresholds"] == [0, 6]
    assert result["primary_status"] == "PASS"  # Literal counters, not policy effectiveness.
    runner.runs.clear()
    runner.cache_reads.clear()
    monkeypatch.setattr(study, "_process_identity", lambda: {"pid": 102, "created_at_unix": 2.0})
    args = SimpleNamespace(
        **(vars(args) | {"stage": "reproduce", "original": args.output, "output": tmp_path / "B-fresh"})
    )
    replay = study.execute(args)
    assert replay["fresh_process_exact_semantic_parity"] is True
    assert len(runner.runs) == 4
    assert not runner.cache_reads
    assert checked_dispatches == ["literal_dispatch_sentinel", "literal_dispatch_sentinel"]
