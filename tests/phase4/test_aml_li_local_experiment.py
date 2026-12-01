"""LI-local contracts use tiny literals and dummy learners, never the full CSV."""

import argparse
import hashlib
import json
import subprocess
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts.phase4 import aml_li_local_experiment as runner
from scripts.phase4.aml_prefix import feature_names


def parity_packet():
    rows = []
    for amount, currency in [(1.0, "USD"), (2.0, "EUR"), (3.0, "USD")]:
        row = {name: 0.0 for name in feature_names("sender")}
        row.update(amount_paid_log1p=amount, payment_currency=currency, payment_format="ACH")
        rows.append(row)
    projected = pd.DataFrame(rows, columns=feature_names("sender"))
    projected.insert(0, "row_index", [2, 7, 9])
    projected.attrs["view"] = "sender"
    mapping = {
        "row_indices": np.array([2, 7, 9]),
        "labels": np.array([0, 1, 0]),
        "days": np.array([1, 6, 8]),
        "formats": np.array(["ACH", "ACH", "ACH"]),
        "timestamps": np.array(["2022-09-01", "2022-09-06", "2022-09-08"], dtype="datetime64[ns]"),
    }
    numeric = [name for name in feature_names("sender") if name not in {"payment_currency", "payment_format"}]
    cache = {
        "row_indices": np.array([9]),
        "sender_numeric": projected.loc[[2], numeric].to_numpy(dtype=float),
        "sender_numeric_names": np.asarray(numeric),
        "sender_payment_currency": np.array(["USD"]),
        "sender_payment_format": np.array(["ACH"]),
    }
    old_mapping = {key: values[-1:].copy() for key, values in mapping.items()}
    return projected, mapping, cache, old_mapping


def test_changed_sender16_cell_closes_admission_before_training():
    projected, mapping, cache, old_mapping = parity_packet()
    projected.loc[2, "amount_paid_log1p"] = 99.0
    with pytest.raises(ValueError, match="sender16"):
        runner.validate_check_parity(projected, mapping, cache, old_mapping)


def test_exact_check_mapping_and_sender16_cells_are_admitted():
    assert runner.validate_check_parity(*parity_packet()) == {
        "status": "PASS",
        "rows": 1,
        "sender_feature_count": 16,
        "row_order": "EXACT",
    }


@pytest.mark.parametrize(
    "violation", ["label_column", "row_order", "timestamp", "label", "category", "numeric_order", "nan"]
)
def test_check_admission_rejects_truth_misalignment_or_changed_cache(violation):
    projected, mapping, cache, old_mapping = deepcopy(parity_packet())
    if violation == "label_column":
        projected["label"] = mapping["labels"]
    elif violation == "row_order":
        projected.loc[2, "row_index"] = 8
    elif violation == "timestamp":
        old_mapping["timestamps"][0] += np.timedelta64(1, "m")
    elif violation == "label":
        old_mapping["labels"][0] = 1
    elif violation == "category":
        cache["sender_payment_currency"][0] = "EUR"
    elif violation == "numeric_order":
        cache["sender_numeric_names"] = cache["sender_numeric_names"][::-1]
    else:
        projected.loc[0, "sender_out_count_log1p"] = np.nan
    with pytest.raises(ValueError):
        runner.validate_check_parity(projected, mapping, cache, old_mapping)


def test_local_strict_pass_is_independent_of_old_transfer_fpr_failure():
    mapping = {"labels": np.tile([0, 1], 3), "days": np.repeat([8, 9, 10], 2), "formats": np.array(["ACH"] * 6)}
    selectors = {"fpr_001": {"threshold": 0.5}, "strict": {"threshold": 0.5}}
    actual = runner.compare_local_transfer(mapping, np.tile([0.1, 0.9], 3), selectors, np.full(6, 0.8), selectors)
    assert actual["local_strict_gate"] is True
    assert actual["ap_delta"] == 0.5
    point = actual["operating_points"]["strict"]
    assert point["same_burden_claim"] is False
    assert point["pooled"]["fp_delta"] == -3
    assert point["daily"]["10"]["transfer"]["fpr"] == 1.0


