"""Control40 admission/coordinator literals; no real data or estimator fits."""

import json
import subprocess
import sys
import threading
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import pytest

from scripts.phase4 import aml_li_context_experiment as runner


def literal_frame():
    return pd.DataFrame({
        name: ["USD", "USD"] if name == "payment_currency" else
        ["ACH", "Wire"] if name == "payment_format" else np.zeros(2)
        for name in runner.FEATURES
    })


def test_exact_control40_order_and_dimensions():
    frame = runner.validate_raw_frame(literal_frame())
    assert list(frame) == list(runner.FEATURES)
    assert len(runner.NUMERIC) == 38 and len(runner.FEATURES) == 40


@pytest.mark.parametrize("name", ["labels", "actor_id", "account_token", "motif_missing", "amount_received"])
def test_forbidden_or_extra_input_is_rejected(name):
    frame = literal_frame()
    frame[name] = 0
    with pytest.raises(ValueError, match="ordered control40"):
        runner.validate_raw_frame(frame)


def cached_literal():
    days = np.array([1, 1, 6, 6, 8, 8, 9, 9, 10, 10])
    frame = pd.concat([literal_frame()] * 5, ignore_index=True)
    frame.iloc[:, 0] = np.tile([0.1, 0.9], 5)
    mapping = {"row_indices": np.arange(10), "labels": np.tile([0, 1], 5), "days": days,
               "formats": frame.payment_format.to_numpy(dtype=str),
               "timestamps": np.asarray([f"2022-09-{day:02d}T01:00" for day in days], dtype="datetime64[ns]")}
    numeric = [name for name in runner.cap.feature_names("sender") if name not in runner.local.CATEGORIES]
    baseline = {"row_indices": mapping["row_indices"], "sender_numeric_names": np.asarray(numeric),
                "sender_numeric": frame[numeric].to_numpy(),
                **{"sender_" + name: frame[name].to_numpy(dtype=str) for name in runner.local.CATEGORIES}}
    cache = {"row_indices": mapping["row_indices"], "numeric": np.c_[frame[list(runner.NUMERIC)].to_numpy(), np.zeros((10, 3))],
             "numeric_names": np.asarray([*runner.NUMERIC, *runner.M3]), "feature_names": np.asarray([*runner.FEATURES, *runner.M3]),
             **{name: frame[name].to_numpy(dtype=str) for name in runner.local.CATEGORIES}}
    raw_mapping = {**mapping, "splits": np.array(["train"] * 2 + ["validation"] * 2 + ["check"] * 6)}
    return frame, cache, raw_mapping, baseline, mapping


def test_all_rows_and_mapping_preserved_motif_columns_removed():
    frame, cache, mapping, baseline, old_mapping = cached_literal()
    actual, joined, masks = runner.validate_context_cache(cache, mapping, baseline, old_mapping)
    pd.testing.assert_frame_equal(actual, frame)
    assert list(actual.columns) == list(runner.FEATURES)
    assert {name: int(mask.sum()) for name, mask in masks.items()} == {"train": 2, "validation": 2, "development-check": 6}
    assert set(joined) == runner.local.MAPPING_NAMES


@pytest.mark.parametrize("name", ["row_indices", "labels", "days", "formats", "timestamps", "splits", "sender", "schema"])
def test_any_target_parity_drift_rejects_before_fit(name):
    _, cache, mapping, baseline, old_mapping = cached_literal()
    cache, mapping = deepcopy(cache), deepcopy(mapping)
    if name in {"row_indices", "labels", "days"}:
        mapping[name][0] += 1
    elif name == "formats":
        mapping[name][0] = "Wire"
    elif name == "timestamps":
        mapping[name][0] += np.timedelta64(1, "m")
    elif name == "splits":
        mapping[name][0] = "check"
    elif name == "sender":
        cache["numeric"][0, 0] += 1
    else:
        cache["numeric_names"][0] = "labels"
    with pytest.raises(ValueError, match="parity|schema"):
        runner.validate_context_cache(cache, mapping, baseline, old_mapping)


@pytest.mark.parametrize("mutation", ["bool", "nan", "empty", "reorder"])
def test_raw_schema_invalid_values_and_order(mutation):
    frame = literal_frame()
    if mutation == "bool":
        frame[frame.columns[0]] = True
    elif mutation == "nan":
        frame.iloc[0, 0] = np.nan
    elif mutation == "empty":
        frame.loc[0, "payment_currency"] = ""
    else:
        frame = frame[list(reversed(frame.columns))]
    with pytest.raises(ValueError):
        runner.validate_raw_frame(frame)


