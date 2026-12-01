"""Sender-flow admission and orchestration use tiny literals and dummy learners."""

import hashlib
import io
import json
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts.phase4 import aml_sender_flow_experiment as runner
from scripts.phase4.aml_prefix import feature_names
from scripts.phase4.aml_sender_flow import flow_feature_names
from scripts.phase4.aml_sender_flow_experiment import (
    load_verified,
    validate_baseline_origin,
    validate_projection_parity,
)


def projection_packet():
    rows = []
    for amount, currency in [(1.0, "USD"), (2.0, "EUR"), (3.0, "USD")]:
        row = {name: 0.0 for name in feature_names("bank_local")}
        row.update(amount_paid_log1p=amount, payment_currency=currency, payment_format="ACH")
        rows.append(row)
    cached = pd.DataFrame(rows, columns=feature_names("bank_local"))
    cached.insert(0, "row_index", [2, 7, 9])
    cached.attrs["view"] = "bank_local"
    projected = cached.loc[:, ["row_index", *feature_names("sender")]].copy()
    for name in flow_feature_names("temporal"):
        if name not in projected:
            projected[name] = 0.0
    mapping = {
        "row_indices": np.array([2, 7, 9]),
        "labels": np.array([0, 1, 0]),
        "days": np.array([1, 6, 8]),
        "formats": np.array(["ACH", "ACH", "ACH"]),
    }
    return projected, cached, mapping


def test_changed_sender_base_cell_closes_admission():
    projected, cached, mapping = projection_packet()
    projected.loc[1, "amount_paid_log1p"] = 99.0
    with pytest.raises(ValueError, match="sender16"):
        validate_projection_parity(projected, cached, mapping)


def test_changed_serialized_bytes_do_not_reach_loader(tmp_path):
    source = tmp_path / "literal.bin"
    source.write_bytes(b"changed bytes")
    calls = []
    with pytest.raises(ValueError, match="buffer"):
        load_verified(source, {"bytes": 8, "sha256": hashlib.sha256(b"accepted").hexdigest()}, calls.append)
    assert calls == []


def test_consistent_but_unpublished_baseline_packet_is_rejected():
    inputs = {"original_result": {"sha256": "0" * 64}, "original_registration": {"sha256": "1" * 64}}
    pins = {"docs/phase4/AML_RECEIVER_PREFIX_RESULT.json": "0" * 64}
    with pytest.raises(ValueError, match="published"):
        validate_baseline_origin(inputs, pins)


class DummyPreprocessor:
    def fit_transform(self, frame):
        return self.transform(frame)

    def transform(self, frame):
        return frame.drop(columns=["payment_currency", "payment_format"]).to_numpy(dtype=float)


class DummyHGB:
    events = []
    freeze_path = None
    fail_fit = 0
    fit_attempts = 0
    classes_ = np.array([0, 1])

    def __init__(self, **kwargs):
        pass

    def fit(self, frame, labels):
        type(self).fit_attempts += 1
        self.events.append("fit")
        if self.fit_attempts == self.fail_fit:
            raise RuntimeError("literal fit failure")
        return self

    def predict_proba(self, frame):
        if len(frame) == 6:
            assert self.freeze_path.is_file()
            freeze = json.loads(self.freeze_path.read_text())
            assert set(freeze["candidates"]) == {"hgb-sender-flow-amount", "hgb-sender-flow-temporal"}
            assert all(c["status"] == "VALIDATION_COMPLETE" for c in freeze["candidates"].values())
            self.events.append("test_predict")
        else:
            self.events.append("validation_predict")
        scores = np.asarray(frame[:, 0], dtype=float)
        return np.column_stack([1 - scores, scores])


