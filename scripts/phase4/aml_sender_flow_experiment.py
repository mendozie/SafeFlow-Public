"""Registered HI sender-flow contrast; importing performs no learner calls."""

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase4 import aml_receiver_experiment as hi  # noqa: E402
from scripts.phase4.aml_prefix import feature_names  # noqa: E402
from scripts.phase4.aml_sender_flow import (  # noqa: E402
    flow_feature_names,
    load_flow_transactions,
    project_sender_flow,
    select_sender_flow,
)

HI_RESULT_SHA = "ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695"
HI_REGISTRATION_SHA = "af27676c89731379992f76b29b7b971fa81e399c5add0b71a96ac19dda6eded2"
BASELINE_INPUT_ORIGIN_FILE = "docs/phase4/AML_CURRENCY_ABLATION_REGISTRATION.json"
BASELINE_INPUT_ORIGIN_SHA = "33a9ca3923621d270c0dde87418c6eac23170178c164ef8b1eb6417e0e3433ad"
TARGET = "synthetic laundering among primary ACH/Wire"
TEST_SCOPE = "HI previously viewed development diagnostic; no protected final or LI evaluation"
CANDIDATES = {"amount": "hgb-sender-flow-amount", "temporal": "hgb-sender-flow-temporal"}
SELECTORS = {"fpr_001": {"fpr_max": 0.001, "precision_min": 0.0}, "strict": {"fpr_max": 0.005, "precision_min": 0.5}}
CALL_KINDS = ("preprocess_fit", "fit", "load", "raw_read", "transform", "predict", "reload_process")
PIN_FILES = (
    *hi.PIN_FILES,
    "scripts/phase4/aml_sender_flow.py",
    "tests/phase4/test_aml_sender_flow.py",
    "docs/phase4/AML_SENDER_FLOW_PROTOCOL.md",
    "scripts/phase4/aml_sender_flow_experiment.py",
    "tests/phase4/test_aml_sender_flow_experiment.py",
    "docs/phase4/AML_RECEIVER_PREFIX_RESULT.json",
    "docs/phase4/AML_RECEIVER_PREFIX_REGISTRATION.json",
    BASELINE_INPUT_ORIGIN_FILE,
)
INPUT_FILES = {
    "original_registration": "AML_RECEIVER_PREFIX_REGISTRATION.json",
    "original_result": "RESULT.json",
    "original_freeze": "VALIDATION_FREEZE.json",
    "feature_cache": "features-bank_local.joblib",
    "row_mapping": "row-mapping.npz",
    "baseline_model": "hgb-sender.joblib",
    "baseline_validation_scores": "hgb-sender-validation.npz",
    "baseline_test_scores": "hgb-sender-development-test.npz",
    "baseline_raw_sample": "hgb-sender-reload-raw.json",
}


def local_date():
    return datetime.now().astimezone().strftime("%d-%m-%Y")


def new_ledger(schema):
    value = {"schema": schema, "date": local_date(), "status": "RUNNING", "call_accounting_complete": True}
    value["load_semantics"] = (
        "Serialized cache/joblib/NPZ reads; child raw JSON is raw_read; guard metadata parsing is separate"
    )
    value["baseline_model_load_calls"] = 0
    for kind in CALL_KINDS:
        value.setdefault("calls", {})[kind] = {"attempted": 0, "completed": 0, "wall_s": 0.0}
        value[kind + "_calls"] = value[kind + "_completed_calls"] = 0
    return value


def load_arrays(stream):
    with np.load(stream, allow_pickle=False) as arrays:
        return {key: arrays[key] for key in arrays.files}


def score_report(labels, scores, days, selectors):
    """Describe frozen points with explicit absent support and complete counts."""
    y, risk, groups = hi._evaluation_arrays(labels, scores, days)
    points = {
        name: hi.evaluate_operating_point(y, risk, groups, point["threshold"] if point else None)
        for name, point in selectors.items()
    }
    for point in points.values():
        rows = ([point["pooled"]] if point["pooled"] is not None else []) + list(point["daily"].values())
        for row in rows:
            row["fn"], row["tn"] = row["positive"] - row["tp"], row["negative"] - row["fp"]
        point["strict_gate"] = bool(
            point["pooled"] is not None
            and point["pooled"]["gate"]
            and all(row["gate"] for row in point["daily"].values())
        )
    positive = int(y.sum())
    return {
        "status": "SUPPORTED" if positive else "UNSUPPORTED_NO_POSITIVES",
        "support": {"rows": len(y), "positive": positive, "negative": len(y) - positive},
        "ap": float(average_precision_score(y, risk)) if positive else None,
        "operating_points": points,
    }


def full_report(mapping, mask, scores, selectors):
    y, days, formats = (mapping[name][mask] for name in ("labels", "days", "formats"))
    report = score_report(y, scores, days, selectors)
    report["format_breakdown"] = {
        str(fmt): score_report(y[formats == fmt], scores[formats == fmt], days[formats == fmt], selectors)
        for fmt in np.unique(formats)
    }
    return report