def admission_literal():
    pin = {"bytes": 1, "sha256": "a" * 64}
    return {
        "schema": "safeflow.aml-li-control40-admission.v1", "status": "CONTROL40_ADMITTED",
        "source": deepcopy(runner.local.SOURCE), "producer": deepcopy(runner.R4_PRODUCER),
        "native_compatible": False, "resource_policy": deepcopy(runner.RESOURCE_POLICY),
        "baseline_input_pins": deepcopy(runner.cap.INPUT_PINS),
        "census": {"status": "COMPLETE_MODEL_FREE_CENSUS", "complete": True, "exit_code": 0,
                   "qualifier_exit_code": 0, "full_primary_history_rows": 6923826, "target_rows": 1024925},
        "input_pins": {name: deepcopy(pin) for name in runner.CENSUS_FILES},
        "terminal_receipts": {name: deepcopy(pin) for name in ("exit", "qualifier")}, "audit_receipt_pin": pin,
        "admission_evidence": {
            "sender16_full_parity": {"status": "PASS", "rows": 1024925},
            "mapping_full_parity": {"status": "PASS", "rows": 1024925, "fields": ["days", "formats", "labels", "row_indices", "timestamps"]},
            "control40": {"status": "ADMITTED", "visibility": "PASS", "variation": "PASS",
                          "redundancy": "ASSESSED", "ordered_names": list(runner.FEATURES)},
        },
    }


def test_independent_control_admission_can_pass_with_constant_motif():
    admission = admission_literal()
    admission["motif_status"] = "STOP_CONSTANT_M3"
    assert runner.validate_admission(admission) == admission


@pytest.mark.parametrize("path", ["status", "producer", "source", "census", "input_pins", "terminal_receipts", "admission_evidence", "audit_receipt_pin", "resource_policy"])
def test_pending_or_malformed_admission_rejects(path):
    value = admission_literal()
    value[path] = None
    with pytest.raises(ValueError):
        runner.validate_admission(value)


def test_registration_sha_rejects_before_json_decoder(monkeypatch, tmp_path):
    path = tmp_path / "registration.json"
    path.write_bytes(b"not-json")
    monkeypatch.setattr(runner.json, "load", lambda *args: pytest.fail("decoder called"))
    with pytest.raises(ValueError, match="pin mismatch"):
        runner.check_registration(path, "missing", "missing", "0" * 64)


def test_pending_registration_blocks_factory_and_all_calls(monkeypatch, tmp_path):
    path = tmp_path / "registration.json"
    runner.atomic_json(path, runner.registration_fields({}), exclusive=True)
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", lambda **args: pytest.fail("model factory called"))
    monkeypatch.setattr(runner, "resource_boundary", lambda *args: None)
    with pytest.raises(ValueError, match="nonpending"):
        runner.run_registered(path, "missing", tmp_path / "output", tmp_path, runner.local.raw_pin(path)["sha256"])
    failed = json.loads((tmp_path / "output/FAILURE_RECEIPT.json").read_bytes())
    assert failed["fit_calls"] == failed["fit_completed_calls"] == 0
    assert all(slot["attempted"] == 0 for slot in failed["calls"].values())
    assert failed["complete"] is False


def test_nonaccepted_admission_sha_rejects_before_runtime_or_registration_write(monkeypatch, tmp_path):
    admission = tmp_path / "admission.json"
    runner.atomic_json(admission, admission_literal(), exclusive=True)
    monkeypatch.setattr(runner.hi, "runtime_manifest", lambda: pytest.fail("runtime entered before admission"))
    with pytest.raises(ValueError, match="externally accepted canonical"):
        runner.register(tmp_path / "registration.json", tmp_path / "evidence", "missing-source", "missing-baseline",
                        "missing-census", admission, runner.local.raw_pin(admission)["sha256"], "a" * 40)
    assert not (tmp_path / "registration.json").exists()
    assert not (tmp_path / "evidence").exists()


def test_train_only_encoder_tables_and_unknown_categories():
    frame = literal_frame()
    preprocessor, mask = runner.hi._preprocessor(frame, "hgb")
    preprocessor.fit_transform(frame.iloc[:1])
    assert mask == [False] * 38 + [True] * 2
    assert runner.validate_train_categories(preprocessor, frame.iloc[:1]) == [["USD"], ["ACH"]]
    transformed = preprocessor.transform(frame.iloc[1:])
    assert np.isnan(transformed[0, -1])
    with pytest.raises(ValueError, match="manual train"):
        runner.validate_train_categories(preprocessor, frame)


