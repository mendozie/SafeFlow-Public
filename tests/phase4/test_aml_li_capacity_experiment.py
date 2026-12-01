"""Capacity contracts use tiny cached literals and dummy learners only."""

import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts.phase4 import aml_li_capacity_experiment as runner
from scripts.phase4.aml_prefix import feature_names


def cached_literal():
    numeric = [name for name in feature_names("sender") if name not in runner.local.CATEGORIES]
    cache = {
        "row_indices": np.array([2, 7, 9]),
        "sender_numeric_names": np.asarray(numeric),
        "sender_numeric": np.zeros((3, 14)),
        "sender_payment_currency": np.array(["TRAIN", "VALIDATION", "CHECK"]),
        "sender_payment_format": np.array(["ACH", "ACH", "Wire"]),
    }
    mapping = {
        "row_indices": np.array([2, 7, 9]),
        "labels": np.array([0, 1, 0]),
        "days": np.array([1, 6, 8]),
        "formats": np.array(["ACH", "ACH", "Wire"]),
        "timestamps": np.array(["2022-09-01", "2022-09-06", "2022-09-08"], dtype="datetime64[ns]"),
    }
    return cache, mapping


def test_admitted_cache_preserves_complete_ordered_sender16_and_five_mapping():
    features, masks = runner.validate_cached_sender16(*cached_literal())
    assert tuple(features.columns) == feature_names("sender")
    assert features.payment_currency.tolist() == ["TRAIN", "VALIDATION", "CHECK"]
    assert {name: mask.tolist() for name, mask in masks.items()} == {
        "train": [True, False, False],
        "validation": [False, True, False],
        "development-check": [False, False, True],
    }


def baseline_packet():
    result = json.loads((runner.ROOT / runner.RESULT_FILE).read_text(encoding="utf-8"))
    original = json.loads((runner.ROOT / runner.REGISTRATION_FILE).read_text(encoding="utf-8"))
    inputs = {role: deepcopy(result["output_pins"][name]) for role, name in runner.INPUT_FILES.items()}
    pins = {**original["source_pins"], runner.RESULT_FILE: runner.RESULT_SHA,
            runner.REGISTRATION_FILE: runner.BASELINE_REGISTRATION_SHA}
    return inputs, pins, result, original


def test_mutually_consistent_unpublished_capacity_baseline_is_rejected():
    inputs, pins, result, original = baseline_packet()
    pins[runner.RESULT_FILE] = "0" * 64
    with pytest.raises(ValueError, match="accepted"):
        runner.validate_baseline_origins(inputs, pins, result, original)


def test_new_strict_success_is_independent_of_failed_baseline_daily_budget():
    mapping = {"labels": np.tile([0, 1], 3), "days": np.repeat([8, 9, 10], 2), "formats": np.array(["ACH"] * 6)}
    points = {"fpr_001": {"threshold": 0.5}, "strict": {"threshold": 0.5}}
    actual = runner.compare_capacity(mapping, np.tile([0.1, 0.9], 3), points, np.full(6, 0.8), points)
    assert actual["capacity_strict_gate"] is True
    assert actual["ap_delta"] == 0.5
    strict = actual["operating_points"]["strict"]
    assert strict["same_burden_claim"] is False
    assert strict["pooled"]["fp_delta"] == -3
    assert strict["daily"]["10"]["baseline160"]["fpr"] == 1.0


def test_explicit_registration_raw_sha_is_checked_before_other_inputs(tmp_path):
    registration = tmp_path / "registration.json"
    registration.write_bytes(b"{}")
    with pytest.raises(ValueError, match="raw bytes"):
        runner.check_registration(registration, "missing-source", "missing-evidence", "0" * 64)


