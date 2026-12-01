"""Single registered LI control40 contrast; import performs no learner calls."""

import argparse
import gc
import json
import os
import re
import sys
import time
from copy import deepcopy
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase4 import aml_li_capacity_experiment as cap  # noqa: E402
from scripts.phase4.aml_sender_flow import flow_feature_names  # noqa: E402

local, hi, shared = cap.local, cap.hi, cap.shared
C12 = (
    "r_visible_out_count_1440_log1p", "r_visible_out_unique_dest_1440_log1p",
    "r_visible_last_out_age_1440_log1p", "r_visible_paid_sum_current_ccy_1440_log1p",
    "r_visible_out_history_missing_1440", "r_visible_out_currency_history_missing_1440",
    "r_visible_out_sum_zero_1440", "sender_in_owned_source_count_1440_log1p",
    "sender_in_unique_owned_sources_1440_log1p", "r_external_partial_scope",
    "window_1440_complete", "structural_eligible",
)
M3 = ("motif_distinct_u_1440_log1p", "motif_latest_second_edge_age_1440_log1p", "motif_missing")
FEATURES = (*flow_feature_names("temporal"), *C12)
NUMERIC = tuple(name for name in FEATURES if name not in local.CATEGORIES)
EXPERIMENT, KEY = "AML-LICT01", "hgb-li-context40"
RECIPE = deepcopy(hi.RECIPES["hgb"])
PROTOCOL_FILE = "docs/phase4/AML_LI_CONTEXT_PROTOCOL.md"
ADMISSION_FILE = "docs/phase4/AML_LI_CONTEXT_ADMISSION.json"
ADMISSION_PIN = {"bytes": 4766, "sha256": "9c39a5de9fd4c95f2e5e990a9873ba3f3250327ad97357675f7992afe9902001"}
PIN_FILES = tuple(dict.fromkeys((*cap.PIN_FILES, PROTOCOL_FILE, ADMISSION_FILE,
    "scripts/phase4/aml_li_context_experiment.py", "tests/phase4/test_aml_li_context_experiment.py")))
CENSUS_FILES = {"features": "features43.npz", "mapping": "raw-target-mapping.npz",
                "census": "CENSUS.json", "contract": "CONTRACT.json", "result": "RESULT.json"}
R4_PRODUCER = {"bytes": 75795, "sha256": "249dbdd3ec60dd15fb42ecd0f9c3833278e09cc8ef260170275b4ff36e555704"}
RESOURCE_POLICY = {
    "mode": "COOPERATIVE_OPERATION_BOUNDARIES", "observed_process_peak_max_bytes": 12 * 1024**3,
    "available_floor_bytes": 1024**3, "scope": "PARENT_AND_CHILD_SEPARATE_LIFETIME_PEAKS",
    "continuous_watchdog": False, "os_hard_cap": False, "mid_call_interruption": False,
}
RESOURCE_FIELDS = ("peak_working_set_bytes", "peak_pagefile_usage_bytes", "peak_measurement_scope",
                   "peak_measurement_error", "resource_observations")
CALL_PLAN = {"fit": 1, "preprocess_fit": 1, "predict": 4, "transform": 3, "load": 10,
             "buffer_read": 11, "raw_read": 1, "reload_process": 1}
REQUIRED_OUTPUTS = {
    "row-mapping.npz", "features-volume40.npz", "FEATURE_PROVENANCE.json", "VALIDATION_FREEZE.json",
    f"{KEY}.joblib", *(f"{KEY}-{role}.npz" for role in ("train", "validation", "development-check")),
    *(f"{KEY}-reload-{suffix}" for suffix in ("sample.npz", "raw.json", "receipt.json")),
    "reload.stdout.log", "reload.stderr.log", "RELOAD_COORDINATOR_SCRATCH.json",
}