def test_whole_tie_null_and_independent_strict_outcome():
    assert runner.hi.select_operating_point([0, 1], [.5, .5], [6, 6], fpr_max=.005, precision_min=.5) is None
    mapping = {"labels": np.tile([0, 1], 3), "days": np.repeat([8, 9, 10], 2), "formats": np.array(["ACH"] * 6)}
    points = {"fpr_001": {"threshold": .5}, "strict": {"threshold": .5}}
    actual = runner.compare_context(mapping, np.tile([.1, .9], 3), points, np.full(6, .8), points)
    assert actual["context_strict_gate"] is True
    assert actual["operating_points"]["strict"]["daily"]["10"]["baseline16"]["fpr"] == 1
    null = runner.compare_context(mapping, np.tile([.1, .9], 3), {"fpr_001": None, "strict": None}, np.full(6, .8), points)
    assert null["context_strict_gate"] is False


def test_completed_fit_count_survives_postcall_resource_stop(monkeypatch, tmp_path):
    ledger = runner.new_ledger("test")
    checks = []

    def boundary(result):
        checks.append(1)
        if len(checks) == 2:
            raise RuntimeError("post-call resource stop")

    monkeypatch.setattr(runner, "resource_boundary", boundary)
    with pytest.raises(RuntimeError, match="post-call"):
        runner.measured(ledger, tmp_path / "checkpoint.json", "fit", lambda: "returned")
    saved = json.loads((tmp_path / "checkpoint.json").read_bytes())
    assert saved["fit_calls"] == saved["fit_completed_calls"] == 1


def test_exception_call_has_attempt_without_completion(monkeypatch, tmp_path):
    ledger = runner.new_ledger("test")
    monkeypatch.setattr(runner, "resource_boundary", lambda *args: None)

    def failed():
        raise RuntimeError("fit failed")

    with pytest.raises(RuntimeError, match="fit failed"):
        runner.measured(ledger, tmp_path / "checkpoint.json", "fit", failed)
    assert ledger["fit_calls"] == 1 and ledger["fit_completed_calls"] == 0


def test_unknown_peak_stops_honestly(monkeypatch):
    monkeypatch.setattr(runner.local, "record_process_peak", lambda result: result.update(peak_working_set_bytes=None))
    monkeypatch.setattr(runner, "available_memory", lambda: 8 * 1024**3)
    with pytest.raises(RuntimeError, match="unknown"):
        runner.resource_boundary({})


def test_uncertain_commit_keeps_success_bytes_and_authoritative_failure(monkeypatch, tmp_path):
    original = runner.atomic_json
    result = runner.new_ledger("test")
    result.update(complete=True, stage="COMPLETE")

    def broken(path, value, **kwargs):
        pin = original(path, value, **kwargs)
        if Path(path).name == "RESULT.json":
            raise OSError("late close/flush failure")
        return pin

    monkeypatch.setattr(runner, "atomic_json", broken)
    with pytest.raises(OSError) as error:
        runner.commit_success(tmp_path, result)
    preserved = (tmp_path / "RESULT.json").read_bytes()
    runner.failure(tmp_path, result, error.value)
    assert (tmp_path / "RESULT.json").read_bytes() == preserved
    assert json.loads((tmp_path / "FAILURE_RECEIPT.json").read_bytes())["status"] == "UNKNOWN_TERMINAL_COMMIT"
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(tmp_path, 0)


def terminal_literal():
    result = runner.new_ledger("safeflow.aml-li-context-result.v1")
    result.update(complete=True, stage="COMPLETE", status="MEASURED_DEVELOPMENT_RESULT",
                  source_sha256=runner.local.SOURCE["sha256"], target=runner.local.TARGET,
                  native_activation=False, payment_quality_improved=False,
                  final_source_producer_runtime_registration_check="PASS")
    result.update(peak_working_set_bytes=100, resource_observations=[{"peak_working_set_bytes": 100, "available_bytes": 8 * 1024**3}])
    for kind, count in runner.CALL_PLAN.items():
        result[kind + "_calls"] = result[kind + "_completed_calls"] = count
        result["calls"][kind].update(attempted=count, completed=count)
    return result


def test_confirmed_terminal_is_readback_bound_and_exclusive(tmp_path):
    result = terminal_literal()
    for name in runner.REQUIRED_OUTPUTS:
        (tmp_path / name).write_bytes(b"literal terminal artifact")
    result["output_pins"] = {p.name: runner.local.raw_pin(p) for p in tmp_path.iterdir()}
    runner.commit_success(tmp_path, result)
    assert runner.qualify_terminal(tmp_path, 0) == result
    with pytest.raises(ValueError, match="Actual successful"):
        runner.qualify_terminal(tmp_path, 2)
    with pytest.raises(FileExistsError):
        runner.commit_success(tmp_path, result)
    (tmp_path / "RESULT.json").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="pin mismatch"):
        runner.qualify_terminal(tmp_path, 0)


def test_terminal_without_required_outputs_cannot_claim_complete(tmp_path):
    runner.commit_success(tmp_path, terminal_literal())
    with pytest.raises(ValueError, match="required output"):
        runner.qualify_terminal(tmp_path, 0)