def literal_run(monkeypatch, tmp_path, fail_fit=0):
    out = tmp_path / "out"
    DummyHGB.events = []
    DummyHGB.fit_attempts = 0
    DummyHGB.fail_fit = fail_fit
    DummyHGB.freeze_path = out / "VALIDATION_FREEZE.json"
    rows = []
    days = np.repeat([1, 2, 5, 6, 7, 8, 9, 10], 2)
    labels = np.tile([0, 1], 8)
    for label in labels:
        row = {name: 0.0 for name in flow_feature_names("temporal")}
        row.update(amount_paid_log1p=0.9 if label else 0.1, payment_currency="USD", payment_format="ACH")
        rows.append(row)
    projected = pd.DataFrame(rows, columns=flow_feature_names("temporal"))
    projected.insert(0, "row_index", np.arange(16))
    projected.attrs.update(schema="safeflow.aml-sender-flow-projection.v1", view="temporal")
    mapping = {"row_indices": np.arange(16), "labels": labels, "days": days, "formats": np.array(["ACH"] * 16)}
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-test": days >= 8}
    selectors = {
        "fpr_001": {"fpr_max": 0.001, "precision_min": 0.0},
        "strict": {"fpr_max": 0.005, "precision_min": 0.5},
    }
    registration = {"producer_commit": "a" * 40, "recipe": {}, "selectors": selectors, "baseline": {}}
    baseline = {
        part: {
            "operating_points": {
                "fpr_001": runner.hi.evaluate_operating_point(labels[mask], np.full(mask.sum(), 0.1), days[mask], None)
            }
        }
        for part, mask in masks.items()
        if part != "train"
    }
    monkeypatch.setattr(runner, "check_registration", lambda *args: registration)
    monkeypatch.setattr(runner, "materialize_dataset", lambda *args: (projected, mapping, masks, baseline))
    monkeypatch.setattr(runner.hi, "_preprocessor", lambda *args: (DummyPreprocessor(), []))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", DummyHGB, raising=False)

    def mocked_child(result, candidate, args, receipt, stdout, stderr, checkpoint):
        candidate["reload"] = {"status": "PASS"}
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runner.hi, "run_reload_process", mocked_child)
    return out


def test_both_candidates_are_frozen_before_any_new_test_prediction(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path)
    result = runner.run_registered("literal-reg", "literal-source", out, "literal-evidence", "b" * 64)
    assert result["fit_calls"] == result["fit_completed_calls"] == 2
    assert DummyHGB.events.count("test_predict") == 2
    assert DummyHGB.events.count("fit") == 2
    assert DummyHGB.events.index("test_predict") > max(i for i, value in enumerate(DummyHGB.events) if value == "fit")


def baseline_packet():
    original = {"producer_commit": "a" * 40}
    candidate = {
        "family": "hgb",
        "view": "sender",
        "features": list(feature_names("sender")),
        "model_sha256": "8" * 64,
        "selectors": {"fpr_001": None, "strict": None},
        "validation": {},
        "reload": {"status": "PASS", "model_sha256": "8" * 64},
    }
    freeze = {
        "status": "VALIDATION_FROZEN_BEFORE_TEST",
        "registration_sha256": runner.HI_REGISTRATION_SHA,
        "producer_commit": "a" * 40,
        "target": runner.TARGET,
        "call_accounting_complete": True,
        "candidates": {"hgb-sender": candidate},
    }
    result = deepcopy(freeze)
    result.update(status="MEASURED_DEVELOPMENT_RESULT", final_source_producer_runtime_registration_check="PASS")
    return original, result, freeze, {"baseline_model": {"sha256": "8" * 64}}


def test_baseline_model_descriptor_cannot_change_after_freeze():
    original, result, freeze, inputs = baseline_packet()
    result["candidates"]["hgb-sender"]["model_sha256"] = "9" * 64
    with pytest.raises(ValueError, match="freeze"):
        runner.validate_baseline_bundle(original, result, freeze, inputs)