def test_paired_comparison_reports_rescued_and_lost_positives_at_each_frozen_point():
    mapping = {"labels": np.array([1, 1, 1, 0]), "days": np.array([8, 8, 8, 8]), "formats": np.array(["ACH"] * 4)}
    selectors = {"fpr_001": {"threshold": 0.5}, "strict": {"threshold": 0.5}}
    result = runner.compare_local_transfer(
        mapping, np.array([0.9, 0.2, 0.9, 0.1]), selectors, np.array([0.1, 0.9, 0.9, 0.1]), selectors
    )
    counts = result["operating_points"]["strict"]["pooled"]
    assert (counts["rescued_positives"], counts["lost_positives"], counts["tp_delta"]) == (1, 1, 0)


def test_null_local_point_is_failure_and_wire_without_positives_is_unsupported():
    mapping = {"labels": np.array([0, 1, 0]), "days": np.array([8, 8, 8]), "formats": np.array(["ACH", "ACH", "Wire"])}
    selectors = {"fpr_001": None, "strict": None}
    scores = np.array([0.1, 0.9, 0.2])
    actual = runner.compare_local_transfer(mapping, scores, selectors, scores, selectors)
    assert actual["local_strict_gate"] is False
    report = runner.full_report(mapping, np.ones(3, dtype=bool), scores, selectors)
    assert report["format_breakdown"]["Wire"]["ap"] is None
    assert report["format_breakdown"]["Wire"]["operating_points"]["strict"]["strict_gate"] is False


def baseline_packet():
    result = json.loads((runner.ROOT / runner.RESULT_FILE).read_text(encoding="utf-8"))
    original = json.loads((runner.ROOT / runner.REGISTRATION_FILE).read_text(encoding="utf-8"))
    inputs = {role: deepcopy(result["output_pins"][name]) for role, name in runner.INPUT_FILES.items()}
    source_pins = {runner.RESULT_FILE: runner.RESULT_SHA, runner.REGISTRATION_FILE: runner.TRANSFER_REGISTRATION_SHA}
    return inputs, source_pins, result, original


def test_mutually_consistent_unpublished_baseline_origins_are_rejected():
    inputs, pins, result, original = baseline_packet()
    pins[runner.RESULT_FILE] = "0" * 64
    with pytest.raises(ValueError, match="published"):
        runner.validate_baseline_origins(inputs, pins, result, original)


@pytest.mark.parametrize("violation", ["input", "frozen_selector", "source", "fit", "support"])
def test_baseline_contract_rejects_changed_buffer_or_frozen_metadata(violation):
    inputs, pins, result, original = baseline_packet()
    if violation == "input":
        inputs["scores"]["sha256"] = "0" * 64
    elif violation == "frozen_selector":
        result["candidates"]["hgb-sender"]["selectors"]["strict"]["threshold"] = 0.5
    elif violation == "source":
        result["source_sha256"] = "0" * 64
    elif violation == "fit":
        result["fit_calls"] = 1
    else:
        result["support"]["check_daily"]["10"][1] = 1
    with pytest.raises(ValueError):
        runner.validate_baseline_origins(inputs, pins, result, original)


def test_accepted_baseline_descriptor_forbids_old_model_deserialization():
    descriptor = runner.validate_baseline_origins(*baseline_packet())
    assert descriptor["model_load_policy"] == "NEVER_DESERIALIZE"
    assert descriptor["view"] == "sender"


def contract_packet():
    return {
        "schema": "safeflow.aml-li-local-registration.v1",
        "status": "REGISTERED",
        "target": runner.TARGET,
        "source": deepcopy(runner.SOURCE),
        "recipe": deepcopy(runner.hi.RECIPES["hgb"]),
        "selectors": deepcopy(runner.SELECTORS),
        "split_support": deepcopy(runner.SUPPORT),
        "check_daily": deepcopy(runner.DAILY),
        "features": list(feature_names("sender")),
        "candidate": runner.KEY,
        "thread_cap": 4,
        "initial_model_fit_count": 1,
        "train_ap_role": "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION",
        "test_scope": runner.SCOPE,
        "native_payment_compatible": False,
        "runtime": {"literal": True},
    }


