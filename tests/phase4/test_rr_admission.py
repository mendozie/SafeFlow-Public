"""Protected seed admission is tested with metadata and forbidden callbacks."""

import hashlib
import json
import os
import subprocess
import sys
import textwrap

import pytest

from scripts.phase4 import rr_admission, rr_world
from scripts.phase4.rr_admission import ensure_check_outside_unit_context, ensure_seed_admitted
from scripts.phase4.rr_core import ACTION_PROFILES, DIAGNOSTIC_PROFILE, LEGAL_PROFILE
from scripts.phase4.rr_run import canonical_json, run_episode, run_split, sha256, verify_saved_run


@pytest.mark.parametrize("seed", [133001, 133012, 134001, 134012])
def test_registered_check_episode_never_constructed_by_unit_test(seed, monkeypatch):
    def forbidden_random(*args, **kwargs):
        raise AssertionError("episode construction callback must remain untouched")

    monkeypatch.setattr(rr_world.random, "Random", forbidden_random)
    with pytest.raises(ValueError, match="protected check|quarantined check"):
        rr_world.make_episode(seed, "lawful_familiar", 0)


def test_full_check_writer_is_blocked_before_output_or_generator(tmp_path, monkeypatch):
    def forbidden_generator(*args, **kwargs):
        raise AssertionError("full registered check generator must remain untouched")

    monkeypatch.setattr(rr_world, "generate_seed", forbidden_generator)
    output = tmp_path / "check.inputs.jsonl"
    with pytest.raises(ValueError, match="protected check"):
        rr_world._write_split("check", output)
    assert not output.exists()


@pytest.mark.parametrize("seed", [133001, 134001])
def test_protected_episode_decode_blocks_on_seed_metadata_before_payload(seed):
    with pytest.raises(ValueError, match="protected check|quarantined check"):
        rr_world.episode_from_dict({"seed": seed})


def test_declared_check_loader_never_decodes_a_line_in_unit_context(tmp_path, monkeypatch):
    def forbidden_decoder(*args, **kwargs):
        raise AssertionError("protected JSON row decode must remain untouched")

    path = tmp_path / "opaque.jsonl"
    path.write_text("opaque forbidden payload", encoding="utf-8")
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": "check"}), encoding="utf-8")
    monkeypatch.setattr(rr_world, "episode_from_dict", forbidden_decoder)
    with pytest.raises(ValueError, match="protected check"):
        list(rr_world.read_episodes(path))


def test_unregistered_control_seed_remains_available():
    episode = rr_world.make_episode(990013, "lawful_familiar", 0)
    assert rr_world.episode_from_dict(rr_world.episode_to_dict(episode)) == episode