class LiteralModel:
    """Deterministic test double; never a trained estimator."""

    def __init__(self, **params):
        self.params = params
        self.classes_ = np.array([0, 1])

    def get_params(self):
        return self.params

    def fit(self, encoded, labels):
        return self

    def predict_proba(self, encoded):
        scores = np.asarray(encoded[:, 0], dtype=float)
        return np.c_[1 - scores, scores]


def reload_literal(tmp_path):
    frame, *_ = cached_literal()
    frame = frame.iloc[:2]
    preprocessor, mask = runner.hi._preprocessor(frame, "hgb")
    encoded = preprocessor.fit_transform(frame)
    model = LiteralModel(**runner.RECIPE, categorical_features=mask)
    artifact = {**runner.artifact_metadata("b" * 64), "model": model, "preprocessor": preprocessor}
    paths = {name: tmp_path / name for name in ("model", "sample", "raw_features")}
    with paths["model"].open("xb") as stream:
        joblib.dump(artifact, stream)
    runner.local.save_arrays(paths["sample"], encoded=encoded, expected=model.predict_proba(encoded)[:, 1])
    runner.atomic_json(paths["raw_features"], {"columns": list(frame), "data": frame.to_numpy().tolist()}, exclusive=True)
    return paths, {name: runner.local.raw_pin(path) for name, path in paths.items()}


def test_reload_raw_tamper_rejected_before_any_deserializer(monkeypatch, tmp_path):
    paths, pins = reload_literal(tmp_path)
    paths["raw_features"].write_bytes(b"tamper")
    monkeypatch.setattr(runner, "check_registration", lambda *args: (None, None, None, {}))
    monkeypatch.setattr(runner, "resource_boundary", lambda *args: None)
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: pytest.fail("NPZ decode called"))
    monkeypatch.setattr(runner.joblib, "load", lambda *args: pytest.fail("model decode called"))
    with pytest.raises(ValueError, match="pin mismatch"):
        runner.reload_check("registration", "source", "evidence", "b" * 64, **paths, receipt=tmp_path / "receipt.json", pins=pins)
    receipt = json.loads((tmp_path / "receipt.json").read_bytes())
    assert receipt["load_calls"] == receipt["raw_read_calls"] == receipt["predict_calls"] == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Actual Windows child required")
def test_actual_windows_child_raw_preprocessor_estimator_parity(tmp_path):
    paths, pins = reload_literal(tmp_path)
    receipt = tmp_path / "receipt.json"
    script = tmp_path / "literal_child.py"
    script.write_text(
        "import sys,json\n"
        f"sys.path.insert(0,{str(runner.ROOT)!r})\n"
        f"sys.path.insert(0,{str(Path(__file__).parent)!r})\n"
        "from test_aml_li_context_experiment import LiteralModel\n"
        "from scripts.phase4 import aml_li_context_experiment as runner\n"
        "runner.HistGradientBoostingClassifier=LiteralModel\n"
        "runner.check_registration=lambda *args: (None,None,None,{})  # admitted literal harness, no real source/runtime\n"
        f"runner.reload_check('literal','literal','literal',{'b' * 64!r},"
        f"{str(paths['model'])!r},{str(paths['sample'])!r},{str(paths['raw_features'])!r},{str(receipt)!r},{pins!r})\n",
        encoding="utf-8")
    child = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert child.returncode == 0, child.stderr
    candidate = {"reload": json.loads(receipt.read_bytes())}
    runner.require_child_reload(runner.new_ledger("test"), candidate, child, "b" * 64, pins, 2)
    assert candidate["reload"]["predict_completed_calls"] == 1
    assert candidate["reload"]["fit_calls"] == 0


def test_unknown_child_receipt_is_failure_not_zero_call_success():
    ledger = runner.new_ledger("test")
    candidate = {"reload": {"status": "PASS"}}
    pins = {name: {"bytes": 1, "sha256": "a" * 64} for name in ("model", "sample", "raw_features")}
    with pytest.raises(RuntimeError, match="unknown"):
        runner.require_child_reload(ledger, candidate, SimpleNamespace(returncode=0), "b" * 64, pins, 2)
    assert ledger["call_accounting_complete"] is False
    assert candidate["reload_child_accounting"] == "UNKNOWN_NO_VALID_RECEIPT"