def frozen_contrast(high, low):
    """AT-minus-A uses whole-tie frozen thresholds and both actual daily budgets."""
    if high["pooled"] is None or low["pooled"] is None:
        return {"status": "FAILED_OPERATING_POINT", "utility_signal": False}
    if set(high["daily"]) != set(low["daily"]):
        raise ValueError("Contrast daily support mismatch")
    pairs = [(high["pooled"], low["pooled"]), *[(high["daily"][day], low["daily"][day]) for day in high["daily"]]]
    if any(a["positive"] != b["positive"] or a["negative"] != b["negative"] for a, b in pairs):
        raise ValueError("Contrast target support mismatch")
    if any(not a["positive"] or not a["negative"] for a, _ in pairs):
        return {"status": "UNSUPPORTED_TARGET_SUPPORT", "utility_signal": False}
    a, b = pairs[0]
    daily = {
        day: (high["daily"][day]["tp"] - low["daily"][day]["tp"]) / high["daily"][day]["positive"]
        for day in high["daily"]
    }
    burden = all(row["fp"] * 1000 <= row["negative"] for pair in pairs[1:] for row in pair)
    return {
        "status": "MEASURED",
        "pooled_recall_delta": (a["tp"] - b["tp"]) / a["positive"],
        "daily_recall_delta": daily,
        "daily_burden_pass": burden,
        "utility_signal": bool(
            (a["tp"] - b["tp"]) * 20 >= a["positive"] and all(delta >= 0 for delta in daily.values()) and burden
        ),
    }


def probability_scores(model, encoded):
    if not np.array_equal(model.classes_, np.array([0, 1])):
        raise ValueError("Model probability class ordering mismatch")
    probabilities = model.predict_proba(encoded)
    if (
        probabilities.shape != (len(encoded), 2)
        or not np.isfinite(probabilities).all()
        or ((probabilities < 0) | (probabilities > 1)).any()
    ):
        raise ValueError("Model probability shape/range mismatch")
    return probabilities[:, 1]


def _pin(path):
    path = Path(path)
    return {"file": path.name, "bytes": path.stat().st_size, "sha256": hi.file_sha(path)}


def _json(path, pin=None):
    raw = Path(path).read_bytes()
    if pin is not None and (len(raw) != pin["bytes"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]):
        raise ValueError("Raw metadata buffer pin mismatch")
    return json.loads(raw.decode("utf-8"))


def _paths(evidence_root):
    return {role: Path(evidence_root) / "HI_INPUTS" / name for role, name in INPUT_FILES.items()}


def _copy_exact(source, destination, pin):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Path(source).open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    hi.validate_source_bytes(destination, sha256=pin["sha256"], size=pin["bytes"])


def git_byte_transform(blob, executed_sha256):
    if hashlib.sha256(blob).hexdigest() == executed_sha256:
        return "identity"
    if b"\r" not in blob and hashlib.sha256(blob.replace(b"\n", b"\r\n")).hexdigest() == executed_sha256:
        return "LF_TO_CRLF"
    raise ValueError("Committed source cannot reconstruct exact executed bytes")


def verify_producer_source(producer_commit, pins):
    """Verify the local committed producer; remote publication is owned by the operator."""
    if not re.fullmatch(r"[0-9a-f]{40}", producer_commit):
        raise ValueError("Explicit verified producer commit required")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if head != producer_commit:
        raise ValueError("Current producer HEAD differs from supplied commit")
    provenance = {}
    for name, digest in pins.items():
        oid = subprocess.check_output(["git", "rev-parse", f"{producer_commit}:{name}"], cwd=ROOT, text=True).strip()
        blob = subprocess.check_output(["git", "cat-file", "blob", oid], cwd=ROOT)
        provenance[name] = {
            "blob_oid": oid,
            "blob_sha256": hashlib.sha256(blob).hexdigest(),
            "executed_sha256": digest,
            "byte_transform": git_byte_transform(blob, digest),
        }
    return provenance


def _baseline_metadata(paths, pins):
    original, result, freeze = (
        _json(paths[role], pins[role]) for role in ("original_registration", "original_result", "original_freeze")
    )
    return original, result, validate_baseline_bundle(original, result, freeze, pins)