def require_pin(pin):
    if (not isinstance(pin, dict) or set(pin) != {"bytes", "sha256"}
            or type(pin["bytes"]) is not int or pin["bytes"] <= 0
            or not isinstance(pin["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", pin["sha256"])):
        raise ValueError("Exact nonpending raw byte pin required")
    return pin


def admitted_json(path, pin):
    return shared.load_verified(path, require_pin(pin), json.load)


def validate_admission(value):
    """Root's independent control admission, never inferred from motif support."""
    expected = {
        "schema": "safeflow.aml-li-control40-admission.v1", "status": "CONTROL40_ADMITTED",
        "source": local.SOURCE, "producer": R4_PRODUCER, "native_compatible": False,
        "resource_policy": RESOURCE_POLICY, "baseline_input_pins": cap.INPUT_PINS,
        "census": {"status": "COMPLETE_MODEL_FREE_CENSUS", "complete": True, "exit_code": 0,
                   "qualifier_exit_code": 0, "full_primary_history_rows": 6923826, "target_rows": 1024925},
    }
    if not isinstance(value, dict) or any(value.get(k) != v for k, v in expected.items()):
        raise ValueError("Separate accepted full-source control40 admission required")
    pins = value.get("input_pins", {})
    if not isinstance(pins, dict) or set(pins) != set(CENSUS_FILES):
        raise ValueError("Complete census input pins required")
    for pin in pins.values():
        require_pin(pin)
    receipts = value.get("terminal_receipts", {})
    if not isinstance(receipts, dict) or set(receipts) != {"exit", "qualifier"}:
        raise ValueError("Accepted actual terminal receipts required")
    for pin in receipts.values():
        require_pin(pin)
    evidence = value.get("admission_evidence", {})
    required = {
        "sender16_full_parity": {"status": "PASS", "rows": 1024925},
        "mapping_full_parity": {"status": "PASS", "rows": 1024925, "fields": sorted(local.MAPPING_NAMES)},
        "control40": {"status": "ADMITTED", "visibility": "PASS", "variation": "PASS",
                      "redundancy": "ASSESSED", "ordered_names": list(FEATURES)},
    }
    if not isinstance(evidence, dict) or any(evidence.get(k) != v for k, v in required.items()):
        raise ValueError("Independent control40 visibility/variation/parity qualification required")
    require_pin(value.get("audit_receipt_pin"))
    return value


def registration_fields(runtime, admission_pin=None):
    return {
        "schema": "safeflow.aml-li-context-registration.v1", "status": "REGISTERED", "experiment": EXPERIMENT,
        "target": local.TARGET, "source": deepcopy(local.SOURCE), "recipe": deepcopy(RECIPE),
        "selectors": deepcopy(local.SELECTORS), "split_support": deepcopy(local.SUPPORT),
        "check_daily": deepcopy(local.DAILY), "features": list(FEATURES), "candidate": KEY,
        "thread_cap": 4, "initial_model_fit_count": 1, "train_ap_role": "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION",
        "test_scope": local.SCOPE, "native_payment_compatible": False, "runtime": deepcopy(runtime),
        "source_parse_calls": 0, "source_projection_calls": 0, "resource_policy": deepcopy(RESOURCE_POLICY),
        "control40_admission_pin": deepcopy(admission_pin),
        "primary_gate": "INDEPENDENT_POOLED_AND_EACH_CHECK_DAY_RECALL_060_FPR_0005_PRECISION_050",
        "first_selector_role": "ACTUAL_CHECK_BURDENS_DIAGNOSTIC_NO_UTILITY_GATE",
    }


def atomic_json(path, value, *, exclusive=False):
    """Whole JSON; bounded Windows read-handle retry preserves old + next on failure."""
    path = Path(path)
    raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    target = path if exclusive else path.with_name(path.name + ".next")
    with target.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    if not exclusive:
        for attempt in range(5):
            try:
                os.replace(target, path)
                break
            except PermissionError as exc:
                if sys.platform != "win32" or exc.errno != 13 or getattr(exc, "winerror", None) != 5 or attempt == 4:
                    raise
                time.sleep((10, 20, 40, 80)[attempt] / 1000)
    if path.read_bytes() != raw:
        raise OSError("Written JSON readback differs")
    return local.raw_pin(path)


def commit_success(out, result):
    """Consumers require COMPLETE receipt and absence of FAILURE, even if RESULT exists."""
    resource_boundary(result)
    terminal = deepcopy(result)
    try:
        atomic_json(out / "CHECKPOINT.json", result)
        resource_boundary(terminal)
        pin = atomic_json(out / "RESULT.json", result, exclusive=True)
        resource_boundary(terminal)
        complete_pin = atomic_json(out / "COMPLETE_RECEIPT.json", {"status": "CONFIRMED", "result_pin": pin}, exclusive=True)
        resource_boundary(terminal)
        atomic_json(out / "TERMINAL_RESOURCE_RECEIPT.json", {
            "schema": "safeflow.aml-li-context-terminal-resource.v1", "status": "CONFIRMED",
            "result_pin": pin, "complete_pin": complete_pin, "resource_policy": RESOURCE_POLICY,
            "observation_scope": "AFTER_RESULT_AND_COMPLETE_WRITES_BEFORE_RESOURCE_RECEIPT_WRITE",
            "tail_check": "POST_RESOURCE_RECEIPT_CHECK_REQUIRED_FOR_ACTUAL_EXIT_ZERO",
            **{key: terminal[key] for key in RESOURCE_FIELDS if key in terminal},
        }, exclusive=True)
        # This final check is required for actual exit0. Its own observation is not claimed as persisted.
        resource_boundary(terminal)
    except BaseException:
        result.update({key: terminal[key] for key in RESOURCE_FIELDS if key in terminal})
        raise


def failure(out, result, exc):
    uncertain = (out / "RESULT.json").exists() or (out / "COMPLETE_RECEIPT.json").exists()
    result.update(status="UNKNOWN_TERMINAL_COMMIT" if uncertain else "FAILED_RETAINED_EVIDENCE", complete=False,
                  error=f"{type(exc).__name__}: {exc}")
    if result.get("candidate", {}).get("reload_child_accounting") in {
        "PARTIAL_INTERRUPTED_RECEIPT", "UNKNOWN_NO_VALID_RECEIPT",
    }:
        result["candidate"]["reload_call_outcome"] = "UNKNOWN"
    atomic_json(out / "FAILURE_RECEIPT.json", result, exclusive=True)


def qualify_terminal(out, producer_exit_code):
    out = Path(out)
    if type(producer_exit_code) is not int or producer_exit_code != 0:
        raise ValueError("Actual successful producer exit required for consumption")
    if (out / "FAILURE_RECEIPT.json").exists():
        raise ValueError("Authoritative failure/unknown receipt excludes admission")
    marker = json.loads((out / "COMPLETE_RECEIPT.json").read_bytes())
    result = admitted_json(out / "RESULT.json", marker.get("result_pin"))
    expected = {"schema": "safeflow.aml-li-context-result.v1", "experiment": EXPERIMENT,
                "status": "MEASURED_DEVELOPMENT_RESULT", "stage": "COMPLETE", "complete": True,
                "call_accounting_complete": True, "source_sha256": local.SOURCE["sha256"],
                "target": local.TARGET, "native_activation": False, "payment_quality_improved": False,
                "final_source_producer_runtime_registration_check": "PASS", "resource_policy": RESOURCE_POLICY,
                "source_parse_calls": 0, "source_projection_calls": 0,
                "baseline_model_load_calls": 0, "baseline_model_predict_calls": 0}
    if (marker.get("status") != "CONFIRMED" or any(result.get(k) != v for k, v in expected.items())
            or not completed_call_plan(result, CALL_PLAN) or not resource_receipt_valid(result)):
        raise ValueError("No confirmed complete terminal outcome")
    terminal = json.loads((out / "TERMINAL_RESOURCE_RECEIPT.json").read_bytes())
    terminal_expected = {"schema": "safeflow.aml-li-context-terminal-resource.v1", "status": "CONFIRMED",
                         "result_pin": marker["result_pin"], "complete_pin": local.raw_pin(out / "COMPLETE_RECEIPT.json"),
                         "resource_policy": RESOURCE_POLICY,
                         "observation_scope": "AFTER_RESULT_AND_COMPLETE_WRITES_BEFORE_RESOURCE_RECEIPT_WRITE",
                         "tail_check": "POST_RESOURCE_RECEIPT_CHECK_REQUIRED_FOR_ACTUAL_EXIT_ZERO"}
    if (any(terminal.get(k) != v for k, v in terminal_expected.items()) or not resource_receipt_valid(terminal)
            or terminal["resource_observations"][:len(result["resource_observations"])] != result["resource_observations"]
            or len(terminal["resource_observations"]) != len(result["resource_observations"]) + 3
            or terminal["peak_working_set_bytes"] != terminal["resource_observations"][-1]["peak_working_set_bytes"]
            or terminal["peak_working_set_bytes"] < result["peak_working_set_bytes"]):
        raise ValueError("No bound terminal resource receipt")
    output_pins = result.get("output_pins", {})
    if not isinstance(output_pins, dict) or not REQUIRED_OUTPUTS.issubset(output_pins):
        raise ValueError("Complete required output raw pin set missing")
    if local.raw_pin(out / "CHECKPOINT.json") != marker["result_pin"]:
        raise ValueError("Authoritative final checkpoint/result pin mismatch")
    for name, pin in output_pins.items():
        if Path(name).name != name or local.raw_pin(out / name) != pin:
            raise ValueError("Terminal output raw pin mismatch")
    return result


def new_ledger(schema):
    result = local.new_ledger(schema)
    result.update(experiment=EXPERIMENT, source_parse_calls=0, source_projection_calls=0,
                  baseline_model_predict_calls=0, complete=False, resource_policy=deepcopy(RESOURCE_POLICY))
    return result


def available_memory():
    if sys.platform != "win32":
        raise RuntimeError("Windows resource measurement required")
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD),
                    *[(name, ctypes.c_ulonglong) for name in
                      ("physical", "available", "pagefile", "available_pagefile", "virtual", "available_virtual", "extended")]]

    state = Memory()
    state.length = ctypes.sizeof(state)
    function = ctypes.windll.kernel32.GlobalMemoryStatusEx
    function.argtypes = [ctypes.POINTER(Memory)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(state)):
        raise OSError("GlobalMemoryStatusEx failed")
    return state.available