def coordinator_literal(monkeypatch, tmp_path):
    frame, _, _, _, mapping = cached_literal()
    masks = {"train": mapping["days"] <= 5, "validation": (mapping["days"] >= 6) & (mapping["days"] <= 7),
             "development-check": mapping["days"] >= 8}
    selectors = {name: {"threshold": .5} for name in runner.local.SELECTORS}
    descriptor = {"selectors": selectors}
    registration = {**runner.registration_fields({}, {"bytes": 1, "sha256": "a" * 64}),
                    "producer_commit": "a" * 40}
    monkeypatch.setattr(runner, "check_registration", lambda *args: (registration, admission_literal(), {}, descriptor))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", LiteralModel)

    def dataset(root, registration, admission, published, descriptor, call):
        # External admitted dataset double; account each completed adapter call.
        for _ in range(7):
            call("buffer_read", lambda: None)
        for _ in range(7):
            call("load", lambda: None)
        return frame, mapping, masks, {"scores": {role: frame.iloc[:, 0].to_numpy()[mask] for role, mask in masks.items()},
                                      "reports": {}, "descriptor": descriptor}

    monkeypatch.setattr(runner, "materialize_dataset", dataset)

    def child(args, **kwargs):
        parsed = {args[i][2:].replace("-", "_"): args[i + 1] for i in range(6, len(args), 2)}
        paths = {name: parsed[name] for name in ("model", "sample", "raw_features")}
        pins = {name: {"bytes": int(parsed[name + "_bytes"]), "sha256": parsed[name + "_sha256"]} for name in paths}
        runner.reload_check("literal", "literal", "literal", "b" * 64,
                            **paths, receipt=parsed["receipt"], pins=pins)
        return SimpleNamespace(returncode=0, stdout="literal child double", stderr="")

    monkeypatch.setattr(runner.hi.subprocess, "run", child)
    return tmp_path / "out", masks


def test_one_arm_freeze_precedes_check_predict_with_exact_accounting(monkeypatch, tmp_path):
    out, masks = coordinator_literal(monkeypatch, tmp_path)
    original = LiteralModel.predict_proba
    checks = []

    def predict(self, encoded):
        if len(encoded) == int(masks["development-check"].sum()):
            freeze = json.loads((out / "VALIDATION_FREEZE.json").read_bytes())
            assert freeze["candidate"]["status"] == "VALIDATION_COMPLETE"
            assert freeze["candidate"]["reload"]["status"] == "PASS"
            assert freeze["predict_calls"] == 3
            checks.append(1)
        return original(self, encoded)

    monkeypatch.setattr(LiteralModel, "predict_proba", predict)
    result = runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    assert checks == [1]
    assert result["fit_calls"] == result["fit_completed_calls"] == 1
    assert result["primary_strict_gate"] is True
    assert result["baseline_model_load_calls"] == result["baseline_model_predict_calls"] == 0
    assert result["predict_calls"] == result["predict_completed_calls"] == 4
    assert runner.qualify_terminal(out, 0) == result


@pytest.mark.parametrize("stage", ["fit", "child", "freeze"])
def test_failed_training_reload_or_freeze_never_scores_check(monkeypatch, tmp_path, stage):
    out, masks = coordinator_literal(monkeypatch, tmp_path)
    original = LiteralModel.predict_proba

    def predict(self, encoded):
        assert len(encoded) != int(masks["development-check"].sum()), "check predict ran"
        return original(self, encoded)

    monkeypatch.setattr(LiteralModel, "predict_proba", predict)
    if stage == "fit":
        monkeypatch.setattr(LiteralModel, "fit", lambda *args: (_ for _ in ()).throw(RuntimeError("fit stopped")))
    elif stage == "child":
        monkeypatch.setattr(runner.hi.subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("child interrupted")))
    else:
        save = runner.atomic_json

        def fail_freeze(path, value, **kwargs):
            if Path(path).name == "VALIDATION_FREEZE.json":
                raise OSError("freeze failed")
            return save(path, value, **kwargs)

        monkeypatch.setattr(runner, "atomic_json", fail_freeze)
    with pytest.raises((RuntimeError, OSError)):
        runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    receipt = json.loads((out / "FAILURE_RECEIPT.json").read_bytes())
    assert receipt["complete"] is False
    assert not (out / f"{runner.KEY}-development-check.npz").exists()
    assert not (out / "RESULT.json").exists()
    if stage == "child":
        assert receipt["call_accounting_complete"] is False
        assert receipt["candidate"]["reload_call_outcome"] == "UNKNOWN"
    if stage == "fit":
        assert receipt["fit_calls"] == 1 and receipt["fit_completed_calls"] == 0


def read_handle(path):
    import ctypes
    from ctypes import wintypes
    create = ctypes.windll.kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = ctypes.windll.kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    handle = create(str(path), 0x80000000, 3, None, 3, 0x80, None)
    assert handle != ctypes.c_void_p(-1).value
    return lambda: close(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="Actual Windows sharing handle required")
def test_transient_windows_read_handle_retries_complete_checkpoint(tmp_path):
    path = tmp_path / "checkpoint.json"
    runner.atomic_json(path, {"value": "old"}, exclusive=True)
    close = read_handle(path)
    timer = threading.Timer(.035, close)
    timer.start()
    try:
        runner.atomic_json(path, {"value": "new"})
    finally:
        timer.join()
    assert json.loads(path.read_bytes()) == {"value": "new"}
    assert not path.with_name(path.name + ".next").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Actual Windows sharing handle required")