def _validate_packet(registration, source, evidence_root):
    imported_sources = {
        "scripts/phase4/aml_receiver_experiment.py": hi.__file__,
        "scripts/phase4/aml_prefix.py": feature_names.__code__.co_filename,
        "scripts/phase4/aml_sender_flow.py": project_sender_flow.__code__.co_filename,
    }
    if any(Path(actual).resolve() != (ROOT / name).resolve() for name, actual in imported_sources.items()):
        raise ValueError("Imported helpers are not from the registered task source tree")
    expected = {
        "schema": "safeflow.aml-sender-flow-registration.v1",
        "status": "REGISTERED",
        "target": TARGET,
        "source": {"version": 8, "file": "HI-Small_Trans.csv", "bytes": hi.SOURCE_BYTES, "sha256": hi.SOURCE_SHA},
        "recipe": hi.RECIPES["hgb"],
        "selectors": SELECTORS,
        "split_support": hi.SPLITS,
        "feature_names": {view: list(flow_feature_names(view)) for view in CANDIDATES},
        "candidates": CANDIDATES,
        "thread_cap": 4,
        "initial_model_fit_count": 2,
        "test_scope": TEST_SCOPE,
        "native_payment_compatible": False,
        "primary_contrast": "temporal minus amount, fpr_001; pooled >=5pp; daily >=0; both daily FPR<=0.001",
    }
    if any(registration.get(key) != value for key, value in expected.items()):
        raise ValueError("Registered sender-flow contract mismatch")
    if not re.fullmatch(r"[0-9a-f]{40}", registration.get("producer_commit", "")):
        raise ValueError("Invalid registered producer commit")
    pins = registration.get("source_pins", {})
    if set(pins) != set(PIN_FILES) or set(registration.get("git_source_provenance", {})) != set(PIN_FILES):
        raise ValueError("Incomplete registered producer source set")
    for name, digest in pins.items():
        if (
            hi.file_sha(ROOT / name) != digest
            or hi.file_sha(Path(evidence_root) / "producer-snapshot" / name) != digest
        ):
            raise ValueError("Registered current/snapshot producer source mismatch")
        if registration["git_source_provenance"][name].get("executed_sha256") != digest:
            raise ValueError("Registered committed source provenance mismatch")
    inputs = registration.get("inputs", {})
    if set(inputs) != set(INPUT_FILES):
        raise ValueError("Incomplete registered baseline input set")
    validate_baseline_origin(inputs, pins)
    validate_baseline_input_origin(inputs, _published_input_pins(pins))
    paths = _paths(evidence_root)
    for role, path in paths.items():
        if inputs[role] != _pin(path):
            raise ValueError("Registered original input raw pin mismatch")
    manifest_path = Path(evidence_root) / "SNAPSHOT_MANIFEST.json"
    manifest = _json(manifest_path, registration["snapshot_manifest_pin"])
    if manifest.get("inputs") != inputs or manifest.get("source_pins") != pins:
        raise ValueError("Registered input snapshot manifest mismatch")
    runtime = hi.runtime_manifest()
    runtime_summary = {key: value for key, value in runtime.items() if key != "files"}
    if registration.get("runtime") != runtime_summary:
        raise ValueError("Registered current runtime mismatch")
    snapshot_runtime = _json(Path(evidence_root) / "RUNTIME_MANIFEST.json", registration["runtime_manifest_pin"])
    if snapshot_runtime != runtime:
        raise ValueError("Registered complete runtime snapshot mismatch")
    original, _, descriptor = _baseline_metadata(paths, inputs)
    if descriptor != registration.get("baseline"):
        raise ValueError("Registered frozen baseline descriptor mismatch")
    hi.check_registration(original, source)
    return paths


def _cached_inputs(paths, pins, ledger, checkpoint):
    def read(role, loader):
        return hi.measured_call(
            ledger, "load", load_verified, paths[role], pins[role], loader, checkpoint_path=checkpoint
        )

    cached = read("feature_cache", joblib.load)
    mapping = read("row_mapping", load_arrays)
    # Reuse the exact sender16 validator before any learner can see the cache.
    temporary = cached.loc[:, ["row_index", *feature_names("sender")]].copy()
    for name in flow_feature_names("temporal"):
        if name not in temporary:
            temporary[name] = 0.0
    validate_projection_parity(temporary, cached, mapping)
    masks = {
        "train": mapping["days"] <= 5,
        "validation": np.isin(mapping["days"], [6, 7]),
        "development-test": mapping["days"] >= 8,
    }
    for part, mask in masks.items():
        if [int(mask.sum()), int(mapping["labels"][mask].sum())] != hi.SPLITS[part]:
            raise ValueError("Original cache split support mismatch")
    _, original_result, descriptor = _baseline_metadata(paths, pins)
    reports = {}
    for part, role in (("validation", "baseline_validation_scores"), ("development-test", "baseline_test_scores")):
        arrays = read(role, load_arrays)
        if set(arrays) != {"scores"}:
            raise ValueError("Exact original saved score array required")
        scores = arrays["scores"]
        mask = masks[part]
        old_report = hi._score_report(mapping["labels"][mask], scores, mapping["days"][mask], descriptor["selectors"])
        if old_report != original_result["candidates"]["hgb-sender"][part]:
            raise ValueError("Saved baseline scores disagree with published original result")
        reports[part] = full_report(mapping, mask, scores, descriptor["selectors"])
    raw = _json(paths["baseline_raw_sample"], pins["baseline_raw_sample"])
    sample_ids = np.unique(
        np.r_[
            np.arange(min(32, int(masks["validation"].sum()))),
            np.flatnonzero(mapping["labels"][masks["validation"]])[:32],
        ]
    )
    expected_sample = cached.loc[masks["validation"], list(feature_names("sender"))].iloc[sample_ids].to_numpy()
    if raw.get("columns") != list(feature_names("sender")) or not np.array_equal(
        np.asarray(raw.get("data"), dtype=object), expected_sample
    ):
        raise ValueError("Original cache disagrees with registered baseline raw reload sample")
    return cached, mapping, masks, reports


def validate_new_artifact(artifact, candidate, registration_sha256):
    expected = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": "hgb",
        "view": candidate["view"],
        "target": TARGET,
        "feature_names": candidate["features"],
        "registration_sha256": registration_sha256,
        "source_sha256": hi.SOURCE_SHA,
        "native_payment_compatible": False,
    }
    if not isinstance(artifact, dict) or any(artifact.get(key) != value for key, value in expected.items()):
        raise ValueError("New sender-flow artifact identity mismatch")