@pytest.mark.parametrize("existing", ["registration", "evidence"])
def test_registration_preserves_existing_bytes_before_any_input_access(tmp_path, existing):
    output, evidence = tmp_path / "registration.json", tmp_path / "evidence"
    if existing == "registration":
        output.write_bytes(b"keep")
        preserved = output
    else:
        evidence.mkdir()
        preserved = evidence / "keep"
        preserved.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        runner.register(output, evidence, "missing-source", "missing-baseline", "a" * 40)
    assert preserved.read_bytes() == b"keep"


def artifact_metadata():
    return {
        "schema": "safeflow.external-aml-artifact.v1", "experiment": "AML-LIC01", "candidate": runner.KEY,
        "family": "hgb", "view": "sender", "target": runner.local.TARGET,
        "feature_names": list(feature_names("sender")), "registration_sha256": "b" * 64,
        "source_sha256": runner.local.SOURCE["sha256"], "native_payment_compatible": False,
        "model_class": "HistGradientBoostingClassifier", "recipe": deepcopy(runner.RECIPE), "classes": [0, 1],
    }


def test_capacity_artifact_cannot_masquerade_as_old_160_recipe():
    artifact = artifact_metadata()
    artifact["recipe"]["max_iter"] = 160
    with pytest.raises(ValueError, match="artifact"):
        runner.validate_capacity_artifact(artifact, "b" * 64)


def test_child_registration_failure_occurs_before_any_deserializer(monkeypatch, tmp_path):
    registration = tmp_path / "registration.json"
    registration.write_bytes(b"{}")
    calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: calls.append("model"))
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: calls.append("npz"))
    with pytest.raises(ValueError, match="raw bytes"):
        runner.reload_check(
            registration, "missing-source", "missing-evidence", "0" * 64,
            "missing-model", "missing-sample", "missing-raw", tmp_path / "receipt.json", {},
        )
    assert calls == []


def test_accepted_published_baseline_preserves_frozen_points_without_model_access():
    descriptor = runner.validate_baseline_origins(*baseline_packet())
    assert descriptor["recipe"]["max_iter"] == 160
    assert descriptor["model_load_policy"] == "NEVER_DESERIALIZE"
    assert descriptor["selectors"]["strict"]["threshold"] == baseline_packet()[2]["candidate"]["selectors"]["strict"]["threshold"]


@pytest.mark.parametrize("violation", ["truth", "day", "timestamp", "format", "row_order", "numeric_order", "nan", "category"])
def test_corrupt_cache_or_mapping_is_rejected(violation):
    cache, mapping = cached_literal()
    if violation == "truth":
        mapping["labels"][0] = 2
    elif violation == "day":
        mapping["days"][0] = 11
    elif violation == "timestamp":
        mapping["timestamps"][0] += np.timedelta64(1, "s")
    elif violation == "format":
        mapping["formats"][0] = "Cash"
    elif violation == "row_order":
        mapping["row_indices"] = cache["row_indices"] = np.array([7, 2, 9])
    elif violation == "numeric_order":
        cache["sender_numeric_names"] = cache["sender_numeric_names"][::-1]
    elif violation == "nan":
        cache["sender_numeric"][0, 0] = np.nan
    else:
        cache["sender_payment_currency"][0] = ""
    with pytest.raises(ValueError):
        runner.validate_cached_sender16(cache, mapping)


def test_smaller_valid_cache_cannot_claim_the_fixed_complete_census():
    _, mapping = cached_literal()
    with pytest.raises(ValueError, match="census"):
        runner.validate_cached_census(mapping)


def saved_score_literal():
    _, mapping = cached_literal()
    masks = {"train": mapping["days"] <= 5, "validation": mapping["days"] == 6,
             "development-check": mapping["days"] == 8}
    arrays = {role: {"scores": np.array([0.2])} for role in masks}
    selectors = {"fpr_001": {"threshold": 0.5}, "strict": {"threshold": 0.5}}
    candidate = {role: runner.local.full_report(mapping, mask, arrays[role]["scores"], selectors)
                 for role, mask in masks.items()}
    candidate["train_ap"] = candidate["train"]["ap"]
    return mapping, masks, arrays, {"candidate": candidate}, selectors


