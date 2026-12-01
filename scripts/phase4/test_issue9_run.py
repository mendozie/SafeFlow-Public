"""The #9 runner must consume only the frozen development split and new worlds."""

import copy
import hashlib
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import psutil
import pytest

from scripts.phase4.issue9_run import (
    _paired_bundle,
    final_holdout,
    frozen_development_records,
    no_continuous_ranking,
    require_pinned_file_hashes,
    run,
    run_worker,
    stage_label,
    validate_output_location,
)
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = json.loads((ROOT / "configs/phase4/issue9-model-comparison-v1.json").read_text(encoding="utf-8"))
H3_HOLDOUT = json.loads((ROOT / "configs/phase2/auth-holdout-v1.json").read_text(encoding="utf-8"))


def test_final_holdout_uses_only_the_ten_preregistered_new_groups():
    result = final_holdout(PROTOCOL, H3_HOLDOUT)
    assert [(world["name"], world["seed"]) for world in result["worlds"]] == [
        ("new_participants", 104001),
        ("short_sessions", 104002),
        ("stronger_attacker_long_sessions", 104003),
        ("lawful_recovery_and_concentration", 104004),
        ("narrow_recipient_infrastructure", 104005),
    ]
    assert result["prevalences"] == ["0.01", "0.05"]
    assert result["generator"]["n"] == 36100
    assert result["history_rows"] == 6000
    assert result["minimum_scored_rows_per_world_and_prevalence"] == 30000
    assert all(world["seed"] not in range(93001, 93006) for world in result["worlds"])


def test_development_records_reject_final_or_changed_groups_before_fit():
    records = [
        {
            "condition": condition,
            "prevalence": prevalence,
            "seed": seed,
            "path": f"datasets/dev-{condition}-p{prevalence}-seed{seed}",
            "file_hashes": {"matrix.npz": "known"},
        }
        for condition in ("capability", "access_overlap")
        for prevalence in ("0.01", "0.05")
        for seed in (83001, 83002, 83003)
    ]
    frozen = frozen_development_records(records, PROTOCOL)
    assert len(frozen) == 12
    assert frozen[0]["path"].startswith("h3/datasets/dev-")
    assert records[0]["path"].startswith("datasets/")
    changed = copy.deepcopy(records)
    changed[-1]["seed"] = 93001
    with pytest.raises(ValueError, match="twelve frozen development groups"):
        frozen_development_records(changed, PROTOCOL)
    changed = copy.deepcopy(records)
    changed[-1]["path"] = "../outside"
    with pytest.raises(ValueError, match="dataset path"):
        frozen_development_records(changed, PROTOCOL)


def test_frozen_final_dataset_id_has_safe_supervisor_stage_name():
    assert stage_label("final_score", dataset="final-capability-p0.01-seed104001") == (
        "final_score-final-capability-p0_01-seed104001"
    )


def test_direct_fit_worker_cannot_bypass_supervised_run(tmp_path):
    with pytest.raises(ValueError, match="supervised stage authorization"):
        run_worker(tmp_path, "fit", candidate_id="capability-fullauth-catboost")


def test_consumed_approval_rejects_another_run_before_creating_output(tmp_path):
    output = tmp_path / "another-run"
    with pytest.raises(ValueError, match="one complete run was not approved"):
        run(output, tmp_path)
    assert not output.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_supervised_stage_accepts_worker_below_windows_launcher(tmp_path, monkeypatch):
    token = "test-only-stage-token"
    marker = {
        "stage": "auth-probe",
        "parent_pid": os.getpid(),
        "parent_create_time": psutil.Process().create_time(),
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        "expired": False,
    }
    (tmp_path / "stage-authorization.json").write_text(json.dumps(marker), encoding="utf-8")
    monkeypatch.setenv("SAFEFLOW_ISSUE9_STAGE_TOKEN", token)
    worker = (
        "from pathlib import Path; "
        "from scripts.phase4.issue9_run import require_supervised_stage; "
        f"require_supervised_stage(Path({str(tmp_path)!r}), 'auth-probe'); "
        "print('authorized')"
    )
    limits = replace(
        ResourceLimits.from_protocol(PROTOCOL["resources"]),
        minimum_free_ram_before_start_bytes=0,
        minimum_free_disk_before_start_bytes=0,
    )
    result = supervise_stage(
        tmp_path,
        [sys.executable, "-c", worker],
        limits=limits,
        stage="auth-probe",
        total_started=time.monotonic(),
    )
    assert result["status"] == "succeeded"
    assert "authorized" in (tmp_path / "worker-auth-probe.log").read_text(encoding="utf-8")


def test_preregistration_rejects_changed_h3_generator_template(tmp_path):
    files = {
        "docs/phase2/auth-development-evidence.json": b"evidence",
        "configs/phase2/auth-development-v1.json": b"development",
        "configs/phase2/auth-holdout-v1.json": b"final-template",
        "requirements-phase0.lock": b"lock",
    }
    import hashlib

    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    protocol = {
        "source_h3": {
            "evidence_sha256": hashlib.sha256(files["docs/phase2/auth-development-evidence.json"]).hexdigest(),
            "development_config_sha256": hashlib.sha256(files["configs/phase2/auth-development-v1.json"]).hexdigest(),
            "final_template_sha256": hashlib.sha256(files["configs/phase2/auth-holdout-v1.json"]).hexdigest(),
        },
        "environment": {"base_lock_sha256": hashlib.sha256(files["requirements-phase0.lock"]).hexdigest()},
    }
    require_pinned_file_hashes(protocol, tmp_path)
    (tmp_path / "configs/phase2/auth-holdout-v1.json").write_bytes(b"changed-world")
    with pytest.raises(ValueError, match="auth-holdout-v1.json"):
        require_pinned_file_hashes(protocol, tmp_path)


def test_run_output_must_be_new_child_of_isolated_issue9_directory(tmp_path):
    allowed = tmp_path / ".local/phase4/issue9/run-1"
    validate_output_location(allowed, tmp_path)
    with pytest.raises(ValueError, match="isolated issue9 output"):
        validate_output_location(tmp_path / "elsewhere/run-1", tmp_path)
    allowed.parent.mkdir(parents=True)
    allowed.mkdir()
    with pytest.raises(ValueError, match="new run output"):
        validate_output_location(allowed, tmp_path)


def test_paired_case_interval_keeps_both_models_on_same_events():
    result = _paired_bundle(["a", "b", "c", "d"], [1, 1, 0, 0], [1, 0, 0, 1], [0, 1, 0, 0], "first", "second")
    assert result["recall"]["difference"] == 0.0
    assert result["false_positive_rate"]["difference"] == 0.5
    assert result["precision"]["difference"] == -0.5
    assert result["discordance"]["first_only_error"] == 2
    assert result["discordance"]["second_only_error"] == 1
    assert result["repeats"] == 500


def test_hybrid_or_policy_does_not_claim_ml_score_ranking():
    source = {
        "metrics": {"recall": 0.5, "average_precision": 0.9, "roc_auc": 0.8},
        "acceptance": {"passed": False, "average_precision": 0.9, "roc_auc": 0.8},
    }
    hybrid = no_continuous_ranking(source)
    assert hybrid["metrics"]["recall"] == 0.5
    assert hybrid["metrics"]["average_precision"] is None
    assert hybrid["metrics"]["roc_auc"] is None
    assert hybrid["acceptance"]["average_precision"] is None
    assert hybrid["acceptance"]["roc_auc"] is None
    assert source["metrics"]["average_precision"] == 0.9