def test_li_registration_cannot_replace_the_preregistered_recipe():
    registration = contract_packet()
    registration["recipe"]["max_iter"] = 161
    with pytest.raises(ValueError, match="contract"):
        runner.validate_registration_contract(registration, {"literal": True})


@pytest.mark.parametrize(
    "field", ["source", "selectors", "thread_cap", "initial_model_fit_count", "train_ap_role", "runtime"]
)
def test_registration_admission_rejects_changed_source_selection_or_runtime(field):
    registration = contract_packet()
    registration[field] = "changed"
    with pytest.raises(ValueError):
        runner.validate_registration_contract(registration, {"literal": True})


@pytest.mark.parametrize("existing", ["registration", "evidence"])
def test_registration_preserves_existing_paths_before_any_input_access(tmp_path, existing):
    output, evidence = tmp_path / "reg.json", tmp_path / "evidence"
    target = output if existing == "registration" else evidence
    if existing == "registration":
        target.write_bytes(b"keep")
    else:
        target.mkdir()
        (target / "keep").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        runner.register(output, evidence, "missing-source", "missing-transfer", "a" * 40)
    assert (target if existing == "registration" else target / "keep").read_bytes() == b"keep"


def test_explicit_registration_sha_is_rejected_before_other_input_access(tmp_path):
    path = tmp_path / "reg.json"
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="raw bytes"):
        runner.check_registration(path, "missing-source", "missing-evidence", "0" * 64)


def test_child_registration_admission_precedes_model_deserialization(monkeypatch, tmp_path):
    path = tmp_path / "reg.json"
    path.write_bytes(b"{}")
    model_calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: model_calls.append(True))
    with pytest.raises(ValueError, match="raw bytes"):
        runner.reload_check(
            path,
            "missing-source",
            "missing-evidence",
            "0" * 64,
            "missing-model",
            "missing-sample",
            "missing-raw",
            tmp_path / "receipt.json",
            {},
        )
    assert model_calls == []
    result = json.loads((tmp_path / "receipt.json").read_text())
    assert result["status"] == "FAILED" and result["load_calls"] == 0


class DummyPreprocessor:
    fitted_currencies = None

    def fit_transform(self, frame):
        type(self).fitted_currencies = tuple(frame["payment_currency"].unique())
        return self.transform(frame)

    def transform(self, frame):
        return frame.drop(columns=["payment_currency", "payment_format"]).to_numpy(dtype=float)


class DummyHGB:
    classes_ = np.array([0, 1])
    freeze_path = None
    events = []
    fail_fit = False
    recipe = None

    def __init__(self, **kwargs):
        type(self).recipe = kwargs

    def fit(self, encoded, labels):
        self.events.append("fit")
        if self.fail_fit:
            raise RuntimeError("literal fit failure")
        return self

    def predict_proba(self, encoded):
        if len(encoded) == 6:
            assert self.freeze_path.is_file()
            frozen = json.loads(self.freeze_path.read_text())
            assert frozen["status"] == "VALIDATION_FROZEN_BEFORE_TEST"
            assert frozen["candidate"]["train_ap"] == 1.0
            self.events.append("check")
        else:
            self.events.append("train" if len(encoded) == 2 else "validation")
        scores = encoded[:, 0]
        return np.column_stack([1 - scores, scores])