def resource_boundary(result):
    local.record_process_peak(result)
    peak = result.get("peak_working_set_bytes")
    available = available_memory()
    result.setdefault("resource_observations", []).append({"peak_working_set_bytes": peak, "available_bytes": available})
    if type(peak) is not int or peak <= 0:
        raise RuntimeError("Resource lifetime peak unknown; stop")
    if peak > RESOURCE_POLICY["observed_process_peak_max_bytes"] or available < RESOURCE_POLICY["available_floor_bytes"]:
        raise RuntimeError("Observed cooperative resource boundary exceeded; stop without truncation")


def resource_receipt_valid(result):
    observations = result.get("resource_observations", [])
    peak = result.get("peak_working_set_bytes")
    return (type(peak) is int and 0 < peak <= RESOURCE_POLICY["observed_process_peak_max_bytes"]
            and isinstance(observations, list) and bool(observations) and all(
                isinstance(v, dict) and type(v.get("available_bytes")) is int
                and v["available_bytes"] >= RESOURCE_POLICY["available_floor_bytes"]
                and type(v.get("peak_working_set_bytes")) is int
                and 0 < v["peak_working_set_bytes"] <= RESOURCE_POLICY["observed_process_peak_max_bytes"] for v in observations))


def completed_call_plan(result, plan):
    calls = result.get("calls", {})
    if not isinstance(calls, dict):
        return False
    for kind, expected in plan.items():
        slot = calls.get(kind, {})
        if not isinstance(slot, dict):
            return False
        values = [result.get(kind + "_calls"), result.get(kind + "_completed_calls"),
                  slot.get("attempted"), slot.get("completed")]
        wall = slot.get("wall_s")
        if (any(type(value) is not int or value != expected for value in values)
                or type(wall) not in (int, float) or not np.isfinite(wall) or wall < 0):
            return False
    return True


def measured(result, checkpoint, kind, function, *args):
    resource_boundary(result)

    def invoke():
        atomic_json(checkpoint, result)
        return function(*args)

    try:
        return hi.measured_call(result, kind, invoke)
    finally:
        atomic_json(checkpoint, result)
        resource_boundary(result)


def validate_raw_frame(frame):
    if not isinstance(frame, pd.DataFrame) or list(frame.columns) != list(FEATURES) or not len(frame):
        raise ValueError("Exact ordered control40 input required")
    for name in FEATURES:
        column = frame[name]
        if name in local.CATEGORIES:
            valid = column.map(lambda value: isinstance(value, str) and bool(value)).all()
        else:
            valid = (pd.api.types.is_numeric_dtype(column) and not pd.api.types.is_bool_dtype(column)
                     and np.isfinite(column.to_numpy()).all())
        if not valid:
            raise ValueError("Finite numeric/nonempty category control40 input required")
    return frame