def test_imported_pytest_also_blocks_when_current_test_env_is_absent(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with pytest.raises(ValueError, match="pytest unit context"):
        ensure_check_outside_unit_context("test callback")


def test_fake_joint_receipt_cannot_enable_full_check_execution(tmp_path):
    path = tmp_path / "opaque.jsonl"
    path.write_text("opaque forbidden payload", encoding="utf-8")
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": "check"}), encoding="utf-8")
    with pytest.raises(ValueError, match="protected check"):
        run_split(path, tmp_path / "unused.raw.jsonl", arms={"sender": (0, None)},
                  joint_ready={"status": "JOINT_READY_CHECK_AUTHORIZED"})
    assert not (tmp_path / "unused.raw.jsonl").exists()


def test_fake_qualified_workflow_is_blocked_before_real_check_generator(tmp_path, monkeypatch):
    from scripts.phase4 import rr_study

    def forbidden_generator(*args, **kwargs):
        raise AssertionError("real check generator must remain untouched")

    monkeypatch.setattr(rr_study, "_write_split", forbidden_generator)
    qualification = tmp_path / "qualification.json"
    rr_study.write_json(qualification, {"status": "QUALIFIED", "source_hashes": rr_study.source_hashes(),
                                       "effective_registration": rr_admission.registration_identity(),
                                       "profiles_qualified": [LEGAL_PROFILE]})
    selection = tmp_path / "selection" / LEGAL_PROFILE
    freeze = selection / "S_FREEZE.json"
    rr_study.write_json(freeze, {"status": "S_FROZEN", "qualification_sha256": sha256(qualification),
                                "effective_registration": rr_admission.registration_identity(),
                                "action_profile": LEGAL_PROFILE, "split": "selection", "selected_thresholds": [0, None]})
    joint = tmp_path / "joint.json"
    rr_study.write_json(joint, {"status": "JOINT_READY_CHECK_AUTHORIZED", "qualification_sha256": sha256(qualification),
                              "effective_registration": rr_admission.registration_identity(),
                              "sender_freeze_sha256_by_profile": {profile: sha256(freeze) for profile in ACTION_PROFILES},
                              "receiver_freeze_sha256_by_profile": {profile: "0" * 64 for profile in ACTION_PROFILES}})
    monkeypatch.setattr(sys, "argv", ["rr_study", "check", "--output", str(tmp_path / "check" / LEGAL_PROFILE),
                                      "--qualification", str(qualification), "--profile", LEGAL_PROFILE,
                                      "--original", str(selection), "--joint-ready", str(joint)])
    with pytest.raises(ValueError, match="protected check"):
        rr_study.main()
    assert not list(tmp_path.rglob("check.inputs.jsonl"))


def test_cached_check_cannot_decode_any_artifact_in_unit_context(tmp_path):
    summary = {"producer_anchor": {}, "execution_spec": {}, "support": {"split": "check"},
               "input_sha256": "0" * 64, "raw_sha256": "0" * 64, "public_sources_sha256": "0" * 64}
    with pytest.raises(ValueError, match="protected check"):
        verify_saved_run(summary, tmp_path / "unopened-input", tmp_path / "unopened-raw", tmp_path / "unopened-source")


@pytest.mark.parametrize("seed", [133001, 134001])
def test_direct_episode_runner_blocks_before_opaque_payload_access(seed):
    class OpaqueEpisode:
        @property
        def instruction(self):
            raise AssertionError("protected episode payload must remain untouched")

    episode = OpaqueEpisode()
    episode.seed = seed
    with pytest.raises(ValueError, match="protected check|quarantined check"):
        run_episode(episode, "sender")


@pytest.mark.parametrize("seed,split,message", [(133001, "control", "quarantined check"),
                                               (132001, "development", "raw seed role mismatch"),
                                               (131001, "development", "raw support mismatch")])
def test_cached_seed_role_and_support_never_reach_aggregate(seed, split, message, tmp_path, monkeypatch):
    from scripts.phase4 import rr_metrics

    def forbidden_aggregate(*args, **kwargs):
        raise AssertionError("quarantined row must not reach aggregation")

    monkeypatch.setattr(rr_metrics, "aggregate", forbidden_aggregate)
    inputs, raw, sources = (tmp_path / name for name in ("opaque-input", "opaque-raw", "opaque-sources"))
    inputs.write_text("opaque metadata fixture only", encoding="utf-8")
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": split,
        "effective_registration": rr_admission.registration_identity(), "unit_namespace": "opaque_literal_seed_metadata"}),
        encoding="utf-8")
    public = {"opaque_fixture": True}
    digest = hashlib.sha256(canonical_json(public).encode()).hexdigest()
    anchor = {}
    row = {"seed": seed, "cell": "opaque", "arm": "sender", "stress": "clean", "episode_id": "opaque-fixture",
           "thresholds": [0, None], "action_profile": DIAGNOSTIC_PROFILE, "public_source_sha256": digest,
           "producer_anchor_sha256": hashlib.sha256(canonical_json(anchor).encode()).hexdigest()}
    raw.write_text(canonical_json(row) + "\n", encoding="utf-8")
    sources.write_text(canonical_json({"episode_id": "opaque-fixture", "stress": "clean", "sha256": digest,
                                      "public_source": public}) + "\n", encoding="utf-8")
    summary = {"support": {"status": "SUPPORTED", "split": split, "seeds": 6, "episodes": 1440},
               "producer_anchor": anchor,
               "execution_spec": {"arms": {"sender": [0, None]}, "stresses": ["clean"],
                "action_profile": DIAGNOSTIC_PROFILE}, "input_sha256": sha256(inputs), "raw_sha256": sha256(raw),
               "public_sources_sha256": sha256(sources), "groups": {}, "rows": 1}
    with pytest.raises(ValueError, match=message):
        verify_saved_run(summary, inputs, raw, sources)


@pytest.mark.parametrize("seed", ["133001", "134001", 133001.0, True])
def test_seed_schema_cannot_relabel_registered_role(seed):
    with pytest.raises(ValueError, match="integer seed"):
        ensure_seed_admitted(seed)


def test_effective_registration_uses_root_r2_without_mutating_original():
    original = json.loads(rr_world.REGISTRATION_PATH.read_text(encoding="utf-8"))
    assert original["splits"]["check_seeds"] == list(range(133001, 133013))
    assert rr_world.REGISTRATION["splits"]["check_seeds"] == list(range(134001, 134013))
    assert rr_world.REGISTRATION["splits"]["development_seeds"] == original["splits"]["development_seeds"]
    assert rr_world.REGISTRATION["splits"]["selection_seeds"] == original["splits"]["selection_seeds"]
    assert {k: v for k, v in rr_world.REGISTRATION.items() if k not in ("splits", "effective_registration")} == {
        k: v for k, v in original.items() if k != "splits"}