def test_persistent_windows_read_handle_preserves_old_next_and_failure(tmp_path):
    path = tmp_path / "CHECKPOINT.json"
    runner.atomic_json(path, {"value": "old"}, exclusive=True)
    close = read_handle(path)
    try:
        with pytest.raises(PermissionError) as caught:
            runner.atomic_json(path, {"value": "new"})
    finally:
        close()
    assert caught.value.errno == 13 and caught.value.winerror == 5
    assert json.loads(path.read_bytes()) == {"value": "old"}
    assert json.loads(path.with_name(path.name + ".next").read_bytes()) == {"value": "new"}
    result = runner.new_ledger("test")
    runner.failure(tmp_path, result, caught.value)
    assert json.loads((tmp_path / "FAILURE_RECEIPT.json").read_bytes())["complete"] is False
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(tmp_path, 0)


def test_nonwindows_permission_is_not_retried(monkeypatch, tmp_path):
    attempts = []

    def denied(*args):
        attempts.append(1)
        raise PermissionError(13, "different permission failure")

    monkeypatch.setattr(runner.os, "replace", denied)
    with pytest.raises(PermissionError):
        runner.atomic_json(tmp_path / "checkpoint.json", {"value": 1})
    assert attempts == [1]


def test_all_seven_npz_buffer_pins_precede_first_decoder(monkeypatch, tmp_path):
    paths = {"context_features": tmp_path / "CENSUS_INPUTS/features43.npz",
             "context_mapping": tmp_path / "CENSUS_INPUTS/raw-target-mapping.npz", **runner.cap.input_paths(tmp_path)}
    pins = {}
    for role, path in paths.items():
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"literal-not-npz")
        pins[role] = runner.local.raw_pin(path)
    admission = admission_literal()
    admission["input_pins"]["features"] = pins["context_features"]
    admission["input_pins"]["mapping"] = pins["context_mapping"]
    registration = {"baseline_inputs": {role: pins[role] for role in runner.cap.INPUT_FILES}}
    paths["development-check"].write_bytes(b"changed")
    monkeypatch.setattr(runner.shared, "load_arrays", lambda *args: pytest.fail("NPZ decoded before all admission"))
    with pytest.raises(ValueError, match="pin mismatch"):
        runner.materialize_dataset(tmp_path, registration, admission, {}, {}, lambda kind, fn, *args: fn(*args))


def test_verified_raw_reload_buffers_survive_later_path_mutation(monkeypatch, tmp_path):
    paths, pins = reload_literal(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: (None, None, None, {}))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", LiteralModel)
    original = runner.shared.load_verified
    seen = []

    def admitted(path, pin, decoder):
        value = original(path, pin, decoder)
        seen.append(1)
        if len(seen) == 3:
            for owned in paths.values():
                owned.write_bytes(b"path-mutated-after-admission")
        return value

    monkeypatch.setattr(runner.shared, "load_verified", admitted)
    result = runner.reload_check("literal", "literal", "literal", "b" * 64,
                                 **paths, receipt=tmp_path / "receipt.json", pins=pins)
    assert result["status"] == "PASS" and result["predict_completed_calls"] == 1


def test_known_baseline_model_pin_rejected_before_decoder(monkeypatch, tmp_path):
    paths, pins = reload_literal(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: (None, None, None, {"model_pin": pins["model"]}))
    monkeypatch.setattr(runner.joblib, "load", lambda *args: pytest.fail("baseline model decoded"))
    with pytest.raises(ValueError, match="never reach"):
        runner.reload_check("literal", "literal", "literal", "b" * 64,
                            **paths, receipt=tmp_path / "receipt.json", pins=pins)
    result = json.loads((tmp_path / "receipt.json").read_bytes())
    assert result["buffer_read_calls"] == result["load_calls"] == 0


def test_boolean_child_count_cannot_claim_known_success(monkeypatch, tmp_path):
    paths, pins = reload_literal(tmp_path)
    monkeypatch.setattr(runner, "check_registration", lambda *args: (None, None, None, {}))
    monkeypatch.setattr(runner, "HistGradientBoostingClassifier", LiteralModel)
    receipt = runner.reload_check("literal", "literal", "literal", "b" * 64,
                                  **paths, receipt=tmp_path / "receipt.json", pins=pins)
    receipt["predict_calls"] = True
    with pytest.raises(RuntimeError, match="unknown"):
        runner.require_child_reload(runner.new_ledger("test"), {"reload": receipt}, SimpleNamespace(returncode=0), "b" * 64, pins, 2)