def test_saved_baseline_scores_reproduce_all_three_accepted_reports():
    actual = runner.qualify_saved_scores(*saved_score_literal())
    assert set(actual["reports"]) == {"train", "validation", "development-check"}
    assert actual["reports"]["validation"]["ap"] == 1.0


@pytest.mark.parametrize("violation", ["score", "nan", "shape", "extra_array", "report", "train_ap"])
def test_baseline_report_or_score_drift_closes_admission(violation):
    mapping, masks, arrays, published, selectors = saved_score_literal()
    if violation == "score":
        arrays["validation"]["scores"][0] = 0.9
    elif violation == "nan":
        arrays["validation"]["scores"][0] = np.nan
    elif violation == "shape":
        arrays["validation"]["scores"] = np.array([[0.2]])
    elif violation == "extra_array":
        arrays["validation"]["labels"] = np.array([1])
    elif violation == "report":
        published["candidate"]["development-check"]["support"]["rows"] += 1
    else:
        published["candidate"]["train_ap"] = 1.0
    with pytest.raises(ValueError, match="score|report"):
        runner.qualify_saved_scores(mapping, masks, arrays, published, selectors)


class DummyPreprocessor:
    fitted_currencies = ()

    def fit_transform(self, features):
        type(self).fitted_currencies = tuple(features.payment_currency.unique())
        return self.transform(features)

    def transform(self, features):
        numeric = [name for name in feature_names("sender") if name not in runner.local.CATEGORIES]
        return np.column_stack([features[numeric].to_numpy(), np.zeros((len(features), 2))])


class DummyHGB:
    events = []
    fail_fit = False
    freeze_path = None
    train_path = None
    classes_ = np.array([0, 1])

    def __init__(self, **kwargs):
        self.recipe = kwargs

    def get_params(self):
        return self.recipe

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
        elif len(encoded) == 2:
            self.events.append("train")
        elif len(encoded) == 4:
            assert self.train_path.is_file()
            self.events.append("validation")
        scores = encoded[:, 0]
        return np.column_stack([1 - scores, scores])


def literal_run(monkeypatch, tmp_path, fail_fit=False):
    out = tmp_path / "out"
    days, labels = np.repeat([1, 6, 7, 8, 9, 10], 2), np.tile([0, 1], 6)
    rows = []
    for index, label in enumerate(labels):
        row = {name: 0.0 for name in feature_names("sender")}
        row.update(amount_paid_log1p=0.9 if label else 0.1,
                   payment_currency="TRAIN" if index < 2 else "UNSEEN", payment_format="ACH")
        rows.append(row)
    features = pd.DataFrame(rows, columns=feature_names("sender"))
    mapping = {"row_indices": np.arange(12), "labels": labels, "days": days,
               "formats": np.array(["ACH"] * 12),
               "timestamps": np.array([f"2022-09-{day:02d}" for day in days], dtype="datetime64[ns]")}
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-check": days >= 8}
    registration = runner.registration_fields({"literal": True})
    descriptor = {"selectors": {name: {"threshold": 0.5} for name in runner.local.SELECTORS}}
    registration.update(producer_commit="a" * 40, baseline=descriptor, inputs={"literal": True})
    baseline = {"descriptor": descriptor, "scores": {name: np.full(int(mask.sum()), 0.8) for name, mask in masks.items()}}
    baseline["reports"] = {name: runner.local.full_report(mapping, mask, baseline["scores"][name], descriptor["selectors"])
                           for name, mask in masks.items()}
    monkeypatch.setattr(runner, "check_registration", lambda *args: registration)
    monkeypatch.setattr(runner, "materialize_dataset", lambda *args: (features, mapping, masks, baseline))
    monkeypatch.setattr(runner.hi, "_preprocessor", lambda *args: (DummyPreprocessor(), [False] * 14 + [True] * 2))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", DummyHGB)
    DummyHGB.events, DummyHGB.fail_fit = [], fail_fit
    DummyHGB.freeze_path, DummyHGB.train_path = out / "VALIDATION_FREEZE.json", out / f"{runner.KEY}-train.npz"

    def child_process(args, **kwargs):
        assert "--registration-sha256" in args
        runner.main(args[args.index("reload-check"):])
        return SimpleNamespace(returncode=0, stdout="literal child", stderr="")

    monkeypatch.setattr(runner.hi.subprocess, "run", child_process)
    return out