def validate_baseline_bundle(original, result, freeze, inputs):
    if result.get("status") != "MEASURED_DEVELOPMENT_RESULT" or freeze.get("status") != "VALIDATION_FROZEN_BEFORE_TEST":
        raise ValueError("Original baseline result/freeze incomplete")
    for packet in (result, freeze):
        if (
            packet.get("registration_sha256") != HI_REGISTRATION_SHA
            or packet.get("producer_commit") != original.get("producer_commit")
            or packet.get("target") != TARGET
            or packet.get("call_accounting_complete") is not True
        ):
            raise ValueError("Original baseline registration/producer/accounting mismatch")
    if result.get("final_source_producer_runtime_registration_check") != "PASS":
        raise ValueError("Original baseline final admission incomplete")
    candidate, old = result["candidates"]["hgb-sender"], freeze["candidates"]["hgb-sender"]
    fields = ("family", "view", "features", "model_sha256", "selectors", "validation")
    if any(candidate[field] != old[field] for field in fields):
        raise ValueError("Original baseline changed after validation freeze")
    if (
        candidate["family"] != "hgb"
        or candidate["view"] != "sender"
        or candidate["features"] != list(feature_names("sender"))
        or set(candidate["selectors"]) != set(SELECTORS)
    ):
        raise ValueError("Original baseline family/feature/selector contract mismatch")
    if candidate["model_sha256"] != inputs["baseline_model"]["sha256"] or any(
        packet.get("reload", {}).get("status") != "PASS"
        or packet["reload"].get("model_sha256") != candidate["model_sha256"]
        for packet in (candidate, old)
    ):
        raise ValueError("Original baseline raw model/reload mismatch")
    return {
        "key": "hgb-sender",
        **{field: candidate[field] for field in fields if field != "validation"},
        "model_load_policy": "HASH_ONLY_NEVER_DESERIALIZE",
    }


def validate_baseline_origin(inputs, public_pins):
    """Reject mutually consistent local packets with an unaccepted public origin."""
    for role, published, expected in (
        ("original_result", "docs/phase4/AML_RECEIVER_PREFIX_RESULT.json", HI_RESULT_SHA),
        ("original_registration", "docs/phase4/AML_RECEIVER_PREFIX_REGISTRATION.json", HI_REGISTRATION_SHA),
    ):
        if inputs.get(role, {}).get("sha256") != expected or public_pins.get(published) != expected:
            raise ValueError("Baseline packet does not match accepted published raw origin")


def validate_baseline_input_origin(inputs, accepted_inputs):
    """The published CA registration anchors all nine preexisting input buffers."""
    if set(inputs) != set(INPUT_FILES) or set(accepted_inputs) != set(INPUT_FILES) or inputs != accepted_inputs:
        raise ValueError("Local baseline inputs differ from accepted published original descriptors")
    for role, pin in inputs.items():
        if (
            set(pin) != {"file", "bytes", "sha256"}
            or pin["file"] != INPUT_FILES[role]
            or type(pin["bytes"]) is not int
            or pin["bytes"] <= 0
            or not re.fullmatch(r"[0-9a-f]{64}", pin["sha256"])
        ):
            raise ValueError("Invalid published baseline input descriptor")


def _published_input_pins(source_pins):
    if source_pins.get(BASELINE_INPUT_ORIGIN_FILE) != BASELINE_INPUT_ORIGIN_SHA:
        raise ValueError("Baseline input origin must be the accepted published CA registration")
    path = ROOT / BASELINE_INPUT_ORIGIN_FILE
    value = _json(path, {"bytes": path.stat().st_size, "sha256": BASELINE_INPUT_ORIGIN_SHA})
    if value.get("schema") != "safeflow.aml-currency-ablation-registration.v1":
        raise ValueError("Unsupported published baseline input origin")
    return value["inputs"]