def literal_run(monkeypatch, tmp_path, fail_fit=False):
    out = tmp_path / "out"
    days = np.repeat([1, 6, 7, 8, 9, 10], 2)
    labels = np.tile([0, 1], 6)
    rows = []
    for index, label in enumerate(labels):
        row = {name: 0.0 for name in feature_names("sender")}
        row.update(
            amount_paid_log1p=0.9 if label else 0.1,
            payment_currency="TRAIN" if index < 2 else "UNSEEN",
            payment_format="ACH",
        )
        rows.append(row)
    projected = pd.DataFrame(rows, columns=feature_names("sender"))
    projected.insert(0, "row_index", np.arange(12))
    projected.attrs["view"] = "sender"
    mapping = {
        "row_indices": np.arange(12),
        "labels": labels,
        "days": days,
        "formats": np.array(["ACH"] * 12),
        "timestamps": np.repeat(
            np.array(
                ["2022-09-01", "2022-09-06", "2022-09-07", "2022-09-08", "2022-09-09", "2022-09-10"],
                dtype="datetime64[ns]",
            ),
            2,
        ),
    }
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-check": days >= 8}
    registration = contract_packet()
    registration.update(
        producer_commit="a" * 40, baseline={"selectors": {name: {"threshold": 0.5} for name in runner.SELECTORS}}
    )
    baseline = {"descriptor": registration["baseline"], "scores": np.full(6, 0.8)}
    baseline["report"] = runner.full_report(
        mapping, masks["development-check"], baseline["scores"], registration["baseline"]["selectors"]
    )
    monkeypatch.setattr(runner, "check_registration", lambda *args: registration)
    monkeypatch.setattr(runner, "materialize_dataset", lambda *args: (projected, mapping, masks, baseline))
    monkeypatch.setattr(runner.hi, "_preprocessor", lambda *args: (DummyPreprocessor(), []))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", DummyHGB)
    DummyHGB.events, DummyHGB.fail_fit, DummyHGB.freeze_path = [], fail_fit, out / "VALIDATION_FREEZE.json"

    def child(result, candidate, args, receipt, stdout, stderr, checkpoint):
        candidate["reload"] = {"status": "PASS"}
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runner.hi, "run_reload_process", child)
    return out


def test_one_train_only_fit_freezes_validation_before_new_check_scores(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path)
    result = runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    assert result["fit_calls"] == result["fit_completed_calls"] == 1
    assert result["preprocess_fit_calls"] == result["preprocess_fit_completed_calls"] == 1
    assert DummyPreprocessor.fitted_currencies == ("TRAIN",)
    assert DummyHGB.events == ["fit", "train", "validation", "check"]
    assert result["predict_calls"] == 3
    assert result["baseline_model_load_calls"] == 0
    assert result["candidate"]["train_ap"] == 1.0
    assert result["primary_strict_gate"] is True
    assert DummyHGB.recipe["max_iter"] == 160
    with np.load(out / "features-sender.npz", allow_pickle=False) as cached:
        assert cached["sender_numeric"].shape == (12, 14)
        np.testing.assert_array_equal(cached["row_indices"], np.arange(12))
        assert cached["sender_payment_currency"][2] == "UNSEEN"
    with np.load(out / f"{runner.KEY}-train.npz", allow_pickle=False) as scores:
        np.testing.assert_array_equal(scores["scores"], [0.1, 0.9])


def test_failed_initial_fit_retains_attempt_without_freeze_or_check_scores(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path, fail_fit=True)
    with pytest.raises(RuntimeError, match="literal fit"):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    result = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert result["fit_calls"] == 1 and result["fit_completed_calls"] == 0
    assert not (out / "VALIDATION_FREEZE.json").exists()
    assert not (out / f"{runner.KEY}-development-check.npz").exists()


def reload_packet(tmp_path):
    projected, _, _, _ = parity_packet()
    features = projected.loc[:, list(feature_names("sender"))].copy()
    features["amount_paid_log1p"] = [0.1, 0.9, 0.1]
    artifact = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": "hgb",
        "view": "sender",
        "target": runner.TARGET,
        "feature_names": list(feature_names("sender")),
        "registration_sha256": "b" * 64,
        "source_sha256": runner.SOURCE["sha256"],
        "native_payment_compatible": False,
        "model_class": "HistGradientBoostingClassifier",
        "recipe": runner.hi.RECIPES["hgb"],
        "classes": [0, 1],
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
        paths["sample"], encoded=DummyPreprocessor().transform(features), expected=np.array([0.1, 0.9, 0.1])
    )
    paths["raw_features"].write_text(
        json.dumps({"columns": list(features.columns), "data": features.to_numpy().tolist()})
    )
    return paths, {role: runner.raw_pin(path) for role, path in paths.items()}