def test_one640_fit_train_only_then_verified_reload_and_freeze_before_check(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path)
    result = runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    assert result["fit_calls"] == result["fit_completed_calls"] == 1
    assert result["preprocess_fit_calls"] == result["preprocess_fit_completed_calls"] == 1
    assert result["predict_calls"] == result["predict_completed_calls"] == 4
    assert result["transform_calls"] == result["transform_completed_calls"] == 3
    assert result["load_calls"] == result["load_completed_calls"] == 3
    assert result["buffer_read_calls"] == result["buffer_read_completed_calls"] == 4
    assert result["raw_read_calls"] == result["reload_process_calls"] == 1
    assert result["baseline_model_load_calls"] == result["baseline_model_predict_calls"] == 0
    assert result["source_parse_calls"] == result["source_projection_calls"] == 0
    assert DummyPreprocessor.fitted_currencies == ("TRAIN",)
    assert DummyHGB.events == ["fit", "train", "validation", "validation", "check"]
    assert result["candidate"]["recipe"]["max_iter"] == 640
    assert runner.local.hi.RECIPES["hgb"]["max_iter"] == 160
    assert result["primary_strict_gate"] is True
    assert set(result["comparisons"]) == {"train", "validation", "development-check"}
    assert result["comparisons"]["development-check"]["operating_points"]["strict"]["same_burden_claim"] is False
    assert result["candidate"]["reload"]["whole_packet_admission"] == "PASS"


def test_failed_initial_fit_retains_attempt_without_freeze_or_check(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path, fail_fit=True)
    with pytest.raises(RuntimeError, match="literal fit"):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    result = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert result["fit_calls"] == 1 and result["fit_completed_calls"] == 0
    assert not (out / "VALIDATION_FREEZE.json").exists()
    assert not (out / f"{runner.KEY}-development-check.npz").exists()


@pytest.mark.parametrize("partial", [True, False])
def test_interrupted_child_retains_unknown_accounting_without_freeze(monkeypatch, tmp_path, partial):
    out = literal_run(monkeypatch, tmp_path)

    def interrupted(args, **kwargs):
        if partial:
            receipt = runner.new_ledger("safeflow.aml-li-capacity-reload.v1")
            receipt["calls"]["load"]["attempted"] = receipt["load_calls"] = 1
            runner.hi.save_json(args[args.index("--receipt") + 1], receipt)
        raise subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(runner.hi.subprocess, "run", interrupted)
    with pytest.raises(subprocess.TimeoutExpired):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    result = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert result["call_accounting_complete"] is False
    assert result["candidate"]["reload_call_outcome"] == "UNKNOWN"
    assert result["load_calls"] == int(partial) and result["load_completed_calls"] == 0
    assert not (out / "VALIDATION_FREEZE.json").exists()