def validate_context_cache(cache, mapping, baseline_cache, baseline_mapping):
    baseline, masks = cap.validate_cached_sender16(baseline_cache, baseline_mapping)
    count = len(baseline)
    all_names, all_numeric = [*FEATURES, *M3], [*NUMERIC, *M3]
    if (set(cache) != {"row_indices", "numeric", "numeric_names", "payment_currency", "payment_format", "feature_names"}
            or set(mapping) != {*local.MAPPING_NAMES, "splits"}
            or cache["feature_names"].tolist() != all_names or cache["numeric_names"].tolist() != all_numeric
            or cache["numeric"].shape != (count, 41) or cache["numeric"].dtype.kind not in "fiu"
            or not np.isfinite(cache["numeric"]).all()
            or not np.array_equal(cache["row_indices"], baseline_mapping["row_indices"])):
        raise ValueError("Complete ordered census43/raw mapping schema mismatch")
    for name in local.MAPPING_NAMES:
        if mapping[name].shape != (count,) or not np.array_equal(mapping[name], baseline_mapping[name]):
            raise ValueError("All-row mapping parity mismatch: " + name)
    splits = np.where(mapping["days"] <= 5, "train", np.where(mapping["days"] <= 7, "validation", "check"))
    if mapping["splits"].shape != (count,) or not np.array_equal(mapping["splits"], splits):
        raise ValueError("Exact day-derived all-row split parity mismatch")
    frame = pd.DataFrame(cache["numeric"][:, :38], columns=NUMERIC)
    for category in ("payment_currency", "payment_format"):
        if cache[category].shape != (count,):
            raise ValueError("All-row category shape mismatch")
        frame[category] = cache[category]
    frame = validate_raw_frame(frame[list(FEATURES)])
    for name in cap.feature_names("sender"):
        if not np.array_equal(frame[name].to_numpy(), baseline[name].to_numpy()):
            raise ValueError("All-row sender16 parity mismatch: " + name)
    return frame, {name: mapping[name] for name in local.MAPPING_NAMES}, masks


def validate_train_categories(preprocessor, train):
    learned = preprocessor.named_transformers_["categorical"].categories_
    expected = [np.unique(train[name].to_numpy()) for name in ("payment_currency", "payment_format")]
    if len(learned) != 2 or any(not np.array_equal(a, b) for a, b in zip(learned, expected, strict=True)):
        raise ValueError("Encoder category tables differ from exact manual train categories")
    return [values.tolist() for values in expected]


def input_paths(root):
    return {role: Path(root) / "CENSUS_INPUTS" / name for role, name in CENSUS_FILES.items()}