def test_child_reconstructs_raw_preprocessing_and_scores_without_new_fit(monkeypatch, tmp_path):
    paths, pins = reload_packet(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: contract_packet())
    result = runner.reload_check(
        "reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json"
    )
    assert result["status"] == "PASS" and result["whole_packet_admission"] == "PASS"
    assert result["load_calls"] == result["load_completed_calls"] == 2
    assert result["buffer_read_calls"] == result["buffer_read_completed_calls"] == 3
    assert result["raw_read_calls"] == result["transform_calls"] == result["predict_calls"] == 1
    assert result["fit_calls"] == result["preprocess_fit_calls"] == 0


@pytest.mark.parametrize("role", ["model", "sample", "raw_features"])
def test_every_child_buffer_pin_is_checked_before_any_deserializer(monkeypatch, tmp_path, role):
    paths, pins = reload_packet(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: contract_packet())
    calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: calls.append("model"))
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: calls.append("arrays"))
    paths[role].write_bytes(b"changed")
    with pytest.raises(ValueError, match="buffer pin"):
        runner.reload_check(
            "reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json"
        )
    assert calls == []
    result = json.loads((tmp_path / "receipt.json").read_text())
    assert result["status"] == "FAILED" and result["load_calls"] == 0


def test_wrong_raw_schema_stops_before_model_decode_or_transform(monkeypatch, tmp_path):
    paths, pins = reload_packet(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: contract_packet())
    raw = json.loads(paths["raw_features"].read_text())
    raw["columns"][0] = "label"
    paths["raw_features"].write_text(json.dumps(raw))
    pins["raw_features"] = runner.raw_pin(paths["raw_features"])
    with pytest.raises(ValueError, match="raw sender16 schema"):
        runner.reload_check(
            "reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json"
        )
    result = json.loads((tmp_path / "receipt.json").read_text())
    assert result["load_calls"] == result["transform_calls"] == result["predict_calls"] == 0