def test_previous_run_output_is_preserved_before_inputs(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        runner.run_registered("missing", "missing", out, "missing", "b" * 64)
    assert (out / "keep").read_bytes() == b"keep"


def test_cli_requires_explicit_registration_sha(capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(["run", "--registration", "r", "--source", "s", "--evidence-root", "e", "--output", "o"])
    assert exc.value.code == 2
    assert "--registration-sha256" in capsys.readouterr().err


@pytest.mark.parametrize("field", ["recipe", "selectors", "features", "split_support", "source", "runtime"])
def test_capacity_registration_drift_is_rejected(field):
    registration = runner.registration_fields({"literal": True})
    registration[field] = None
    with pytest.raises(ValueError, match="contract"):
        runner.validate_registration_contract(registration, {"literal": True})


@pytest.mark.parametrize("violation", ["input", "qualification", "producer", "final_guard", "model_pin", "helper"])
def test_accepted_origin_does_not_admit_changed_cache_or_producer_contract(violation):
    inputs, pins, result, original = baseline_packet()
    if violation == "input":
        inputs["features"]["bytes"] -= 1
    elif violation == "qualification":
        result["source_qualification"]["actual_source_mapping"] = "PARTIAL"
    elif violation == "producer":
        result["producer_commit"] = "0" * 40
    elif violation == "final_guard":
        result["final_source_producer_runtime_registration_check"] = "UNKNOWN"
    elif violation == "model_pin":
        result["candidate"]["model_pin"]["sha256"] = "0" * 64
    else:
        pins["scripts/phase4/aml_li_local_experiment.py"] = "0" * 64
    with pytest.raises(ValueError):
        runner.validate_baseline_origins(inputs, pins, result, original)


def admission_packet(monkeypatch, tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    inputs, _, _, original = baseline_packet()
    runtime = {**deepcopy(original["runtime"]), "files": []}
    registration = runner.registration_fields(original["runtime"])
    pins = {}
    for name in runner.PIN_FILES:
        data = (runner.ROOT / name).read_bytes()
        pins[name] = hashlib.sha256(data).hexdigest()
        target = evidence / "producer-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    _, _, descriptor = runner.baseline_metadata(inputs, pins)
    runner.hi.save_json(evidence / "RUNTIME_MANIFEST.json", runtime)
    runner.hi.save_json(evidence / "SNAPSHOT_MANIFEST.json",
                        {"schema": "safeflow.aml-li-capacity-snapshot.v1", "inputs": inputs, "source_pins": pins})
    registration.update(
        inputs=inputs, baseline=descriptor, source_pins=pins, producer_commit="a" * 40,
        git_source_provenance={name: {"executed_sha256": digest} for name, digest in pins.items()},
        runtime_manifest_pin=runner.local.raw_pin(evidence / "RUNTIME_MANIFEST.json"),
        snapshot_manifest_pin=runner.local.raw_pin(evidence / "SNAPSHOT_MANIFEST.json"),
    )
    monkeypatch.setattr(runner.hi, "runtime_manifest", lambda: deepcopy(runtime))

    def source_bytes(path, *, sha256, size):
        if Path(path).name == "li-source.csv":
            assert sha256 == runner.local.SOURCE["sha256"] and size == 650422357
            raise ValueError("source mutation")
        assert Path(path).parent.name == "BASELINE_INPUTS"

    monkeypatch.setattr(runner.hi, "validate_source_bytes", source_bytes)
    return evidence, registration


@pytest.mark.parametrize("violation", ["runtime", "producer", "origin", "source", "snapshot_manifest"])
def test_whole_child_admission_precedes_all_buffer_decoders(monkeypatch, tmp_path, violation):
    evidence, registration = admission_packet(monkeypatch, tmp_path)
    if violation == "runtime":
        registration["runtime"] = {"changed": True}
    elif violation == "producer":
        (evidence / "producer-snapshot" / "scripts/phase4/aml_li_capacity_experiment.py").write_bytes(b"changed")
    elif violation == "origin":
        registration["inputs"]["train"]["sha256"] = "0" * 64
    elif violation == "snapshot_manifest":
        (evidence / "SNAPSHOT_MANIFEST.json").write_bytes(b"changed")
    reg = tmp_path / "reg.json"
    runner.hi.save_json(reg, registration)
    calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: calls.append("model"))
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: calls.append("npz"))
    reason = {"runtime": "contract", "producer": "producer bytes", "origin": "cache contract",
              "source": "source mutation", "snapshot_manifest": "metadata buffer pin"}[violation]
    with pytest.raises(ValueError, match=reason):
        runner.reload_check(reg, "li-source.csv", evidence, runner.hi.file_sha(reg),
                             "missing-model", "missing-sample", "missing-raw", tmp_path / "receipt.json", {})
    assert calls == []
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert receipt["buffer_read_calls"] == receipt["load_calls"] == receipt["fit_calls"] == 0


def reload_packet(monkeypatch, tmp_path):
    cache, mapping = cached_literal()
    features, _ = runner.validate_cached_sender16(cache, mapping)
    features["amount_paid_log1p"] = [0.1, 0.9, 0.1]
    artifact = {**artifact_metadata(), "model": DummyHGB(**runner.RECIPE, categorical_features=[False] * 14 + [True] * 2),
                "preprocessor": DummyPreprocessor()}
    paths = {"model": tmp_path / "model.joblib", "sample": tmp_path / "sample.npz", "raw_features": tmp_path / "raw.json"}
    runner.joblib.dump(artifact, paths["model"])
    runner.local.save_arrays(paths["sample"], encoded=DummyPreprocessor().transform(features), expected=np.array([0.1, 0.9, 0.1]))
    runner.hi.save_json(paths["raw_features"], {"columns": list(features.columns), "data": features.to_numpy().tolist()})
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", DummyHGB)
    monkeypatch.setattr(runner, "check_registration", lambda *args: runner.registration_fields({"literal": True}))
    return paths, {role: runner.local.raw_pin(path) for role, path in paths.items()}


@pytest.mark.parametrize("role", ["model", "sample", "raw_features"])
def test_all_three_reload_pins_are_admitted_before_first_decode(monkeypatch, tmp_path, role):
    paths, pins = reload_packet(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(runner.joblib, "load", lambda *args: calls.append("model"))
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: calls.append("npz"))
    paths[role].write_bytes(b"changed")
    with pytest.raises(ValueError, match="buffer pin"):
        runner.reload_check("reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json")
    assert calls == []
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert receipt["load_calls"] == receipt["raw_read_calls"] == receipt["fit_calls"] == 0


def test_verified_reload_buffers_are_used_if_paths_change_after_admission(monkeypatch, tmp_path):
    paths, pins = reload_packet(monkeypatch, tmp_path)
    original = json.load

    def replace_paths(stream):
        for path in paths.values():
            path.write_bytes(b"changed after admission")
        return original(stream)

    monkeypatch.setattr(runner.json, "load", replace_paths)
    result = runner.reload_check("reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json")
    assert result["status"] == "PASS"
    assert result["load_calls"] == 2 and result["buffer_read_calls"] == 3
    assert result["process_cpu_s"] >= 0 and result["elapsed_wall_s"] > 0


def test_wrong_raw_feature_schema_stops_before_any_npz_or_model_decode(monkeypatch, tmp_path):
    paths, pins = reload_packet(monkeypatch, tmp_path)
    raw = json.loads(paths["raw_features"].read_text())
    raw["columns"][0] = "label"
    runner.hi.save_json(paths["raw_features"], raw)
    pins["raw_features"] = runner.local.raw_pin(paths["raw_features"])
    with pytest.raises(ValueError, match="sender16 schema"):
        runner.reload_check("reg", "source", "evidence", "b" * 64, **paths, pins=pins, receipt=tmp_path / "receipt.json")
    result = json.loads((tmp_path / "receipt.json").read_text())
    assert result["load_calls"] == result["transform_calls"] == result["predict_calls"] == 0


def test_actual_estimator_categorical_mask_cannot_drift_from_sender16(monkeypatch):
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", DummyHGB)
    artifact = {**artifact_metadata(), "model": DummyHGB(**runner.RECIPE, categorical_features=[False] * 16),
                "preprocessor": DummyPreprocessor()}
    with pytest.raises(ValueError, match="estimator"):
        runner.validate_capacity_artifact(artifact, "b" * 64)


@pytest.mark.parametrize("child_case", ["missing", "claimed_pass_wrong_identity"])
def test_missing_or_untrusted_success_receipt_cannot_freeze(monkeypatch, tmp_path, child_case):
    out = literal_run(monkeypatch, tmp_path)

    def child_process(args, **kwargs):
        if child_case == "claimed_pass_wrong_identity":
            runner.main(args[args.index("reload-check"):])
            path = Path(args[args.index("--receipt") + 1])
            receipt = json.loads(path.read_text())
            receipt["registration_sha256"] = "0" * 64
            runner.hi.save_json(path, receipt)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(runner.hi.subprocess, "run", child_process)
    with pytest.raises(RuntimeError, match="reload failed"):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    result = json.loads((out / "FAILURE_RECEIPT.json").read_text())
    assert result["call_accounting_complete"] is False
    assert result["candidate"]["reload_call_outcome"] == "UNKNOWN"
    assert not (out / "VALIDATION_FREEZE.json").exists()


def test_all_five_cache_pins_precede_first_npz_decode(monkeypatch, tmp_path):
    evidence = tmp_path / "evidence"
    registration = {"source_pins": {}, "inputs": {}}
    for role, path in runner.input_paths(evidence).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not decoded")
        registration["inputs"][role] = runner.local.raw_pin(path)
    runner.input_paths(evidence)["development-check"].write_bytes(b"changed")
    monkeypatch.setattr(runner, "baseline_metadata", lambda *args: ({}, {}, {}))
    decoded = []
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: decoded.append(True))
    result = runner.new_ledger("literal")
    with pytest.raises(ValueError, match="buffer pin"):
        runner.materialize_dataset(evidence, registration, result, tmp_path / "checkpoint.json")
    assert decoded == []
    assert result["buffer_read_calls"] == 5 and result["buffer_read_completed_calls"] == 4
    assert result["load_calls"] == 0