def check_registration(registration_path, source, evidence_root, registration_sha256):
    if not isinstance(registration_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", registration_sha256):
        raise ValueError("Externally supplied exact registration SHA256 required")
    raw = Path(registration_path).read_bytes()
    registration = admitted_json(registration_path, {"bytes": len(raw), "sha256": registration_sha256})
    admission_pin = require_pin(registration.get("control40_admission_pin"))
    if admission_pin != ADMISSION_PIN:
        raise ValueError("Exact externally accepted canonical control40 admission required")
    admitted_json(ROOT / ADMISSION_FILE, ADMISSION_PIN)
    admission = validate_admission(admitted_json(Path(evidence_root) / "C40_ADMISSION.json", admission_pin))
    imported = {"scripts/phase4/aml_li_capacity_experiment.py": cap.__file__,
                "scripts/phase4/aml_li_local_experiment.py": local.__file__,
                "scripts/phase4/aml_receiver_experiment.py": hi.__file__,
                "scripts/phase4/aml_sender_flow_experiment.py": shared.__file__,
                "scripts/phase4/aml_sender_flow.py": flow_feature_names.__code__.co_filename,
                "scripts/phase4/aml_prefix.py": cap.feature_names.__code__.co_filename}
    if any(Path(path).resolve() != (ROOT / name).resolve() for name, path in imported.items()):
        raise ValueError("Imported helper source tree mismatch")
    runtime = hi.runtime_manifest()
    summary = {k: v for k, v in runtime.items() if k != "files"}
    if any(registration.get(k) != v for k, v in registration_fields(summary, admission_pin).items()):
        raise ValueError("Registered control40 recipe/schema/runtime/resource contract mismatch")
    pins, provenance = registration.get("source_pins", {}), registration.get("git_source_provenance", {})
    if (set(pins) != set(PIN_FILES) or set(provenance) != set(PIN_FILES)
            or pins.get(ADMISSION_FILE) != ADMISSION_PIN["sha256"]
            or not re.fullmatch(r"[0-9a-f]{40}", registration.get("producer_commit", ""))):
        raise ValueError("Complete committed producer source pins required")
    for name, digest in pins.items():
        if (hi.file_sha(ROOT / name) != digest
                or hi.file_sha(Path(evidence_root) / "producer-snapshot" / name) != digest
                or provenance[name].get("executed_sha256") != digest):
            raise ValueError("Current/snapshot producer bytes mismatch")
    published, original, descriptor = cap.baseline_metadata(registration.get("baseline_inputs", {}), pins)
    if original["runtime"] != summary or registration.get("baseline") != descriptor:
        raise ValueError("Accepted LI01 baseline/runtime mismatch")
    if registration.get("census_inputs") != admission["input_pins"]:
        raise ValueError("Registered census buffers differ from independent admission")
    for role, path in input_paths(evidence_root).items():
        hi.validate_source_bytes(path, **{"sha256": admission["input_pins"][role]["sha256"],
                                        "size": admission["input_pins"][role]["bytes"]})
    contract = admitted_json(input_paths(evidence_root)["contract"], admission["input_pins"]["contract"])
    required_contract = {"B28": list(flow_feature_names("temporal")), "C12": list(C12), "M3": list(M3),
                         "volume40": list(FEATURES), "motif43": [*FEATURES, *M3],
                         "categories": ["payment_currency", "payment_format"], "window_minutes": 1440,
                         "current_minute_in_history": False,
                         "visibility": "edge.from_bank==bank(S) OR edge.to_bank==bank(S)"}
    if not isinstance(contract, dict) or any(contract.get(k) != v for k, v in required_contract.items()):
        raise ValueError("Accepted census scientific feature contract mismatch")
    census_result = admitted_json(input_paths(evidence_root)["result"], admission["input_pins"]["result"])
    if census_result.get("status") != "COMPLETE_MODEL_FREE_CENSUS" or census_result.get("complete") is not True:
        raise ValueError("Complete qualified source census required")
    for role, path in cap.input_paths(evidence_root).items():
        hi.validate_source_bytes(path, sha256=cap.INPUT_PINS[role]["sha256"], size=cap.INPUT_PINS[role]["bytes"])
    manifest = {"schema": "safeflow.aml-li-context-snapshot.v1", "source_pins": pins,
                "baseline_inputs": cap.INPUT_PINS, "census_inputs": admission["input_pins"],
                "control40_admission_pin": admission_pin}
    if admitted_json(Path(evidence_root) / "SNAPSHOT_MANIFEST.json", registration["snapshot_manifest_pin"]) != manifest:
        raise ValueError("Complete registered snapshot manifest mismatch")
    if admitted_json(Path(evidence_root) / "RUNTIME_MANIFEST.json", registration["runtime_manifest_pin"]) != runtime:
        raise ValueError("Full runtime snapshot mismatch")
    hi.validate_source_bytes(source, sha256=local.SOURCE["sha256"], size=local.SOURCE["bytes"])
    return registration, admission, published, descriptor


def register(output, evidence_root, source, baseline_dir, census_dir, admission_path, admission_sha256, producer_commit):
    output, root = Path(output), Path(evidence_root)
    if output.exists() or root.exists():
        raise FileExistsError("Fresh exclusive registration/evidence paths required")
    admission_raw = Path(admission_path).read_bytes()
    admission_pin = require_pin({"bytes": len(admission_raw), "sha256": admission_sha256})
    if admission_pin != ADMISSION_PIN:
        raise ValueError("Exact externally accepted canonical control40 admission required")
    admitted_json(ROOT / ADMISSION_FILE, ADMISSION_PIN)
    admission = validate_admission(admitted_json(admission_path, admission_pin))
    pins = {name: hi.file_sha(ROOT / name) for name in PIN_FILES}
    provenance = shared.verify_producer_source(producer_commit, pins)
    _, original, descriptor = cap.baseline_metadata(cap.INPUT_PINS, pins)
    runtime = hi.runtime_manifest()
    summary = {k: v for k, v in runtime.items() if k != "files"}
    if original["runtime"] != summary:
        raise ValueError("Unchanged LI01 runtime required")
    hi.validate_source_bytes(source, sha256=local.SOURCE["sha256"], size=local.SOURCE["bytes"])
    root.mkdir(parents=True, exist_ok=False)
    receipt = new_ledger("safeflow.aml-li-context-registration-receipt.v1")
    try:
        for directory in ("BASELINE_INPUTS", "CENSUS_INPUTS", "producer-snapshot"):
            (root / directory).mkdir()
        shared._copy_exact(admission_path, root / "C40_ADMISSION.json", admission_pin)
        for role, name in cap.INPUT_FILES.items():
            shared._copy_exact(Path(baseline_dir) / name, cap.input_paths(root)[role], cap.INPUT_PINS[role])
        for role, name in CENSUS_FILES.items():
            shared._copy_exact(Path(census_dir) / name, input_paths(root)[role], admission["input_pins"][role])
        for name, digest in pins.items():
            destination = root / "producer-snapshot" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shared._copy_exact(ROOT / name, destination, {"bytes": (ROOT / name).stat().st_size, "sha256": digest})
        runtime_pin = atomic_json(root / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
        manifest_pin = atomic_json(root / "SNAPSHOT_MANIFEST.json", {
            "schema": "safeflow.aml-li-context-snapshot.v1", "source_pins": pins,
            "baseline_inputs": cap.INPUT_PINS, "census_inputs": admission["input_pins"],
            "control40_admission_pin": admission_pin,
        }, exclusive=True)
        registration = {**registration_fields(summary, admission_pin), "producer_commit": producer_commit,
                        "source_pins": pins, "git_source_provenance": provenance, "baseline": descriptor,
                        "baseline_inputs": cap.INPUT_PINS, "census_inputs": admission["input_pins"],
                        "snapshot_manifest_pin": manifest_pin, "runtime_manifest_pin": runtime_pin}
        pin = atomic_json(output, registration, exclusive=True)
        check_registration(output, source, root, pin["sha256"])
        receipt.update(status="REGISTERED", registration_pin=pin)
        atomic_json(root / "REGISTRATION_RECEIPT.json", receipt, exclusive=True)
        return registration
    except BaseException as exc:
        receipt.update(status="FAILED_RETAINED_EVIDENCE", error=f"{type(exc).__name__}: {exc}")
        atomic_json(root / "REGISTRATION_FAILURE.json", receipt, exclusive=True)
        raise


def materialize_dataset(root, registration, admission, published, descriptor, call):
    paths = {"context_features": input_paths(root)["features"], "context_mapping": input_paths(root)["mapping"],
             **cap.input_paths(root)}
    pins = {"context_features": admission["input_pins"]["features"], "context_mapping": admission["input_pins"]["mapping"],
            **registration["baseline_inputs"]}
    # All seven raw buffers are admitted before the first NPZ decoder.
    buffers = {role: call("buffer_read", shared.load_verified, path, require_pin(pins[role]), lambda stream: stream)
               for role, path in paths.items()}
    arrays = {role: call("load", shared.load_arrays, buffer) for role, buffer in buffers.items()}
    features, mapping, masks = validate_context_cache(arrays["context_features"], arrays["context_mapping"],
                                                     arrays["features"], arrays["mapping"])
    cap.validate_cached_census(mapping)
    if len(features) != 1024925:
        raise ValueError("Full admitted target row count required")
    baseline = cap.qualify_saved_scores(mapping, masks, {role: arrays[role] for role in masks}, published,
                                       descriptor["selectors"])
    baseline["descriptor"] = descriptor
    return features, mapping, masks, baseline


def artifact_metadata(registration_sha256):
    return {"schema": "safeflow.external-aml-artifact.v1", "experiment": EXPERIMENT, "candidate": KEY,
            "family": "hgb", "view": "volume40", "target": local.TARGET, "feature_names": list(FEATURES),
            "registration_sha256": registration_sha256, "source_sha256": local.SOURCE["sha256"],
            "native_payment_compatible": False, "model_class": "HistGradientBoostingClassifier",
            "recipe": deepcopy(RECIPE), "classes": [0, 1]}


def validate_artifact(artifact, registration_sha256):
    if (not isinstance(artifact, dict)
            or any(artifact.get(k) != v for k, v in artifact_metadata(registration_sha256).items())):
        raise ValueError("New control40 artifact identity/schema/recipe mismatch")
    model = artifact.get("model")
    if (not isinstance(model, HistGradientBoostingClassifier)
            or not np.array_equal(getattr(model, "classes_", None), [0, 1])
            or any(model.get_params().get(k) != v for k, v in RECIPE.items())
            or not np.array_equal(model.get_params().get("categorical_features"), [False] * 38 + [True] * 2)
            or not callable(getattr(artifact.get("preprocessor"), "transform", None))):
        raise ValueError("New control40 estimator/ordered categorical mask mismatch")


def compare_context(mapping, scores, selectors, baseline_scores, baseline_selectors):
    names = {"capacity640": "context40", "baseline160": "baseline16", "capacity_ap": "context_ap",
             "capacity_strict_gate": "context_strict_gate", "capacity_threshold": "context_threshold"}

    def rename(value):
        return {names.get(k, k): rename(v) for k, v in value.items()} if isinstance(value, dict) else value

    return rename(cap.compare_capacity(mapping, scores, selectors, baseline_scores, baseline_selectors))


def reload_check(registration_path, source, evidence_root, registration_sha256, model, sample, raw_features, receipt, pins):
    result = new_ledger("safeflow.aml-li-context-reload.v1")
    result.update(new_process=True, stage="ADMISSION", registration_sha256=registration_sha256,
                  source_sha256=local.SOURCE["sha256"], target=local.TARGET)
    receipt = Path(receipt)
    atomic_json(receipt, result, exclusive=True)

    def call(kind, function, *args):
        return measured(result, receipt, kind, function, *args)

    try:
        _, _, _, baseline = check_registration(registration_path, source, evidence_root, registration_sha256)
        paths = {"model": model, "sample": sample, "raw_features": raw_features}
        if set(pins) != set(paths):
            raise ValueError("Exact model/sample/raw buffer pins required")
        if pins["model"] == baseline.get("model_pin"):
            raise ValueError("Baseline model bytes must never reach a decoder")
        buffers = {role: call("buffer_read", shared.load_verified, path, require_pin(pins[role]), lambda stream: stream)
                   for role, path in paths.items()}
        raw = call("raw_read", json.load, buffers["raw_features"])
        if not isinstance(raw, dict) or set(raw) != {"columns", "data"} or raw["columns"] != list(FEATURES):
            raise ValueError("Exact ordered control40 raw reload schema required")
        features = validate_raw_frame(pd.DataFrame(raw["data"], columns=raw["columns"]))
        arrays = call("load", shared.load_arrays, buffers["sample"])
        if (set(arrays) != {"encoded", "expected"} or arrays["encoded"].shape != (len(features), 40)
                or arrays["encoded"].dtype.kind not in "fiu" or np.isinf(arrays["encoded"]).any()
                or arrays["expected"].shape != (len(features),) or not np.isfinite(arrays["expected"]).all()
                or ((arrays["expected"] < 0) | (arrays["expected"] > 1)).any()):
            raise ValueError("Reload encoded/probability shape mismatch")
        artifact = call("load", joblib.load, buffers["model"])
        validate_artifact(artifact, registration_sha256)
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features)
            np.testing.assert_array_equal(encoded, arrays["encoded"])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
            np.testing.assert_array_equal(scores, arrays["expected"])
        result.update(status="PASS", stage="COMPLETE", rows=len(scores), model_sha256=pins["model"]["sha256"],
                      sample_sha256=pins["sample"]["sha256"], raw_features_sha256=pins["raw_features"]["sha256"],
                      preprocessor_and_estimator_parity=True, whole_packet_admission="PASS", complete=True)
        resource_boundary(result)
        atomic_json(receipt, result)
        return result
    except BaseException as exc:
        result.update(status="FAILED", complete=False, error=f"{type(exc).__name__}: {exc}")
        atomic_json(receipt, result)
        raise


def require_child_reload(result, candidate, child, registration_sha256, pins, rows):
    receipt = candidate.get("reload", {})
    if not isinstance(receipt, dict):
        receipt = {}
    expected = {"schema": "safeflow.aml-li-context-reload.v1", "experiment": EXPERIMENT, "status": "PASS",
                "new_process": True, "registration_sha256": registration_sha256, "rows": rows,
                "stage": "COMPLETE", "complete": True, "call_accounting_complete": True,
                "source_sha256": local.SOURCE["sha256"], "target": local.TARGET,
                "preprocessor_and_estimator_parity": True, "whole_packet_admission": "PASS",
                "baseline_model_load_calls": 0, "baseline_model_predict_calls": 0,
                "source_parse_calls": 0, "source_projection_calls": 0, "resource_policy": RESOURCE_POLICY,
                **{name + "_sha256": pin["sha256"] for name, pin in pins.items()}}
    counts = {"fit": 0, "preprocess_fit": 0, "predict": 1, "transform": 1,
              "load": 2, "buffer_read": 3, "raw_read": 1, "reload_process": 0}
    valid = all(receipt.get(k) == v for k, v in expected.items()) and completed_call_plan(receipt, counts)
    valid = valid and resource_receipt_valid(receipt)
    if not valid:
        result["call_accounting_complete"] = False
        candidate["reload_child_accounting"] = "UNKNOWN_NO_VALID_RECEIPT"
    if child.returncode != 0 or not valid or not result["call_accounting_complete"]:
        raise RuntimeError("Control40 Windows raw reload failed or unknown; retained evidence")


def run_registered(registration_path, source, output, evidence_root, registration_sha256):
    started, cpu_started = time.perf_counter(), time.process_time()
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    result = new_ledger("safeflow.aml-li-context-result.v1")
    result.update(stage="ADMISSION", registration_sha256=registration_sha256, source_sha256=local.SOURCE["sha256"],
                  target=local.TARGET, test_scope=local.SCOPE, native_activation=False, payment_quality_improved=False)
    checkpoint = out / "CHECKPOINT.json"

    def call(kind, function, *args):
        return measured(result, checkpoint, kind, function, *args)

    try:
        atomic_json(checkpoint, result, exclusive=True)
        resource_boundary(result)
        registration, admission, published, descriptor = check_registration(
            registration_path, source, evidence_root, registration_sha256)
        result.update(producer_commit=registration["producer_commit"], control40_admission_pin=registration["control40_admission_pin"])
        features, mapping, masks, baseline = materialize_dataset(
            evidence_root, registration, admission, published, descriptor, call)
        local.save_arrays(out / "row-mapping.npz", **mapping)
        local.save_arrays(out / "features-volume40.npz", row_indices=mapping["row_indices"],
                          numeric=features[list(NUMERIC)].to_numpy(), numeric_names=np.asarray(NUMERIC),
                          payment_currency=features.payment_currency.to_numpy(dtype=str),
                          payment_format=features.payment_format.to_numpy(dtype=str))
        atomic_json(out / "FEATURE_PROVENANCE.json", {
            "source": local.SOURCE, "control40_admission_pin": registration["control40_admission_pin"],
            "census_inputs": admission["input_pins"], "baseline_inputs": cap.INPUT_PINS,
            "feature_names": list(FEATURES), "labels_excluded_from_inputs": True,
            "sender16_and_mapping_all_target_parity": "PASS", "target_rows": len(features),
            "native_payment_compatible": False,
        }, exclusive=True)
        result["baseline"] = {"descriptor": descriptor, **baseline["reports"]}
        candidate = {"key": KEY, "family": "hgb", "view": "volume40", "features": list(FEATURES),
                     "recipe": RECIPE, "status": "PREPARING", "train_ap_role": registration["train_ap_role"]}
        result.update(candidate=candidate, stage="FITTING_TRAIN_ONLY")
        resource_boundary(result)
        preprocessor, categorical = hi._preprocessor(features, "hgb")
        model = HistGradientBoostingClassifier(**RECIPE, categorical_features=categorical)
        with threadpool_limits(limits=4):
            train = call("preprocess_fit", preprocessor.fit_transform, features.loc[masks["train"]])
            candidate["train_categories"] = validate_train_categories(preprocessor, features.loc[masks["train"]])
            call("fit", model.fit, train, mapping["labels"][masks["train"]])
            train_scores = call("predict", shared.probability_scores, model, train)
            local.save_arrays(out / f"{KEY}-train.npz", scores=train_scores)
            del train
            validation = call("transform", preprocessor.transform, features.loc[masks["validation"]])
            validation_scores = call("predict", shared.probability_scores, model, validation)
        selectors = {name: hi.select_operating_point(mapping["labels"][masks["validation"]], validation_scores,
                     mapping["days"][masks["validation"]], **params) for name, params in local.SELECTORS.items()}
        artifact = {**artifact_metadata(registration_sha256), "model": model, "preprocessor": preprocessor}
        validate_artifact(artifact, registration_sha256)
        model_path = out / f"{KEY}.joblib"
        with model_path.open("xb") as stream:
            joblib.dump(artifact, stream, compress=1)
        local.save_arrays(out / f"{KEY}-validation.npz", scores=validation_scores)
        candidate.update(model_pin=local.raw_pin(model_path), selectors=selectors,
                         train=local.full_report(mapping, masks["train"], train_scores, selectors),
                         validation=local.full_report(mapping, masks["validation"], validation_scores, selectors))
        candidate["train_ap"] = candidate["train"]["ap"]
        result["comparisons"] = {role: compare_context({name: values[masks[role]] for name, values in mapping.items()},
            scores, selectors, baseline["scores"][role], descriptor["selectors"])
            for role, scores in (("train", train_scores), ("validation", validation_scores))}
        # Stable prefix, never label-dependent reload sample selection.
        sample_ids = np.arange(min(64, len(validation)))
        sample, raw, receipt = (out / f"{KEY}-reload-{suffix}" for suffix in ("sample.npz", "raw.json", "receipt.json"))
        local.save_arrays(sample, encoded=validation[sample_ids], expected=validation_scores[sample_ids])
        raw_frame = features.loc[masks["validation"]].iloc[sample_ids]
        atomic_json(raw, {"columns": list(FEATURES), "data": raw_frame.to_numpy().tolist()}, exclusive=True)
        pins = {"model": candidate["model_pin"], "sample": local.raw_pin(sample), "raw_features": local.raw_pin(raw)}
        args = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "reload-check",
                "--registration", str(Path(registration_path).resolve()), "--source", str(Path(source).resolve()),
                "--evidence-root", str(Path(evidence_root).resolve()), "--registration-sha256", registration_sha256,
                "--receipt", str(receipt.resolve())]
        for name, path in (("model", model_path), ("sample", sample), ("raw-features", raw)):
            pin = pins[name.replace("-", "_")]
            args.extend(["--" + name, str(path.resolve()), "--" + name + "-sha256", pin["sha256"],
                         "--" + name + "-bytes", str(pin["bytes"])])
        result["stage"] = "RELOADING_RAW_VALIDATION_SAMPLE"
        resource_boundary(result)
        try:
            child = hi.run_reload_process(result, candidate, args, receipt, out / "reload.stdout.log",
                                          out / "reload.stderr.log", out / "RELOAD_COORDINATOR_SCRATCH.json")
        except BaseException as exc:
            # The immutable coordinator may fail before reading/merging a returned child's receipt.
            result["call_accounting_complete"] = False
            candidate.update(reload_child_accounting="UNKNOWN_COORDINATOR_FAILURE", reload_call_outcome="UNKNOWN",
                             reload_coordinator_error=f"{type(exc).__name__}: {exc}")
            raise
        atomic_json(checkpoint, result)
        resource_boundary(result)
        require_child_reload(result, candidate, child, registration_sha256, pins, len(sample_ids))
        del artifact, model, preprocessor, validation, raw_frame
        gc.collect()
        candidate["status"] = "VALIDATION_COMPLETE"
        result.update(status="VALIDATION_FROZEN_BEFORE_TEST", stage="VALIDATION_FROZEN_BEFORE_TEST")
        freeze = out / "VALIDATION_FREEZE.json"
        freeze_pin = atomic_json(freeze, result, exclusive=True)
        result["validation_freeze_pin"] = freeze_pin
        check_registration(registration_path, source, evidence_root, registration_sha256)
        result["stage"] = "SCORING_VIEWED_DEVELOPMENT_CHECK"
        buffer = call("buffer_read", shared.load_verified, model_path, candidate["model_pin"], lambda stream: stream)
        artifact = call("load", joblib.load, buffer)
        validate_artifact(artifact, registration_sha256)
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features.loc[masks["development-check"]])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
        local.save_arrays(out / f"{KEY}-development-check.npz", scores=scores)
        candidate["development-check"] = local.full_report(mapping, masks["development-check"], scores, selectors)
        result["comparisons"]["development-check"] = compare_context(
            {name: values[masks["development-check"]] for name, values in mapping.items()}, scores, selectors,
            baseline["scores"]["development-check"], descriptor["selectors"])
        del artifact, buffer, encoded, features
        gc.collect()
        check_registration(registration_path, source, evidence_root, registration_sha256)
        if local.raw_pin(freeze) != freeze_pin or local.raw_pin(model_path) != candidate["model_pin"]:
            raise ValueError("Frozen validation/model bytes changed")
        if (not result["call_accounting_complete"] or not completed_call_plan(result, CALL_PLAN)
            or any(result.get(k) != 0 for k in
            ("baseline_model_load_calls", "baseline_model_predict_calls", "source_parse_calls", "source_projection_calls"))):
            raise RuntimeError("Exact completed one-fit packet call ledger required")
        resource_boundary(result)
        candidate["status"] = "MEASURED_VIEWED_DEVELOPMENT_CHECK"
        result.update(status="MEASURED_DEVELOPMENT_RESULT", stage="COMPLETE", complete=True,
                      final_source_producer_runtime_registration_check="PASS",
                      primary_strict_gate=result["comparisons"]["development-check"]["context_strict_gate"],
                      elapsed_wall_s=time.perf_counter() - started, parent_cpu_s=time.process_time() - cpu_started)
        result["output_pins"] = {path.name: local.raw_pin(path) for path in out.iterdir()
                                 if path.name not in {"CHECKPOINT.json", "RESULT.json", "COMPLETE_RECEIPT.json"}}
        resource_boundary(result)
        commit_success(out, result)
        return result
    except BaseException as exc:
        result.update(elapsed_wall_s=time.perf_counter() - started, parent_cpu_s=time.process_time() - cpu_started)
        failure(out, result, exc)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    register_parser = sub.add_parser("register")
    for name in ("output", "evidence-root", "source", "baseline-dir", "census-dir", "admission-path", "admission-sha256", "producer-commit"):
        register_parser.add_argument("--" + name, required=True)
    run = sub.add_parser("run")
    reload = sub.add_parser("reload-check")
    for command in (run, reload):
        for name in ("registration", "source", "evidence-root", "registration-sha256"):
            command.add_argument("--" + name, required=True)
    run.add_argument("--output", required=True)
    for name in ("model", "sample", "raw-features"):
        reload.add_argument("--" + name, required=True)
        reload.add_argument("--" + name + "-sha256", required=True)
        reload.add_argument("--" + name + "-bytes", required=True, type=int)
    reload.add_argument("--receipt", required=True)
    qualifier = sub.add_parser("qualify-terminal")
    qualifier.add_argument("--output", required=True)
    qualifier.add_argument("--producer-exit-code", required=True, type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "register":
            register(args.output, args.evidence_root, args.source, args.baseline_dir, args.census_dir,
                     args.admission_path, args.admission_sha256, args.producer_commit)
        elif args.command == "run":
            run_registered(args.registration, args.source, args.output, args.evidence_root, args.registration_sha256)
        elif args.command == "reload-check":
            pins = {name: {"sha256": getattr(args, name + "_sha256"), "bytes": getattr(args, name + "_bytes")}
                    for name in ("model", "sample", "raw_features")}
            reload_check(args.registration, args.source, args.evidence_root, args.registration_sha256,
                         args.model, args.sample, args.raw_features, args.receipt, pins)
        else:
            qualify_terminal(args.output, args.producer_exit_code)
        return 0
    except Exception as exc:
        try:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        except OSError:
            pass
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