@pytest.mark.parametrize("existing", ["registration", "evidence"])
def test_registration_rejects_prior_bytes_before_source_access(tmp_path, existing):
    registration, evidence = tmp_path / "registration.json", tmp_path / "evidence"
    marker = registration if existing == "registration" else evidence
    marker.write_bytes(b"preserve prior bytes")
    with pytest.raises(FileExistsError):
        runner.register(registration, evidence, "missing-source", "missing-inputs", "missing-registration", "a" * 40)
    assert marker.read_bytes() == b"preserve prior bytes"


def test_reload_wrong_model_buffer_retains_attempted_not_completed_load(tmp_path):
    source = tmp_path / "literal.bin"
    source.write_bytes(b"wrong buffer")
    pin = {"bytes": 8, "sha256": hashlib.sha256(b"accepted").hexdigest()}
    receipt = tmp_path / "receipt.json"
    with pytest.raises(ValueError, match="buffer"):
        runner.reload_check(
            source,
            "absent-sample",
            "absent-raw",
            receipt,
            "b" * 64,
            "amount",
            {"model": pin, "sample": pin, "raw_features": pin},
        )
    saved = json.loads(receipt.read_text())
    assert saved["status"] == "FAILED"
    assert saved["load_calls"] == 1 and saved["load_completed_calls"] == 0
    assert saved["fit_calls"] == saved["predict_calls"] == 0


def test_exact_projection_and_mapping_are_admitted():
    projected, cached, mapping = projection_packet()
    assert validate_projection_parity(projected, cached, mapping)["rows"] == 3


@pytest.mark.parametrize("violation", ["order", "labels_column", "format", "nan", "cache_view", "duplicate_id"])
def test_projection_admission_rejects_misalignment_and_truth(violation):
    projected, cached, mapping = projection_packet()
    if violation == "order":
        projected = projected.iloc[::-1]
    elif violation == "labels_column":
        projected["label"] = [0, 1, 0]
    elif violation == "format":
        mapping["formats"][0] = "Wire"
    elif violation == "nan":
        projected.loc[0, "sender_received_sum_1440_log1p"] = np.nan
    elif violation == "cache_view":
        cached.attrs["view"] = "global"
    else:
        mapping["row_indices"][1] = 2
    with pytest.raises(ValueError):
        validate_projection_parity(projected, cached, mapping)


def test_loader_decodes_verified_buffer_after_path_is_replaced(tmp_path):
    source = tmp_path / "literal.bin"
    source.write_bytes(b"accepted")
    pin = {"bytes": 8, "sha256": hashlib.sha256(b"accepted").hexdigest()}

    def loader(stream):
        assert isinstance(stream, io.BytesIO)
        source.write_bytes(b"changed afterward")
        return stream.read()

    assert load_verified(source, pin, loader) == b"accepted"


@pytest.mark.parametrize("field", ["features", "selectors", "reload", "model_pin"])
def test_baseline_descriptor_requires_exact_frozen_contract(field):
    original, result, freeze, inputs = baseline_packet()
    if field == "features":
        result["candidates"]["hgb-sender"][field].reverse()
    elif field == "selectors":
        result["candidates"]["hgb-sender"][field]["strict"] = {"threshold": 0.7}
    elif field == "reload":
        result["candidates"]["hgb-sender"][field]["status"] = "FAILED"
    else:
        inputs["baseline_model"]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        runner.validate_baseline_bundle(original, result, freeze, inputs)


def test_second_fit_failure_cannot_leave_a_validation_freeze(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path, fail_fit=2)
    with pytest.raises(RuntimeError, match="literal fit failure"):
        runner.run_registered("literal-reg", "literal-source", out, "literal-evidence", "b" * 64)
    failure = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert failure["fit_calls"] == 2 and failure["fit_completed_calls"] == 1
    assert failure["status"] == "FAILED_RETAINED_EVIDENCE"
    assert "test_predict" not in DummyHGB.events
    assert not (out / "VALIDATION_FREEZE.json").exists()