def test_fresh_windows_cli_rejects_bad_registration_before_deserialization(tmp_path):
    reg, receipt = tmp_path / "reg.json", tmp_path / "receipt.json"
    reg.write_bytes(b"{}")
    args = [sys.executable, "-B", "-X", "utf8", str(Path(runner.__file__).resolve()), "reload-check",
            "--registration", str(reg), "--source", "missing-source", "--evidence-root", "missing-evidence",
            "--registration-sha256", "0" * 64, "--receipt", str(receipt)]
    for name in ("model", "sample", "raw-features"):
        args += ["--" + name, "missing", "--" + name + "-sha256", "0" * 64, "--" + name + "-bytes", "0"]
    child = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", check=False)
    assert child.returncode != 0 and "raw bytes differ" in child.stderr
    result = json.loads(receipt.read_text())
    assert result["status"] == "FAILED" and result["new_process"] is True
    assert result["load_calls"] == result["buffer_read_calls"] == result["predict_calls"] == 0
    if sys.platform == "win32":
        assert result["peak_working_set_bytes"] > 0


def test_terminal_checkpoint_failure_cannot_leave_a_success_result(monkeypatch, tmp_path):
    out = literal_run(monkeypatch, tmp_path)
    save_json = runner.hi.save_json

    def failed_checkpoint(path, value, **kwargs):
        if Path(path).name == "CHECKPOINT.json" and value.get("status") == "MEASURED_DEVELOPMENT_RESULT":
            raise OSError("literal terminal checkpoint failure")
        return save_json(path, value, **kwargs)

    monkeypatch.setattr(runner.hi, "save_json", failed_checkpoint)
    with pytest.raises(OSError, match="terminal checkpoint"):
        runner.run_registered("reg", "source", out, "evidence", "b" * 64)
    assert not (out / "RESULT.json").exists()
    assert json.loads((out / "FAILURE_RECEIPT.json").read_text())["status"] == "FAILED_RETAINED_EVIDENCE"