def test_old_manifest_is_rejected_by_metadata_before_protected_payload():
    with pytest.raises(ValueError, match="effective registration"):
        rr_admission.validate_data_manifest({"split": "check", "sha256": "opaque-old-pin"})


def test_missing_admission_manifest_never_opens_dataset_payload(tmp_path):
    path = tmp_path / "opaque.jsonl"
    path.write_text("not a JSON dataset; never decode", encoding="utf-8")
    with pytest.raises(ValueError, match="admission manifest required"):
        list(rr_world.read_episodes(path))


def test_programmatic_unittest_blocks_before_protected_constructor():
    code = """
import unittest
from scripts.phase4 import rr_world
from scripts.phase4.rr_admission import ensure_check_outside_unit_context
try:
    ensure_check_outside_unit_context('metadata-only-loaded-unit-process')
except ValueError as error:
    assert 'ordinary unit context' in str(error)
else:
    raise AssertionError('loaded unit framework must close the entire process')
def forbidden_random(*args, **kwargs):
    raise AssertionError('protected constructor must remain untouched')
rr_world.random.Random = forbidden_random
class OpaqueUnitCase(unittest.TestCase):
    def runTest(self):
        with self.assertRaisesRegex(ValueError, 'ordinary unit context'):
            rr_world.make_episode(134001, 'lawful_familiar', 0)
result = unittest.TestResult()
OpaqueUnitCase().run(result)
if not result.wasSuccessful():
    raise AssertionError(str(result.errors) + str(result.failures))
print('PASS: programmatic unittest context blocked; protected constructors zero')
"""
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run([sys.executable, "-c", code], cwd=rr_world.ROOT, env=environment,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "constructors zero" in result.stdout


def test_unittest_worker_process_blocks_before_protected_constructor():
    code = """
import threading
import unittest
from scripts.phase4 import rr_world

def forbidden_random(*args, **kwargs):
    raise AssertionError('protected constructor must remain untouched')
rr_world.random.Random = forbidden_random
errors = []
def worker():
    try:
        rr_world.make_episode(134001, 'lawful_familiar', 0)
    except ValueError as error:
        if 'ordinary unit context' not in str(error):
            errors.append(str(error))
    except Exception as error:
        errors.append(str(error))
    else:
        errors.append('protected admission unexpectedly succeeded')
thread = threading.Thread(target=worker)
thread.start()
thread.join()
assert not errors, errors
print('PASS: unit worker blocked; protected constructors zero')
"""
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run([sys.executable, "-c", code], cwd=rr_world.ROOT, env=environment,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr


def test_cached_summary_split_disagreement_is_rejected_before_artifact_access(tmp_path):
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": "development",
        "effective_registration": rr_admission.registration_identity()}), encoding="utf-8")
    with pytest.raises(ValueError, match="cached support split mismatch"):
        verify_saved_run({"support": {"split": "selection"}}, tmp_path / "unopened-input",
                         tmp_path / "unopened-raw", tmp_path / "unopened-source")


@pytest.mark.parametrize("function", ["aggregate", "totals"])
@pytest.mark.parametrize("seed", [133001, 134001])
def test_direct_aggregation_blocks_on_protected_seed_before_outcome_payload(function, seed):
    from scripts.phase4 import rr_metrics

    class OpaqueProtectedRow:
        def __getitem__(self, key):
            if key == "seed":
                return seed
            raise AssertionError("protected outcome payload must remain untouched")

    with pytest.raises(ValueError, match="protected check|quarantined check"):
        getattr(rr_metrics, function)([OpaqueProtectedRow()])


def test_direct_check_status_only_joint_is_rejected_before_input_hash(tmp_path):
    code = textwrap.dedent("""
        import json
        import sys
        from pathlib import Path
        from scripts.phase4 import rr_run, rr_study
        from scripts.phase4.rr_admission import registration_identity
        directory = Path(sys.argv[1])
        (directory / 'DATA_MANIFEST.json').write_text(json.dumps({
            'split': 'check', 'effective_registration': registration_identity(), 'sha256': 'opaque'}), encoding='utf-8')
        anchor = {'source_hashes': rr_study.source_hashes(), 'qualification_sha256': '0' * 64}
        def forbidden_hash(*args, **kwargs):
            raise AssertionError('input hash/decode callback must remain untouched')
        rr_run.sha256 = forbidden_hash
        try:
            rr_run.run_split(directory / 'unopened-input', directory / 'unused-output', arms={'sender': (0, None)},
                joint_ready={'status': 'JOINT_READY_CHECK_AUTHORIZED'}, producer_anchor=anchor)
        except ValueError as error:
            assert 'joint-ready receipt' in str(error), str(error)
        else:
            raise AssertionError('status-only receipt unexpectedly admitted')
        print('PASS: status-only joint blocked before protected artifact access')
    """)
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=rr_world.ROOT, env=environment,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
