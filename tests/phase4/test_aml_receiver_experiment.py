"""Literal operating-point contracts, without scientific training calls."""

import hashlib
import json

import pytest

from scripts.phase4.aml_prefix import feature_names
from scripts.phase4.aml_receiver_experiment import (
    RECIPES,
    SPLITS,
    VIEWS,
    check_registration,
    evaluate_operating_point,
    measured_call,
    register,
    reload_check,
    run_reload_process,
    select_operating_point,
    validate_source_bytes,
)


def test_common_threshold_respects_each_validation_day_and_keeps_ties_whole():
    result = select_operating_point(
        [1, 1, 0, 0, 1, 1, 0, 0],
        [0.95, 0.70, 0.80, 0.10, 0.96, 0.65, 0.60, 0.20],
        [1, 1, 1, 1, 2, 2, 2, 2],
        fpr_max=0.0,
        precision_min=0.5,
    )
    assert result is not None
    assert result["threshold"] == 0.95
    assert result["tp"] == 2
    assert result["fp"] == 0


def test_null_is_failure_when_a_positive_shares_score_with_an_unaffordable_negative():
    assert select_operating_point([1, 0], [0.9, 0.9], [1, 1], fpr_max=0.0) is None


def test_frozen_threshold_reports_counts_and_daily_gate_without_reselecting():
    report = evaluate_operating_point([1, 0, 1, 0], [0.8, 0.9, 0.7, 0.1], [1, 1, 2, 2], 0.75)
    assert report["pooled"]["tp"] == 1
    assert report["pooled"]["fp"] == 1
    assert report["pooled"]["recall"] == 0.5
    assert report["pooled"]["precision"] == 0.5
    assert report["daily"]["2"]["flags"] == 0
    assert report["strict_gate"] is False


def test_nonfinite_scores_and_unlabelled_rows_cannot_become_valid_predictions():
    with pytest.raises(ValueError):
        select_operating_point([1, 0], [float("nan"), 0.1], [1, 1], fpr_max=0.005)
    with pytest.raises(ValueError):
        select_operating_point([1, -1], [0.9, 0.1], [1, 1], fpr_max=0.005)


def test_partial_producer_pin_set_cannot_open_training_admission(tmp_path):
    registration = {
        "schema": "safeflow.aml-receiver-registration.v1",
        "recipes": RECIPES,
        "split_support": SPLITS,
        "thread_cap": 4,
        "feature_names": {view: list(feature_names(view)) for view in VIEWS},
        "selectors": {
            "fpr_001": {"fpr_max": 0.001, "precision_min": 0.0},
            "strict": {"fpr_max": 0.005, "precision_min": 0.5},
        },
        "source_pins": {},
    }
    with pytest.raises(ValueError, match="producer source mismatch"):
        check_registration(registration, tmp_path / "unused.csv")


def test_failed_owned_call_keeps_attempt_and_failure_evidence():
    evidence = {}

    def failed_call():
        raise ValueError("literal failure")

    with pytest.raises(ValueError, match="literal failure"):
        measured_call(evidence, "fit", failed_call)
    assert evidence["calls"]["fit"]["attempted"] == 1
    assert evidence["calls"]["fit"]["completed"] == 0
    assert evidence["calls"]["fit"]["last_error"] == "ValueError: literal failure"


def test_rejected_registration_preserves_existing_evidence_bytes(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    old = evidence / "RUNTIME_MANIFEST.json"
    old.write_bytes(b"previous immutable evidence")
    (evidence / "producer-snapshot").mkdir()
    with pytest.raises((ValueError, FileExistsError)):
        register(tmp_path / "new-registration.json", evidence)
    assert old.read_bytes() == b"previous immutable evidence"
    assert not (tmp_path / "new-registration.json").exists()


def test_source_mutation_after_admission_is_detected(tmp_path):
    source = tmp_path / "source.csv"
    raw = b"original source"
    source.write_bytes(raw)
    expected = hashlib.sha256(raw).hexdigest()
    validate_source_bytes(source, sha256=expected, size=len(raw))
    source.write_bytes(b"different bytes")
    with pytest.raises(ValueError, match="source mismatch"):
        validate_source_bytes(source, sha256=expected, size=len(raw))


def test_failed_reload_saves_actual_load_attempt_before_propagating_error(tmp_path):
    receipt = tmp_path / "reload-receipt.json"
    with pytest.raises(FileNotFoundError):
        reload_check(tmp_path / "absent.joblib", tmp_path / "sample.npz", tmp_path / "raw.json", receipt)
    result = json.loads(receipt.read_text(encoding="utf-8"))
    assert result["status"] == "FAILED"
    assert result["calls"]["load"]["attempted"] == 1
    assert result["calls"]["load"]["completed"] == 0
    assert "predict" not in result["calls"]


def test_subprocess_exception_reads_child_ledger_and_marks_corrupt_receipt_unknown(tmp_path, monkeypatch):
    def interrupted(*args, **kwargs):
        raise OSError("literal communication failure")

    monkeypatch.setattr("subprocess.run", interrupted)
    receipt = tmp_path / "child.json"
    receipt.write_text(
        json.dumps({"status": "FAILED", "calls": {"predict": {"attempted": 1, "completed": 0, "wall_s": 0.1}}}),
        encoding="utf-8",
    )
    result, candidate = {}, {}
    with pytest.raises(OSError, match="communication failure"):
        run_reload_process(
            result,
            candidate,
            ["unused"],
            receipt,
            tmp_path / "out.log",
            tmp_path / "err.log",
            tmp_path / "checkpoint.json",
        )
    assert result["predict_calls"] == 1
    receipt.write_text('{"partial":', encoding="utf-8")
    with pytest.raises(OSError, match="communication failure"):
        run_reload_process(
            result, {}, ["unused"], receipt, tmp_path / "out2.log", tmp_path / "err2.log", tmp_path / "checkpoint2.json"
        )
    assert result["call_accounting_complete"] is False