def test_existing_run_path_is_preserved_before_input_access(tmp_path):
    out = tmp_path / "existing"
    out.mkdir()
    marker = out / "unknown.txt"
    marker.write_text("prior bytes")
    with pytest.raises(FileExistsError):
        runner.run_registered("missing-reg", "missing-source", out, "missing-evidence", "b" * 64)
    assert marker.read_text() == "prior bytes"


def test_external_registration_sha_is_checked_before_any_input_access(tmp_path):
    path = tmp_path / "registration.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="supplied SHA256"):
        runner.check_registration(path, "missing-source", "missing-evidence", "0" * 64)


def test_git_byte_reconstruction_is_explicit_and_bounded():
    blob = b"first\nsecond\n"
    assert runner.git_byte_transform(blob, hashlib.sha256(blob).hexdigest()) == "identity"
    assert runner.git_byte_transform(blob, hashlib.sha256(b"first\r\nsecond\r\n").hexdigest()) == "LF_TO_CRLF"
    with pytest.raises(ValueError, match="reconstruct"):
        runner.git_byte_transform(blob, hashlib.sha256(b"first second").hexdigest())


@pytest.mark.parametrize(
    "high_fp,low_fp,daily_negative,expected",
    [(0, 0, False, True), (3, 0, False, False), (0, 3, False, False), (0, 0, True, False)],
)
def test_temporal_utility_requires_both_daily_budgets_and_nonnegative_delta(high_fp, low_fp, daily_negative, expected):
    def point(tps, fp):
        return {
            "pooled": {"tp": sum(tps), "positive": 300, "negative": 6000, "fp": fp * 3},
            "daily": {
                str(day): {"tp": tp, "positive": 100, "negative": 2000, "fp": fp} for day, tp in enumerate(tps, 8)
            },
        }

    high = point([50, 50, 50] if not daily_negative else [80, 50, 30], high_fp)
    low = point([45, 45, 45], low_fp)
    assert runner.frozen_contrast(high, low)["utility_signal"] is expected


def test_no_positive_format_support_is_not_success_or_zero_recall():
    report = runner.score_report([0, 0], [0.1, 0.8], [8, 8], {"strict": {"threshold": 0.7}})
    assert report["status"] == "UNSUPPORTED_NO_POSITIVES" and report["ap"] is None
    point = report["operating_points"]["strict"]
    assert point["pooled"]["recall"] is None and point["pooled"]["fp"] == 1
    assert point["strict_gate"] is False