def test_returned_child_log_failure_is_unknown_and_never_freezes(monkeypatch, tmp_path):
    out, masks = coordinator_literal(monkeypatch, tmp_path)
    original_predict, original_write = LiteralModel.predict_proba, Path.write_text
    predictions = []

    def predict(self, encoded):
        assert len(encoded) != int(masks["development-check"].sum()), "check predict ran"
        predictions.append(len(encoded))
        return original_predict(self, encoded)

    def write(path, *args, **kwargs):
        if path == out / "reload.stdout.log":
            raise OSError("returned child stdout write failed")
        return original_write(path, *args, **kwargs)

    monkeypatch.setattr(LiteralModel, "predict_proba", predict)
    monkeypatch.setattr(Path, "write_text", write)
    with pytest.raises(OSError, match="returned child stdout"):
        runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    child = json.loads((out / f"{runner.KEY}-reload-receipt.json").read_bytes())
    failed = json.loads((out / "FAILURE_RECEIPT.json").read_bytes())
    assert len(predictions) == 3 and child["status"] == "PASS" and child["predict_completed_calls"] == 1
    assert failed["predict_completed_calls"] == 2  # Recorded lower bound; child merge never confirmed.
    assert failed["call_accounting_complete"] is False
    assert failed["candidate"]["reload_call_outcome"] == "UNKNOWN"
    assert not (out / "VALIDATION_FREEZE.json").exists()
    assert not (out / f"{runner.KEY}-development-check.npz").exists()
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(out, 0)


def test_final_output_hashing_peak_stop_cannot_commit_success(monkeypatch, tmp_path):
    out, _ = coordinator_literal(monkeypatch, tmp_path)
    peak, limit = [100], runner.RESOURCE_POLICY["observed_process_peak_max_bytes"]
    original = runner.local.raw_pin

    def raw_pin(path):
        value = original(path)
        if Path(path).name == "FEATURE_PROVENANCE.json" and (out / f"{runner.KEY}-development-check.npz").exists():
            peak[0] = limit + 1  # Sticky lifetime peak, exposed during the final bulk output hash.
        return value

    monkeypatch.setattr(runner.local, "raw_pin", raw_pin)
    monkeypatch.setattr(runner.local, "record_process_peak", lambda result: result.update(peak_working_set_bytes=peak[0]))
    monkeypatch.setattr(runner, "available_memory", lambda: 8 * 1024**3)
    with pytest.raises(RuntimeError, match="resource boundary exceeded"):
        runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    failed = json.loads((out / "FAILURE_RECEIPT.json").read_bytes())
    assert failed["complete"] is False and failed["peak_working_set_bytes"] == limit + 1
    assert failed["resource_observations"][-1]["peak_working_set_bytes"] == limit + 1
    assert failed["fit_completed_calls"] == 1 and failed["predict_completed_calls"] == 4
    assert not (out / "RESULT.json").exists()
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(out, 0)


@pytest.mark.parametrize("name", ["CHECKPOINT.json", "RESULT.json", "COMPLETE_RECEIPT.json", "TERMINAL_RESOURCE_RECEIPT.json"])
def test_terminal_write_late_peak_preserves_result_but_rejects_success(monkeypatch, tmp_path, name):
    out, _ = coordinator_literal(monkeypatch, tmp_path)
    peak, limit, result_bytes = [100], runner.RESOURCE_POLICY["observed_process_peak_max_bytes"], []
    original = runner.atomic_json

    def write(path, value, **kwargs):
        pin = original(path, value, **kwargs)
        if Path(path).name == "RESULT.json":
            result_bytes.append(Path(path).read_bytes())
        if Path(path).name == name and (name != "CHECKPOINT.json" or value.get("complete") is True):
            peak[0] = limit + 1
        return pin

    monkeypatch.setattr(runner, "atomic_json", write)
    monkeypatch.setattr(runner.local, "record_process_peak", lambda result: result.update(peak_working_set_bytes=peak[0]))
    monkeypatch.setattr(runner, "available_memory", lambda: 8 * 1024**3)
    with pytest.raises(RuntimeError, match="resource boundary exceeded"):
        runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    failed = json.loads((out / "FAILURE_RECEIPT.json").read_bytes())
    if name == "CHECKPOINT.json":
        assert not (out / "RESULT.json").exists()
        assert failed["status"] == "FAILED_RETAINED_EVIDENCE"
    else:
        assert (out / "RESULT.json").read_bytes() == result_bytes[0]
        assert failed["status"] == "UNKNOWN_TERMINAL_COMMIT"
    assert failed["complete"] is False
    assert failed["peak_working_set_bytes"] == failed["resource_observations"][-1]["peak_working_set_bytes"] == limit + 1
    assert failed["fit_completed_calls"] == 1 and failed["predict_completed_calls"] == 4
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(out, 0)