def load_verified(path, pin, loader):
    """Deserialize only the owned byte buffer whose exact pin is verified."""
    raw = Path(path).read_bytes()
    if len(raw) != pin["bytes"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
        raise ValueError("Serialized input buffer pin mismatch")
    return loader(io.BytesIO(raw))


def validate_projection_parity(projected, cached, mapping):
    """Qualify the unchanged sender16 against the original source-pinned cache."""
    if not isinstance(cached, pd.DataFrame) or tuple(cached.columns) != ("row_index", *feature_names("bank_local")):
        raise ValueError("Exact original bank-local cache schema required")
    if cached.attrs.get("view") != "bank_local":
        raise ValueError("Original cache view mismatch")
    if not isinstance(projected, pd.DataFrame) or tuple(projected.columns) != (
        "row_index",
        *flow_feature_names("temporal"),
    ):
        raise ValueError("Exact sender-flow projection schema required")
    if set(mapping) != {"row_indices", "labels", "days", "formats"}:
        raise ValueError("Exact original row-mapping arrays required")
    if (
        not len(cached)
        or len(projected) != len(cached)
        or any(np.asarray(values).shape != (len(cached),) for values in mapping.values())
    ):
        raise ValueError("Projection/cache/mapping length mismatch")
    ids = np.asarray(mapping["row_indices"])
    if not np.issubdtype(ids.dtype, np.integer) or (ids < 0).any() or len(np.unique(ids)) != len(ids):
        raise ValueError("Invalid original row identities")
    if any(not np.array_equal(frame["row_index"].to_numpy(), ids) for frame in (cached, projected)):
        raise ValueError("Projection/cache/mapping row order mismatch")
    if not np.isin(mapping["labels"], [0, 1]).all() or not np.isin(mapping["days"], np.arange(1, 11)).all():
        raise ValueError("Invalid original binary labels or primary days")
    if not np.isin(mapping["formats"], ["ACH", "Wire"]).all() or not np.array_equal(
        cached["payment_format"].to_numpy(), mapping["formats"]
    ):
        raise ValueError("Original target format mismatch")
    for frame, names in ((cached, feature_names("bank_local")), (projected, flow_feature_names("temporal"))):
        for name in names:
            column = frame[name]
            if name in {"payment_currency", "payment_format"}:
                if column.isna().any() or not column.map(lambda value: isinstance(value, str) and bool(value)).all():
                    raise ValueError("Invalid feature category")
            elif not pd.api.types.is_numeric_dtype(column) or not np.isfinite(column.to_numpy()).all():
                raise ValueError("Invalid numeric feature")
    base = list(feature_names("sender"))
    if not np.array_equal(projected.loc[:, base].to_numpy(), cached.loc[:, base].to_numpy()):
        raise ValueError("Projected sender16 differs from original source-pinned cache")
    return {"status": "PASS", "rows": len(ids), "sender_feature_count": len(base), "row_order": "EXACT"}


def check_registration(registration_path, source, evidence_root, registration_sha256):
    if not re.fullmatch(r"[0-9a-f]{64}", registration_sha256):
        raise ValueError("Externally supplied exact registration SHA256 required")
    raw = Path(registration_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != registration_sha256:
        raise ValueError("Registration raw bytes differ from supplied SHA256")
    registration = json.loads(raw.decode("utf-8"))
    _validate_packet(registration, source, evidence_root)
    return registration


def register(output, evidence_root, source, experiment, original_registration, producer_commit):
    started = time.perf_counter()
    output, evidence = Path(output), Path(evidence_root)
    if any(path.exists() or path.is_symlink() for path in (output, evidence)):
        raise FileExistsError("Registration/evidence already exists; preserve prior bytes")
    source_pins = {name: hi.file_sha(ROOT / name) for name in PIN_FILES}
    git_provenance = verify_producer_source(producer_commit, source_pins)
    paths = {
        role: Path(original_registration) if role == "original_registration" else Path(experiment) / name
        for role, name in INPUT_FILES.items()
    }
    inputs = {role: _pin(path) for role, path in paths.items()}
    validate_baseline_origin(inputs, source_pins)
    validate_baseline_input_origin(inputs, _published_input_pins(source_pins))
    original, _, baseline = _baseline_metadata(paths, inputs)
    hi.check_registration(original, source)
    runtime = hi.runtime_manifest()
    ledger = new_ledger("safeflow.aml-sender-flow-registration-receipt.v1")
    evidence.mkdir(parents=True, exist_ok=False)
    checkpoint = evidence / "CHECKPOINT.json"
    hi.save_json(checkpoint, ledger, exclusive=True)
    try:
        for role, path in paths.items():
            _copy_exact(path, _paths(evidence)[role], inputs[role])
        for name, digest in source_pins.items():
            _copy_exact(
                ROOT / name,
                evidence / "producer-snapshot" / name,
                {"bytes": (ROOT / name).stat().st_size, "sha256": digest},
            )
        hi.save_json(evidence / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
        hi.save_json(
            evidence / "SNAPSHOT_MANIFEST.json",
            {"schema": "safeflow.aml-sender-flow-input-snapshot.v1", "inputs": inputs, "source_pins": source_pins},
            exclusive=True,
        )
        value = {
            "schema": "safeflow.aml-sender-flow-registration.v1",
            "status": "REGISTERED",
            "registered_date": local_date(),
            "producer_commit": producer_commit,
            "git_source_provenance": git_provenance,
            "source_pins": source_pins,
            "source": original["source"],
            "inputs": inputs,
            "baseline": baseline,
            "runtime": {key: data for key, data in runtime.items() if key != "files"},
            "runtime_manifest_pin": _pin(evidence / "RUNTIME_MANIFEST.json"),
            "snapshot_manifest_pin": _pin(evidence / "SNAPSHOT_MANIFEST.json"),
            "target": TARGET,
            "recipe": hi.RECIPES["hgb"],
            "selectors": SELECTORS,
            "split_support": hi.SPLITS,
            "feature_names": {view: list(flow_feature_names(view)) for view in CANDIDATES},
            "candidates": CANDIDATES,
            "thread_cap": 4,
            "initial_model_fit_count": 2,
            "test_scope": TEST_SCOPE,
            "native_payment_compatible": False,
            "primary_contrast": "temporal minus amount, fpr_001; pooled >=5pp; daily >=0; both daily FPR<=0.001",
        }
        _validate_packet(value, source, evidence)
        _cached_inputs(_paths(evidence), inputs, ledger, checkpoint)
        _validate_packet(value, source, evidence)
        output.parent.mkdir(parents=True, exist_ok=True)
        hi.save_json(output, value, exclusive=True)
        check_registration(output, source, evidence, hi.file_sha(output))
        ledger.update(
            status="REGISTERED",
            registration_sha256=hi.file_sha(output),
            producer_commit=producer_commit,
            serialized_cache_loads=ledger["load_calls"],
            model_load_calls=0,
            baseline_model_hash_only=True,
            elapsed_wall_s=time.perf_counter() - started,
        )
        hi.save_json(evidence / "REGISTRATION_RECEIPT.json", ledger, exclusive=True)
        return value
    except BaseException as exc:
        ledger.update(
            status="FAILED_RETAINED_EVIDENCE",
            error=f"{type(exc).__name__}: {exc}",
            elapsed_wall_s=time.perf_counter() - started,
        )
        hi.save_json(evidence / "REGISTRATION_FAILURE_RECEIPT.json", ledger, exclusive=True)
        raise
    finally:
        hi.save_json(checkpoint, ledger)


def materialize_dataset(source, evidence_root, registration, result, checkpoint):
    cached, mapping, masks, baseline = _cached_inputs(_paths(evidence_root), registration["inputs"], result, checkpoint)
    started = time.perf_counter()
    try:
        frame = load_flow_transactions(source, expected_sha256=hi.SOURCE_SHA, expected_bytes=hi.SOURCE_BYTES)
    finally:
        result["source_csv_load_wall_s"] = time.perf_counter() - started
    target = frame.loc[frame["payment_format"].isin(["ACH", "Wire"])]
    actual = {
        "row_indices": target["row_index"].to_numpy(),
        "labels": target["label"].to_numpy(),
        "days": target["timestamp"].dt.day.to_numpy(),
        "formats": target["payment_format"].to_numpy(dtype=str),
    }
    if any(not np.array_equal(mapping[name], actual[name]) for name in mapping):
        raise ValueError("Original cached mapping differs from exact raw source labels/time/identities")
    started = time.perf_counter()
    try:
        projected = project_sender_flow(frame.drop(columns=["label"]))
    finally:
        result["projection_wall_s"] = time.perf_counter() - started
    parity = validate_projection_parity(projected, cached, mapping)
    parity.update(
        source_sha256=hi.SOURCE_SHA,
        source_bytes=hi.SOURCE_BYTES,
        primary_history_rows=len(frame),
        labels_excluded_from_projection=True,
        actual_source_mapping="EXACT_ALL_ROWS",
    )
    result["source_qualification"] = parity
    hi.save_json(Path(checkpoint).parent / "BASELINE_PARITY.json", parity, exclusive=True)
    return projected, mapping, masks, baseline


def reload_check(model, sample, raw_features, receipt, registration_sha256, view, pins):
    """The subprocess reconstructs ordered raw features before saved preprocessing."""
    receipt = Path(receipt)
    evidence = new_ledger("safeflow.aml-sender-flow-reload.v1")
    evidence.update(new_process=True, stage="ADMISSION", registration_sha256=registration_sha256)
    hi.save_json(receipt, evidence, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(evidence, kind, function, *args, checkpoint_path=receipt)

    try:
        if (
            view not in CANDIDATES
            or not re.fullmatch(r"[0-9a-f]{64}", registration_sha256)
            or set(pins) != {"model", "sample", "raw_features"}
        ):
            raise ValueError("Reload origin/feature/pin contract mismatch")
        candidate = {"view": view, "features": list(flow_feature_names(view))}
        artifact = call("load", load_verified, model, pins["model"], joblib.load)
        validate_new_artifact(artifact, candidate, registration_sha256)
        arrays = call("load", load_verified, sample, pins["sample"], load_arrays)
        raw = call("raw_read", load_verified, raw_features, pins["raw_features"], json.load)
        if not isinstance(raw, dict) or set(raw) != {"columns", "data"} or raw["columns"] != candidate["features"]:
            raise ValueError("Reload raw feature schema mismatch")
        features = pd.DataFrame(raw["data"], columns=raw["columns"])
        if (
            set(arrays) != {"encoded", "expected"}
            or not len(features)
            or arrays["encoded"].ndim != 2
            or arrays["encoded"].shape[0] != len(features)
            or arrays["expected"].shape != (len(features),)
        ):
            raise ValueError("Reload sample shape mismatch")
        evidence["stage"] = "RAW_PREPROCESSOR_ESTIMATOR_PARITY"
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features)
            np.testing.assert_array_equal(encoded, arrays["encoded"])
            scores = call("predict", probability_scores, artifact["model"], encoded)
            np.testing.assert_array_equal(scores, arrays["expected"])
        evidence.update(
            status="PASS",
            stage="COMPLETE",
            rows=len(scores),
            model_sha256=pins["model"]["sha256"],
            sample_sha256=pins["sample"]["sha256"],
            raw_features_sha256=pins["raw_features"]["sha256"],
            preprocessor_and_estimator_parity=True,
        )
        return evidence
    except BaseException as exc:
        evidence.update(status="FAILED", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        hi.save_json(receipt, evidence)


def run_registered(registration_path, source, output, evidence_root, registration_sha256):
    started = time.perf_counter()
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    result = new_ledger("safeflow.aml-sender-flow-result.v1")
    result.update(
        stage="ADMISSION",
        registration_sha256=registration_sha256,
        target=TARGET,
        source_sha256=hi.SOURCE_SHA,
        test_scope=TEST_SCOPE,
        candidates={},
        native_activation=False,
        payment_quality_improved=False,
    )
    checkpoint = out / "CHECKPOINT.json"
    hi.save_json(checkpoint, result, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=checkpoint)

    try:
        registration = check_registration(registration_path, source, evidence_root, registration_sha256)
        result["producer_commit"] = registration["producer_commit"]
        result["baseline_descriptor"] = registration["baseline"]
        result["stage"] = "MATERIALIZING_AND_QUALIFYING_SOURCE"
        hi.save_json(checkpoint, result)
        projected, mapping, masks, baseline = materialize_dataset(
            source, evidence_root, registration, result, checkpoint
        )
        check_registration(registration_path, source, evidence_root, registration_sha256)
        result["source_and_sender16_admission"] = "PASS"
        np.savez_compressed(out / "row-mapping.npz", **mapping)
        joblib.dump(projected, out / "features-sender-flow.joblib", compress=1)
        hi.save_json(
            out / "FEATURE_PROVENANCE.json",
            {
                "source_sha256": hi.SOURCE_SHA,
                "sender16_parity": "EXACT_ALL_ROWS",
                "projection": projected.attrs,
                "feature_names": {view: list(flow_feature_names(view)) for view in CANDIDATES},
                "labels_excluded_from_projection": True,
                "native_payment_compatible": False,
            },
            exclusive=True,
        )
        result["baseline"] = baseline
        for view, key in CANDIDATES.items():
            check_registration(registration_path, source, evidence_root, registration_sha256)
            result["stage"] = "FITTING_VALIDATION_ONLY"
            candidate = {
                "family": "hgb",
                "view": view,
                "features": list(flow_feature_names(view)),
                "status": "PREPARING",
            }
            result["candidates"][key] = candidate
            hi.save_json(checkpoint, result)
            features = select_sender_flow(projected, view).loc[:, candidate["features"]]
            preprocessor, categorical_mask = hi._preprocessor(features, "hgb")
            model = HistGradientBoostingClassifier(**registration["recipe"], categorical_features=categorical_mask)
            with threadpool_limits(limits=4):
                train = call("preprocess_fit", preprocessor.fit_transform, features.loc[masks["train"]])
                validation = call("transform", preprocessor.transform, features.loc[masks["validation"]])
                candidate["status"] = "FITTING"
                fit_start, cpu_start = time.perf_counter(), time.process_time()
                try:
                    call("fit", model.fit, train, mapping["labels"][masks["train"]])
                finally:
                    candidate.update(
                        fit_wall_s=time.perf_counter() - fit_start, fit_cpu_s=time.process_time() - cpu_start
                    )
                validation_scores = call("predict", probability_scores, model, validation)
            selectors = {
                name: hi.select_operating_point(
                    mapping["labels"][masks["validation"]],
                    validation_scores,
                    mapping["days"][masks["validation"]],
                    **params,
                )
                for name, params in registration["selectors"].items()
            }
            artifact = {
                "schema": "safeflow.external-aml-artifact.v1",
                "family": "hgb",
                "view": view,
                "target": TARGET,
                "feature_names": candidate["features"],
                "model": model,
                "preprocessor": preprocessor,
                "registration_sha256": registration_sha256,
                "source_sha256": hi.SOURCE_SHA,
                "native_payment_compatible": False,
            }
            model_path = out / f"{key}.joblib"
            joblib.dump(artifact, model_path, compress=1)
            np.savez_compressed(out / f"{key}-validation.npz", scores=validation_scores)
            candidate.update(
                model_sha256=hi.file_sha(model_path),
                model_pin=_pin(model_path),
                selectors=selectors,
                validation=full_report(mapping, masks["validation"], validation_scores, selectors),
            )
            sample_ids = np.unique(
                np.r_[np.arange(min(32, len(validation))), np.flatnonzero(mapping["labels"][masks["validation"]])[:32]]
            )
            sample, raw, receipt = (
                out / f"{key}-reload-{suffix}" for suffix in ("sample.npz", "raw.json", "receipt.json")
            )
            with threadpool_limits(limits=4):
                sample_scores = call("predict", probability_scores, model, validation[sample_ids])
            np.savez_compressed(sample, encoded=validation[sample_ids], expected=sample_scores)
            raw_frame = features.loc[masks["validation"]].iloc[sample_ids]
            hi.save_json(
                raw, {"columns": list(raw_frame.columns), "data": raw_frame.to_numpy().tolist()}, exclusive=True
            )
            args = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "reload-check"]
            for name, path in (("model", model_path), ("sample", sample), ("raw-features", raw)):
                pin = _pin(path)
                args.extend(
                    [
                        "--" + name,
                        str(path),
                        "--" + name + "-sha256",
                        pin["sha256"],
                        "--" + name + "-bytes",
                        str(pin["bytes"]),
                    ]
                )
            args.extend(["--receipt", str(receipt), "--registration-sha256", registration_sha256, "--view", view])
            child = hi.run_reload_process(
                result,
                candidate,
                args,
                receipt,
                out / f"{key}-reload.stdout.log",
                out / f"{key}-reload.stderr.log",
                checkpoint,
            )
            if (
                child.returncode != 0
                or candidate.get("reload", {}).get("status") != "PASS"
                or not result["call_accounting_complete"]
            ):
                raise RuntimeError(f"Raw-feature reload failed for {key}; retained child evidence")
            candidate["status"] = "VALIDATION_COMPLETE"
            hi.save_json(checkpoint, result)
            del artifact, model, preprocessor, train, validation, validation_scores, sample_scores
            print(
                json.dumps({"stage": "fit_validation_complete", "candidate": key, "fit_calls": result["fit_calls"]}),
                flush=True,
            )
        check_registration(registration_path, source, evidence_root, registration_sha256)
        result.update(status="VALIDATION_FROZEN_BEFORE_TEST", stage="VALIDATION_FROZEN_BEFORE_TEST")
        freeze_path = out / "VALIDATION_FREEZE.json"
        hi.save_json(freeze_path, result, exclusive=True)
        freeze_sha = hi.file_sha(freeze_path)
        result["validation_freeze_sha256"] = freeze_sha
        for view, key in CANDIDATES.items():
            check_registration(registration_path, source, evidence_root, registration_sha256)
            result["stage"] = "SCORING_VIEWED_DEVELOPMENT_TEST"
            candidate = result["candidates"][key]
            artifact = call("load", load_verified, out / f"{key}.joblib", candidate["model_pin"], joblib.load)
            validate_new_artifact(artifact, candidate, registration_sha256)
            features = select_sender_flow(projected, view).loc[masks["development-test"], candidate["features"]]
            with threadpool_limits(limits=4):
                encoded = call("transform", artifact["preprocessor"].transform, features)
                scores = call("predict", probability_scores, artifact["model"], encoded)
            np.savez_compressed(out / f"{key}-development-test.npz", scores=scores)
            candidate["development-test"] = full_report(
                mapping, masks["development-test"], scores, candidate["selectors"]
            )
            candidate["status"] = "MEASURED_VIEWED_DEVELOPMENT_TEST"
            hi.save_json(checkpoint, result)
            del artifact, encoded, scores
        result["contrasts"] = {}
        for part in ("validation", "development-test"):
            points = {
                key: candidate[part]["operating_points"]["fpr_001"] for key, candidate in result["candidates"].items()
            }
            result["contrasts"][part] = {
                "temporal_minus_amount": frozen_contrast(points[CANDIDATES["temporal"]], points[CANDIDATES["amount"]]),
                **{
                    view + "_minus_original_sender": frozen_contrast(
                        points[key], baseline[part]["operating_points"]["fpr_001"]
                    )
                    for view, key in CANDIDATES.items()
                },
            }
        check_registration(registration_path, source, evidence_root, registration_sha256)
        if hi.file_sha(freeze_path) != freeze_sha or any(
            _pin(out / f"{key}.joblib") != candidate["model_pin"] for key, candidate in result["candidates"].items()
        ):
            raise ValueError("Frozen validation/model bytes changed during test")
        result.update(
            status="MEASURED_DEVELOPMENT_RESULT",
            stage="COMPLETE",
            final_source_producer_runtime_registration_check="PASS",
            primary_utility_signal=result["contrasts"]["development-test"]["temporal_minus_amount"]["utility_signal"],
            strict_gates={
                key: candidate["development-test"]["operating_points"]["strict"]["strict_gate"]
                for key, candidate in result["candidates"].items()
            },
        )
        result["output_pins"] = {
            path.name: _pin(path)
            for path in out.iterdir()
            if path.suffix in {".npz", ".joblib"} or "-reload-raw.json" in path.name
        }
        result["elapsed_wall_s"] = time.perf_counter() - started
        hi.save_json(out / "RESULT.json", result, exclusive=True)
        return result
    except BaseException as exc:
        result.update(
            status="FAILED_RETAINED_EVIDENCE",
            error=f"{type(exc).__name__}: {exc}",
            elapsed_wall_s=time.perf_counter() - started,
        )
        hi.save_json(out / "FAILURE_RECEIPT.json", result, exclusive=True)
        raise
    finally:
        hi.save_json(checkpoint, result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    registration = sub.add_parser("register")
    for name in ("output", "evidence-root", "source", "hi-experiment", "hi-registration", "producer-commit"):
        registration.add_argument("--" + name, required=True)
    execution = sub.add_parser("run")
    for name in ("registration", "registration-sha256", "source", "output", "evidence-root"):
        execution.add_argument("--" + name, required=True)
    reload = sub.add_parser("reload-check")
    for name in ("model", "sample", "raw-features"):
        reload.add_argument("--" + name, required=True)
        reload.add_argument("--" + name + "-sha256", required=True)
        reload.add_argument("--" + name + "-bytes", required=True, type=int)
    reload.add_argument("--receipt", required=True)
    reload.add_argument("--registration-sha256", required=True)
    reload.add_argument("--view", choices=tuple(CANDIDATES), required=True)
    args = parser.parse_args(argv)
    if args.command == "register":
        register(
            args.output, args.evidence_root, args.source, args.hi_experiment, args.hi_registration, args.producer_commit
        )
    elif args.command == "run":
        run_registered(args.registration, args.source, args.output, args.evidence_root, args.registration_sha256)
    else:
        pins = {
            name: {"bytes": getattr(args, name + "_bytes"), "sha256": getattr(args, name + "_sha256")}
            for name in ("model", "sample", "raw_features")
        }
        reload_check(
            args.model, args.sample, args.raw_features, args.receipt, args.registration_sha256, args.view, pins
        )


if __name__ == "__main__":
    main()