def reload_packet(tmp_path):
    names = list(flow_feature_names("amount"))
    rows = []
    for score in [0.1, 0.9, 0.1]:
        row = {name: 0.0 for name in names}
        row.update(amount_paid_log1p=score, payment_currency="USD", payment_format="ACH")
        rows.append(row)
    frame = pd.DataFrame(rows, columns=names)
    artifact = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": "hgb",
        "view": "amount",
        "target": runner.TARGET,
        "feature_names": names,
        "registration_sha256": "b" * 64,
        "source_sha256": runner.hi.SOURCE_SHA,
        "native_payment_compatible": False,
        "model": DummyHGB(),
        "preprocessor": DummyPreprocessor(),
    }
    paths = {
        "model": tmp_path / "model.joblib",
        "sample": tmp_path / "sample.npz",
        "raw_features": tmp_path / "raw.json",
    }
    runner.joblib.dump(artifact, paths["model"])
    np.savez_compressed(
        paths["sample"], encoded=DummyPreprocessor().transform(frame), expected=np.array([0.1, 0.9, 0.1])
    )
    paths["raw_features"].write_text(json.dumps({"columns": names, "data": frame.to_numpy().tolist()}))
    pins = {
        key: {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for key, path in paths.items()
    }
    return paths, pins


def test_reload_reconstructs_raw_preprocessor_and_estimator_with_dummy_models(tmp_path):
    paths, pins = reload_packet(tmp_path)
    receipt = runner.reload_check(
        **paths, pins=pins, receipt=tmp_path / "receipt.json", registration_sha256="b" * 64, view="amount"
    )
    assert receipt["status"] == "PASS"
    assert receipt["load_calls"] == receipt["load_completed_calls"] == 2
    assert receipt["raw_read_calls"] == receipt["raw_read_completed_calls"] == 1
    assert receipt["transform_calls"] == receipt["predict_calls"] == 1
    assert receipt["fit_calls"] == receipt["preprocess_fit_calls"] == 0


def test_reload_raw_schema_mismatch_stops_before_transform(tmp_path):
    paths, pins = reload_packet(tmp_path)
    raw = json.loads(paths["raw_features"].read_text())
    raw["columns"][0] = "label"
    paths["raw_features"].write_text(json.dumps(raw))
    pins["raw_features"] = {
        "bytes": paths["raw_features"].stat().st_size,
        "sha256": hashlib.sha256(paths["raw_features"].read_bytes()).hexdigest(),
    }
    receipt = tmp_path / "receipt.json"
    with pytest.raises(ValueError, match="raw feature schema"):
        runner.reload_check(**paths, pins=pins, receipt=receipt, registration_sha256="b" * 64, view="amount")
    saved = json.loads(receipt.read_text())
    assert saved["status"] == "FAILED" and saved["load_calls"] == 2
    assert saved["transform_calls"] == saved["predict_calls"] == 0


def test_mutable_local_score_pin_cannot_be_registered_as_original():
    accepted = {role: {"file": name, "bytes": 8, "sha256": "8" * 64} for role, name in runner.INPUT_FILES.items()}
    local = deepcopy(accepted)
    local["baseline_test_scores"]["sha256"] = "9" * 64
    with pytest.raises(ValueError, match="published"):
        runner.validate_baseline_input_origin(local, accepted)


@pytest.mark.parametrize("label_mismatch", [False, True])
def test_materialization_preserves_public_history_and_never_projects_truth(monkeypatch, tmp_path, label_mismatch):
    projected, cached, mapping = projection_packet()
    masks = {
        "train": mapping["days"] <= 5,
        "validation": mapping["days"] == 6,
        "development-test": mapping["days"] == 8,
    }
    frame = pd.DataFrame(
        {
            "row_index": [2, 7, 9, 3],
            "label": [0, 1, 0, 1],
            "timestamp": pd.to_datetime(["2022-09-01", "2022-09-06", "2022-09-08", "2022-09-02"]),
            "payment_format": ["ACH", "ACH", "ACH", "Credit Card"],
        }
    )
    if label_mismatch:
        frame.loc[1, "label"] = 0
    monkeypatch.setattr(runner, "_cached_inputs", lambda *args: (cached, mapping, masks, {}))
    monkeypatch.setattr(runner, "load_flow_transactions", lambda *args, **kwargs: frame)
    observed = []

    def project(public):
        assert "label" not in public.columns
        assert public["row_index"].tolist() == [2, 7, 9, 3]
        observed.append(True)
        return projected

    monkeypatch.setattr(runner, "project_sender_flow", project)
    if label_mismatch:
        with pytest.raises(ValueError, match="exact raw source"):
            runner.materialize_dataset("literal", "literal", {"inputs": {}}, {}, tmp_path / "CHECKPOINT.json")
        assert observed == []
    else:
        result = {}
        actual, _, _, _ = runner.materialize_dataset(
            "literal", "literal", {"inputs": {}}, result, tmp_path / "CHECKPOINT.json"
        )
        assert actual is projected and observed == [True]
        assert result["source_qualification"]["actual_source_mapping"] == "EXACT_ALL_ROWS"


def test_cli_requires_externally_supplied_registration_sha(capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(
            ["run", "--registration", "reg", "--source", "csv", "--output", "out", "--evidence-root", "snapshot"]
        )
    assert exc.value.code == 2
    assert "--registration-sha256" in capsys.readouterr().err