@pytest.mark.parametrize("problem", ["unknown_peak", "available_floor"])
def test_terminal_unknown_or_available_stop_is_authoritative(monkeypatch, tmp_path, problem):
    out, _ = coordinator_literal(monkeypatch, tmp_path)
    late, original = [False], runner.atomic_json

    def write(path, value, **kwargs):
        pin = original(path, value, **kwargs)
        if Path(path).name == "COMPLETE_RECEIPT.json":
            late[0] = True
        return pin

    monkeypatch.setattr(runner, "atomic_json", write)
    monkeypatch.setattr(runner.local, "record_process_peak", lambda result: result.update(
        peak_working_set_bytes=None if late[0] and problem == "unknown_peak" else 100))
    monkeypatch.setattr(runner, "available_memory", lambda:
        runner.RESOURCE_POLICY["available_floor_bytes"] - 1 if late[0] and problem == "available_floor" else 8 * 1024**3)
    with pytest.raises(RuntimeError, match="unknown|boundary exceeded"):
        runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    failed = json.loads((out / "FAILURE_RECEIPT.json").read_bytes())
    assert failed["complete"] is False and (out / "COMPLETE_RECEIPT.json").exists()
    observation = failed["resource_observations"][-1]
    if problem == "unknown_peak":
        assert observation["peak_working_set_bytes"] is None
    else:
        assert observation["available_bytes"] < 1024**3
    with pytest.raises(ValueError, match="failure/unknown"):
        runner.qualify_terminal(out, 0)


def test_terminal_resource_receipt_records_late_bound_and_consumer_requires_binding(monkeypatch, tmp_path):
    out, _ = coordinator_literal(monkeypatch, tmp_path)
    peak, original = [100], runner.atomic_json

    def write(path, value, **kwargs):
        pin = original(path, value, **kwargs)
        if Path(path).name == "COMPLETE_RECEIPT.json":
            peak[0] = 200
        return pin

    monkeypatch.setattr(runner, "atomic_json", write)
    monkeypatch.setattr(runner.local, "record_process_peak", lambda result: result.update(peak_working_set_bytes=peak[0]))
    monkeypatch.setattr(runner, "available_memory", lambda: 8 * 1024**3)
    result = runner.run_registered("literal", "literal", out, tmp_path, "b" * 64)
    path = out / "TERMINAL_RESOURCE_RECEIPT.json"
    receipt = json.loads(path.read_bytes())
    assert result["peak_working_set_bytes"] == 100 and receipt["peak_working_set_bytes"] == 200
    assert receipt["resource_observations"][-1]["peak_working_set_bytes"] == 200
    assert runner.qualify_terminal(out, 0) == result
    receipt["complete_pin"]["sha256"] = "a" * 64
    path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="bound terminal resource"):
        runner.qualify_terminal(out, 0)
    path.rename(out / "withheld-resource-receipt.json")
    with pytest.raises(FileNotFoundError):
        runner.qualify_terminal(out, 0)


@pytest.mark.parametrize("removed", [1, 2, 3])
def test_terminal_resource_truncation_cannot_hide_higher_late_peak(monkeypatch, tmp_path, removed):
    result, peak, original = terminal_literal(), [100], runner.atomic_json
    for name in runner.REQUIRED_OUTPUTS:
        (tmp_path / name).write_bytes(b"literal terminal artifact")
    result["output_pins"] = {p.name: runner.local.raw_pin(p) for p in tmp_path.iterdir()}

    def write(path, value, **kwargs):
        pin = original(path, value, **kwargs)
        if Path(path).name == "COMPLETE_RECEIPT.json":
            peak[0] = 200
        return pin

    monkeypatch.setattr(runner, "atomic_json", write)
    monkeypatch.setattr(runner.local, "record_process_peak", lambda ledger: ledger.update(peak_working_set_bytes=peak[0]))
    monkeypatch.setattr(runner, "available_memory", lambda: 8 * 1024**3)
    runner.commit_success(tmp_path, result)
    assert runner.qualify_terminal(tmp_path, 0) == result
    path = tmp_path / "TERMINAL_RESOURCE_RECEIPT.json"
    receipt = json.loads(path.read_bytes())
    assert len(receipt["resource_observations"]) == len(result["resource_observations"]) + 3
    assert receipt["peak_working_set_bytes"] == 200 and result["peak_working_set_bytes"] == 100
    receipt["resource_observations"] = receipt["resource_observations"][:-removed]
    receipt["peak_working_set_bytes"] = receipt["resource_observations"][-1]["peak_working_set_bytes"]
    assert receipt["peak_working_set_bytes"] == 100  # Prefix/last-peak checks alone can hide the later 200.
    path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="bound terminal resource"):
        runner.qualify_terminal(tmp_path, 0)