def test_prior_run_output_is_preserved_before_input_access(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        runner.run_registered("missing", "missing", out, "missing", "b" * 64)
    assert (out / "keep").read_bytes() == b"keep"


def test_cli_run_requires_explicit_registration_sha(capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(["run", "--registration", "r", "--source", "s", "--output", "o", "--evidence-root", "e"])
    assert exc.value.code == 2
    assert "--registration-sha256" in capsys.readouterr().err


def test_interrupted_child_retains_unknown_calls_without_freeze(monkeypatch, tmp_path):
    real_reload = runner.hi.run_reload_process
    out = literal_run(monkeypatch, tmp_path)
    monkeypatch.setattr(runner.hi, "run_reload_process", real_reload)

    def interrupted(args, **kwargs):
        receipt = args[args.index("--receipt") + 1]
        partial = runner.new_ledger("safeflow.aml-li-local-reload.v1")
        partial["calls"]["load"]["attempted"] = 1
        partial["load_calls"] = 1
        runner.hi.save_json(receipt, partial)
        raise subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(runner.hi.subprocess, "run", interrupted)
    with pytest.raises(subprocess.TimeoutExpired):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    result = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert result["call_accounting_complete"] is False
    assert result["load_calls"] == 1 and result["load_completed_calls"] == 0
    assert result["candidate"].get("reload_call_outcome") == "UNKNOWN"
    assert not (out / "VALIDATION_FREEZE.json").exists()


def admission_packet(monkeypatch, tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    registration = contract_packet()
    inputs, _, _, _ = baseline_packet()
    pins = {}
    for name in runner.PIN_FILES:
        original = runner.ROOT / name
        data = original.read_bytes()
        pins[name] = hashlib.sha256(data).hexdigest()
        snapshot = evidence / "producer-snapshot" / name
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_bytes(data)
    _, descriptor = runner.baseline_metadata(inputs, pins)
    runtime = {"literal": True, "files": []}
    runner.hi.save_json(evidence / "RUNTIME_MANIFEST.json", runtime)
    runner.hi.save_json(
        evidence / "SNAPSHOT_MANIFEST.json",
        {"schema": "safeflow.aml-li-local-snapshot.v1", "inputs": inputs, "source_pins": pins},
    )
    registration.update(
        inputs=inputs,
        baseline=descriptor,
        source_pins=pins,
        producer_commit="a" * 40,
        git_source_provenance={name: {"executed_sha256": digest} for name, digest in pins.items()},
        runtime_manifest_pin=runner.raw_pin(evidence / "RUNTIME_MANIFEST.json"),
        snapshot_manifest_pin=runner.raw_pin(evidence / "SNAPSHOT_MANIFEST.json"),
    )
    monkeypatch.setattr(runner.hi, "runtime_manifest", lambda: deepcopy(runtime))

    def source_hash(path, *, sha256, size):
        if str(path) == "source-li.csv":
            assert sha256 == runner.SOURCE["sha256"] and size == 650422357
            raise ValueError("source mutation")
        assert Path(path).parent.name == "BASELINE_INPUTS"

    monkeypatch.setattr(runner.hi, "validate_source_bytes", source_hash)
    return evidence, registration


@pytest.mark.parametrize("violation", ["runtime", "producer", "baseline", "source"])
def test_whole_child_admission_rejects_stale_packet_before_any_model_or_npz_decode(monkeypatch, tmp_path, violation):
    evidence, registration = admission_packet(monkeypatch, tmp_path)
    if violation == "runtime":
        registration["runtime"] = {"changed": True}
    elif violation == "producer":
        (evidence / "producer-snapshot" / "scripts/phase4/aml_li_local_experiment.py").write_bytes(b"changed")
    elif violation == "baseline":
        registration["inputs"]["scores"]["sha256"] = "0" * 64
    reg_path = tmp_path / "reg.json"
    runner.hi.save_json(reg_path, registration)
    paths, pins = reload_packet(tmp_path)
    model_calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: model_calls.append("model"))
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: model_calls.append("npz"))
    with pytest.raises(ValueError):
        runner.reload_check(
            reg_path,
            "source-li.csv",
            evidence,
            runner.hi.file_sha(reg_path),
            **paths,
            pins=pins,
            receipt=tmp_path / "receipt.json",
        )
    assert model_calls == []
    result = json.loads((tmp_path / "receipt.json").read_text())
    assert result["buffer_read_calls"] == result["load_calls"] == result["fit_calls"] == 0


def test_child_deserializes_the_verified_buffers_when_paths_change_later(monkeypatch, tmp_path):
    paths, pins = reload_packet(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: contract_packet())
    original_json_load = json.load

    def replace_paths_after_buffers_were_checked(stream):
        paths["model"].write_bytes(b"changed model")
        paths["sample"].write_bytes(b"changed sample")
        paths["raw_features"].write_bytes(b"changed raw")
        return original_json_load(stream)

    monkeypatch.setattr(runner.json, "load", replace_paths_after_buffers_were_checked)
    result = runner.reload_check(
        "reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json"
    )
    assert result["status"] == "PASS" and result["preprocessor_and_estimator_parity"] is True


def test_direct_cli_entry_has_all_execution_helpers_before_parsing(monkeypatch):
    namespace = {"__file__": runner.__file__, "__name__": "__main__"}

    class ProbeComplete(Exception):
        pass

    def parse_probe(*args, **kwargs):
        assert all(
            callable(namespace.get(name)) for name in ("full_report", "compare_local_transfer", "validate_check_parity")
        )
        raise ProbeComplete

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_probe)
    with pytest.raises(ProbeComplete):
        exec(compile(Path(runner.__file__).read_text(encoding="utf-8"), runner.__file__, "exec"), namespace)
