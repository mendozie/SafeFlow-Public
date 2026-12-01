"""Frozen HI-to-LI AML transfer; import performs no learner calls."""

import argparse
import gc
import hashlib
import io
import json
import math
import shutil
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import average_precision_score
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase4.aml_prefix import feature_names, load_transactions, project_features, select_features  # noqa: E402
from scripts.phase4.aml_receiver_experiment import (  # noqa: E402
    PIN_FILES as HI_PIN_FILES,
)
from scripts.phase4.aml_receiver_experiment import (  # noqa: E402
    SOURCE_BYTES as HI_SOURCE_BYTES,
)
from scripts.phase4.aml_receiver_experiment import (  # noqa: E402
    SOURCE_SHA as HI_SOURCE_SHA,
)
from scripts.phase4.aml_receiver_experiment import (  # noqa: E402
    evaluate_operating_point,
    file_sha,
    measured_call,
    runtime_manifest,
    save_json,
    validate_source_bytes,
)

VIEWS = ("payment", "sender", "bank_local", "global")
TARGET = "synthetic laundering among primary ACH/Wire"
SOURCE_SHA = "f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d"
SOURCE_BYTES = 650422357
OWN_PIN_FILES = (
    "scripts/phase4/aml_transfer_check.py",
    "tests/phase4/test_aml_transfer_check.py",
    "docs/phase4/AML_TRANSFER_PROTOCOL.md",
)
ABLATION_PIN_FILES = (
    "scripts/phase4/aml_currency_ablation.py",
    "tests/phase4/test_aml_currency_ablation.py",
    "docs/phase4/AML_CURRENCY_ABLATION_PROTOCOL.md",
)
MINUS4 = (
    "sender_mean_paid_log1p",
    "amount_to_sender_mean_log1p",
    "sender_currency_history_missing",
    "sender_mean_zero",
)
MINUS4_FEATURES = tuple(name for name in feature_names("sender") if name not in MINUS4)
SOURCE_DESCRIPTOR = {"version": 8, "file": "LI-Small_Trans.csv", "bytes": SOURCE_BYTES, "sha256": SOURCE_SHA}
SPLIT_SUPPORT = {"train": [520885, 1137], "validation": [204350, 547], "check": [299690, 793]}
CHECK_DAILY = {"8": [102379, 292], "9": [148832, 255], "10": [48479, 246]}
WINDOWS = {
    "history": ["2022-09-01", "2022-09-11"],
    "check": ["2022-09-08", "2022-09-11"],
    "target_formats": ["ACH", "Wire"],
    "time": "strictly earlier naive minute; ties unordered",
}
HI_REGISTRATION_SHA = "af27676c89731379992f76b29b7b971fa81e399c5add0b71a96ac19dda6eded2"
HI_RESULT_FILE = "docs/phase4/AML_RECEIVER_PREFIX_RESULT.json"
HI_RESULT_SHA = "ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695"
CA_RESULT_FILE = "docs/phase4/AML_CURRENCY_ABLATION_RESULT.json"
CA_RESULT_SHA = "44f635350a690bb16f025277a85951aab1a891d08f2d49d096177f64001286f6"


def _source_names(optional):
    return (*HI_PIN_FILES, *OWN_PIN_FILES, HI_RESULT_FILE, *((*ABLATION_PIN_FILES, CA_RESULT_FILE) if optional else ()))


def _input_names(optional):
    names = ["REGISTRATION.json", "RESULT.json", "VALIDATION_FREEZE.json"]
    names += [f"hgb-{view}.joblib" for view in VIEWS]
    if optional:
        names += [
            "CURRENCY_ABLATION_REGISTRATION.json",
            "CURRENCY_ABLATION_RESULT.json",
            "CURRENCY_ABLATION_FREEZE.json",
            "hgb-sender-minus4.joblib",
        ]
    return {"HI_INPUTS/" + name for name in names}


def _pin(path):
    path = Path(path)
    return {"bytes": path.stat().st_size, "sha256": file_sha(path)}


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _runtime_summary(value):
    return {k: v for k, v in value.items() if k != "files"}


def _copy_exact(source, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Path(source).open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    validate_source_bytes(destination, sha256=expected["sha256"], size=expected["bytes"])


def _hi_candidates(result, selectors, registration_sha):
    return {
        f"hgb-{view}": {
            "family": "hgb",
            "view": view,
            "features": list(feature_names(view)),
            "role": "primary" if view == "bank_local" else "diagnostic",
            "registration_sha256": registration_sha,
            "source_sha256": HI_SOURCE_SHA,
            "model_sha256": result["candidates"][f"hgb-{view}"]["model_sha256"],
            "selectors": selectors[view],
            "file": f"HI_INPUTS/hgb-{view}.joblib",
        }
        for view in VIEWS
    }


def validate_ablation_bundle(registration, result, freeze, registration_sha, original, hi_result, hi_pins, runtime):
    """Admit only the separately frozen sender-minus-four candidate."""
    if (
        registration.get("schema") != "safeflow.aml-currency-ablation-registration.v1"
        or registration.get("source") != original.get("source")
        or registration.get("runtime") != runtime
        or registration.get("original_registration_sha256") != hi_pins["original_registration"]["sha256"]
        or registration.get("feature_names") != list(MINUS4_FEATURES)
        or registration.get("recipe") != original["recipes"]["hgb"]
        or registration.get("selectors") != original["selectors"]
    ):
        raise ValueError("Optional ablation registration contract mismatch")
    baseline = hi_result["candidates"]["hgb-sender"]
    expected_baseline = {
        "key": "hgb-sender",
        "family": "hgb",
        "view": "sender",
        "features": list(feature_names("sender")),
        "model_sha256": baseline["model_sha256"],
        "selectors": baseline["selectors"],
    }
    if registration.get("baseline") != expected_baseline:
        raise ValueError("Optional ablation original baseline mismatch")
    roles = {
        *hi_pins,
        "feature_cache",
        "row_mapping",
        "baseline_model",
        "baseline_validation_scores",
        "baseline_test_scores",
        "baseline_raw_sample",
    }
    inputs = registration.get("inputs", {})
    if set(inputs) != roles:
        raise ValueError("Optional ablation origin input set mismatch")
    for role, pin in inputs.items():
        name = pin.get("file", "")
        if not name or Path(name).name != name or "\\" in name or "/" in name:
            raise ValueError("Optional ablation unsafe origin input name")
        if role in hi_pins and any(pin.get(key) != value for key, value in hi_pins[role].items()):
            raise ValueError("Optional ablation original input raw pin mismatch")
    if inputs["baseline_model"].get("sha256") != baseline["model_sha256"]:
        raise ValueError("Optional ablation baseline model raw pin mismatch")
    if result.get("status") != "MEASURED_DEVELOPMENT_RESULT" or freeze.get("status") != "VALIDATION_FROZEN_BEFORE_TEST":
        raise ValueError("Optional ablation result/freeze incomplete")
    for packet in (result, freeze):
        if (
            packet.get("schema") != "safeflow.aml-currency-ablation-result.v1"
            or packet.get("source_sha256") != original["source"]["sha256"]
            or packet.get("original_registration_sha256") != hi_pins["original_registration"]["sha256"]
            or packet.get("registration_sha256") != registration_sha
            or packet.get("producer_commit") != registration.get("producer_commit")
            or packet.get("target") != TARGET
            or packet.get("selected_family") != "hgb"
            or set(packet.get("candidates", {})) != {"hgb-sender-minus4"}
        ):
            raise ValueError("Optional ablation result/freeze identity mismatch")
    if result.get("final_source_producer_runtime_registration_check") != "PASS":
        raise ValueError("Optional ablation final admission incomplete")
    mutable = {
        "status",
        "calls",
        "elapsed_wall_s",
        "candidates",
        "load_calls",
        "load_completed_calls",
        "transform_calls",
        "transform_completed_calls",
        "predict_calls",
        "predict_completed_calls",
    }
    if any(result.get(k) != v for k, v in freeze.items() if k not in mutable):
        raise ValueError("Optional ablation metadata differs from freeze")
    for kind in ("fit", "preprocess_fit"):
        if result.get("calls", {}).get(kind) != freeze.get("calls", {}).get(kind):
            raise ValueError("Optional ablation fitted after freeze")
    candidate = freeze["candidates"]["hgb-sender-minus4"]
    if any(result["candidates"]["hgb-sender-minus4"].get(k) != v for k, v in candidate.items()):
        raise ValueError("Optional ablation candidate differs from freeze")
    if (
        candidate.get("family") != "hgb"
        or candidate.get("view") != "sender"
        or candidate.get("features") != list(MINUS4_FEATURES)
        or candidate.get("status") != "VALIDATION_COMPLETE"
        or candidate.get("reload", {}).get("status") != "PASS"
        or candidate["reload"].get("model_sha256") != candidate.get("model_sha256")
    ):
        raise ValueError("Optional ablation feature/reload qualification mismatch")
    _validate_selectors(candidate.get("selectors", {}))
    return {
        "hgb-sender-minus4": {
            "family": "hgb",
            "view": "sender",
            "features": list(MINUS4_FEATURES),
            "role": "exploratory_controlled_ablation",
            "registration_sha256": registration_sha,
            "source_sha256": original["source"]["sha256"],
            "model_sha256": candidate["model_sha256"],
            "selectors": deepcopy(candidate["selectors"]),
            "file": "HI_INPUTS/hgb-sender-minus4.joblib",
        }
    }


def _check_ablation_source(registration, original):
    pins = registration.get("source_pins", {})
    if set(pins) != {*HI_PIN_FILES, *ABLATION_PIN_FILES}:
        raise ValueError("Optional ablation producer pin set mismatch")
    if any(pins[name] != original["source_pins"][name] for name in HI_PIN_FILES):
        raise ValueError("Optional ablation changed original HI producer")
    if any(file_sha(ROOT / name) != pins[name] for name in pins):
        raise ValueError("Optional ablation producer source mismatch")


def _ablation_from_snapshot(evidence, input_pins, original, hi_result, runtime):
    prefix = "HI_INPUTS/"
    origin = _read_json(evidence / (prefix + "CURRENCY_ABLATION_REGISTRATION.json"))
    _check_ablation_source(origin, original)
    return validate_ablation_bundle(
        origin,
        _read_json(evidence / (prefix + "CURRENCY_ABLATION_RESULT.json")),
        _read_json(evidence / (prefix + "CURRENCY_ABLATION_FREEZE.json")),
        input_pins[prefix + "CURRENCY_ABLATION_REGISTRATION.json"]["sha256"],
        original,
        hi_result,
        {
            role: input_pins[prefix + name]
            for role, name in [
                ("original_registration", "REGISTRATION.json"),
                ("original_result", "RESULT.json"),
                ("original_freeze", "VALIDATION_FREEZE.json"),
            ]
        },
        runtime,
    )


def _validate_selectors(selectors):
    if set(selectors) != {"fpr_001", "strict"}:
        raise ValueError("Frozen selector set mismatch")
    for point in selectors.values():
        if point is not None and (
            set(point) != {"threshold", "tp", "fp"}
            or not isinstance(point["threshold"], (int, float))
            or isinstance(point["threshold"], bool)
            or not math.isfinite(point["threshold"])
            or not 0 <= point["threshold"] <= 1
            or any(
                not isinstance(point[name], int) or isinstance(point[name], bool) or point[name] < 0
                for name in ("tp", "fp")
            )
        ):
            raise ValueError("Invalid frozen threshold/support")


def _check_hi_registration(registration, runtime):
    if registration.get("source") != {
        "version": 8,
        "file": "HI-Small_Trans.csv",
        "bytes": HI_SOURCE_BYTES,
        "sha256": HI_SOURCE_SHA,
    }:
        raise ValueError("Original HI source registration mismatch")
    if registration.get("runtime") != runtime:
        raise ValueError("Original HI selected runtime mismatch")
    pins = registration.get("source_pins", {})
    if set(pins) != set(HI_PIN_FILES) or any(file_sha(ROOT / name) != pins[name] for name in HI_PIN_FILES):
        raise ValueError("Original HI producer source mismatch")
    if registration.get("feature_names") != {view: list(feature_names(view)) for view in VIEWS}:
        raise ValueError("Original HI feature registration mismatch")


def validate_hi_bundle(registration, result, freeze, registration_sha256):
    """Return unchanged validation selectors after checking the HI bundle."""
    if registration.get("schema") != "safeflow.aml-receiver-registration.v1":
        raise ValueError("Unsupported original HI registration")
    if result.get("status") != "MEASURED_DEVELOPMENT_RESULT" or freeze.get("status") != "VALIDATION_FROZEN_BEFORE_TEST":
        raise ValueError("HI result/freeze must be completed")
    for packet in (result, freeze):
        if (
            packet.get("schema") != "safeflow.aml-receiver-result.v1"
            or packet.get("registration_sha256") != registration_sha256
            or packet.get("producer_commit") != registration.get("producer_commit")
            or packet.get("target") != TARGET
            or registration.get("target") != TARGET
        ):
            raise ValueError("HI registration/result identity mismatch")
        if packet.get("selected_family") != "hgb":
            raise ValueError("HI selected_family must be hgb")
    if result.get("final_source_producer_runtime_registration_check") != "PASS":
        raise ValueError("HI final admission was not completed")
    mutable = {
        "status",
        "calls",
        "candidates",
        "load_calls",
        "load_completed_calls",
        "predict_calls",
        "predict_completed_calls",
        "transform_calls",
        "transform_completed_calls",
    }
    if any(result.get(name) != value for name, value in freeze.items() if name not in mutable):
        raise ValueError("HI metadata differs from validation freeze")
    for kind in ("fit", "preprocess_fit"):
        if result.get("calls", {}).get(kind) != freeze.get("calls", {}).get(kind):
            raise ValueError("HI fitted again after validation freeze")
    keys = {f"{family}-{view}" for family in ("logistic", "hgb") for view in VIEWS}
    if set(result.get("candidates", {})) != keys or set(freeze.get("candidates", {})) != keys:
        raise ValueError("HI candidate set differs from validation freeze")
    for key, candidate in freeze["candidates"].items():
        actual = result["candidates"].get(key, {})
        if any(actual.get(name) != value for name, value in candidate.items()):
            raise ValueError("HI candidate differs from validation freeze")
        family, view = key.split("-", 1)
        if candidate.get("family") != family or candidate.get("view") != view:
            raise ValueError("HI candidate identity mismatch")
        if candidate.get("features") != list(feature_names(view)):
            raise ValueError("HI feature contract mismatch")
        if candidate.get("status") != "VALIDATION_COMPLETE" or candidate.get("reload", {}).get("status") != "PASS":
            raise ValueError("HI candidate reload qualification incomplete")
        if candidate["reload"].get("model_sha256") != candidate.get("model_sha256"):
            raise ValueError("HI reload artifact hash mismatch")
        _validate_selectors(candidate.get("selectors", {}))
    return deepcopy({view: freeze["candidates"][f"hgb-{view}"]["selectors"] for view in VIEWS})


def validate_file_pins(paths, pins):
    """Check raw files before deserializing any task-owned model artifact."""
    if set(paths) != set(pins):
        raise ValueError("Incomplete registered file pin set")
    for name, path in paths.items():
        pin = pins[name]
        validate_source_bytes(path, sha256=pin["sha256"], size=pin["bytes"])


def score_report(labels, scores, days, selectors):
    """Apply existing thresholds; never choose an operating point on LI."""
    points = {
        name: evaluate_operating_point(labels, scores, days, point["threshold"] if point else None)
        for name, point in selectors.items()
    }
    for point in points.values():
        rows = ([point["pooled"]] if point["pooled"] is not None else []) + list(point["daily"].values())
        for row in rows:
            row["fn"], row["tn"] = row["positive"] - row["tp"], row["negative"] - row["fp"]
    y = np.asarray(labels)
    positive = int(y.sum())
    return {
        "status": "SUPPORTED" if positive else "UNSUPPORTED_NO_POSITIVES",
        "support": {"rows": len(y), "positive": positive, "negative": len(y) - positive},
        "ap": float(average_precision_score(y, scores)) if positive else None,
        "operating_points": points,
    }


def frozen_contrast(high, low, *, require_daily_nonnegative=True):
    """Describe a predeclared contrast without selecting either threshold."""
    if high["pooled"] is None or low["pooled"] is None:
        return {"status": "FAILED_OPERATING_POINT", "utility_signal": False}
    if set(high["daily"]) != set(low["daily"]):
        raise ValueError("Frozen contrast daily support mismatch")
    pairs = [(high["pooled"], low["pooled"]), *[(high["daily"][day], low["daily"][day]) for day in high["daily"]]]
    if any(a["positive"] != b["positive"] or a["negative"] != b["negative"] for a, b in pairs):
        raise ValueError("Frozen contrast target support mismatch")
    if any(not a["positive"] or not a["negative"] for a, _ in pairs):
        return {"status": "UNSUPPORTED_TARGET_SUPPORT", "utility_signal": False}
    pooled_a, pooled_b = pairs[0]
    burden = all(row["fp"] * 1000 <= row["negative"] for pair in pairs[1:] for row in pair)
    daily = {
        day: (high["daily"][day]["tp"] - low["daily"][day]["tp"]) / high["daily"][day]["positive"]
        for day in high["daily"]
    }
    return {
        "status": "MEASURED",
        "pooled_recall_delta": (pooled_a["tp"] - pooled_b["tp"]) / pooled_a["positive"],
        "daily_recall_delta": daily,
        "daily_burden_pass": burden,
        "utility_signal": bool(
            (pooled_a["tp"] - pooled_b["tp"]) * 20 >= pooled_a["positive"]
            and (not require_daily_nonnegative or all(value >= 0 for value in daily.values()))
            and burden
        ),
    }


def validate_published_result_pins(inputs, source_pins, optional):
    """Bind imported raw results to the accepted published origin bytes."""
    origins = [("HI_INPUTS/RESULT.json", HI_RESULT_FILE, HI_RESULT_SHA)]
    if optional:
        origins.append(("HI_INPUTS/CURRENCY_ABLATION_RESULT.json", CA_RESULT_FILE, CA_RESULT_SHA))
    for imported, published, accepted_sha in origins:
        if inputs.get(imported, {}).get("sha256") != accepted_sha or source_pins.get(published) != accepted_sha:
            raise ValueError("Imported result does not match accepted published raw result")


def load_verified(path, pin, loader):
    """Load exactly the raw bytes whose origin hash has been checked."""
    data = Path(path).read_bytes()
    if len(data) != pin["bytes"] or hashlib.sha256(data).hexdigest() != pin["sha256"]:
        raise ValueError("Owned model raw buffer pin mismatch")
    return loader(io.BytesIO(data))


def validate_artifact(artifact, candidate):
    """Validate decoded owned metadata before transformation or prediction."""
    expected = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": candidate["family"],
        "view": candidate["view"],
        "target": TARGET,
        "feature_names": candidate["features"],
        "registration_sha256": candidate["registration_sha256"],
        "source_sha256": candidate["source_sha256"],
    }
    if not isinstance(artifact, dict) or any(artifact.get(k) != v for k, v in expected.items()):
        raise ValueError("Owned artifact identity/feature/origin mismatch")
    if artifact.get("native_payment_compatible") is not False:
        raise ValueError("External artifact must not claim native payment compatibility")


def validate_transfer_registration(registration, current_runtime):
    """Validate the fixed LI packet before any raw model can be opened."""
    if registration.get("schema") != "safeflow.aml-transfer-registration.v1":
        raise ValueError("Unsupported frozen transfer registration")
    if registration.get("source") != {
        "version": 8,
        "file": "LI-Small_Trans.csv",
        "bytes": SOURCE_BYTES,
        "sha256": SOURCE_SHA,
    }:
        raise ValueError("Registered LI source mismatch")
    if registration.get("runtime") != current_runtime:
        raise ValueError("Registered selected runtime mismatch")
    if registration.get("thread_cap") != 4 or registration.get("primary_view") != "bank_local":
        raise ValueError("Registered primary/resource contract mismatch")
    if registration.get("target") != TARGET or any(
        registration.get(name) is not False for name in ("fit_allowed", "retuning_allowed", "native_payment_compatible")
    ):
        raise ValueError("Registered target/no-fit/external scope mismatch")


def check_inputs(registration_path, source, evidence_root, registration_sha256):
    """Revalidate exact raw/source/producer/runtime pins without loading models."""
    if file_sha(registration_path) != registration_sha256:
        raise ValueError("Transfer registration raw bytes changed")
    registration = _read_json(registration_path)
    runtime = _runtime_summary(runtime_manifest())
    validate_transfer_registration(registration, runtime)
    optional = registration.get("currency_ablation", False)
    if not isinstance(optional, bool):
        raise ValueError("Invalid optional ablation admission flag")
    names = _source_names(optional)
    pins = registration.get("source_pins", {})
    if set(pins) != set(names):
        raise ValueError("Incomplete transfer producer source pin set")
    evidence = Path(evidence_root)
    for name in names:
        if file_sha(ROOT / name) != pins[name] or file_sha(evidence / "producer-snapshot" / name) != pins[name]:
            raise ValueError("Exact registered producer source mismatch")
    input_pins = registration.get("inputs", {})
    if set(input_pins) != _input_names(optional):
        raise ValueError("Incomplete registered HI input pin set")
    validate_published_result_pins(input_pins, pins, optional)
    validate_file_pins({name: evidence / name for name in input_pins}, input_pins)
    if file_sha(evidence / "RUNTIME_MANIFEST.json") != registration.get("runtime_manifest_sha256"):
        raise ValueError("Registered runtime manifest file mismatch")
    if _runtime_summary(_read_json(evidence / "RUNTIME_MANIFEST.json")) != runtime:
        raise ValueError("Registered runtime snapshot mismatch")
    if file_sha(evidence / "SNAPSHOT_MANIFEST.json") != registration.get("snapshot_manifest_sha256"):
        raise ValueError("Registered input snapshot manifest changed")
    manifest = _read_json(evidence / "SNAPSHOT_MANIFEST.json")
    if manifest.get("inputs") != input_pins or manifest.get("producer_source_sha256") != pins:
        raise ValueError("Registered input snapshot manifest content mismatch")
    original = _read_json(evidence / "HI_INPUTS/REGISTRATION.json")
    original_sha = input_pins["HI_INPUTS/REGISTRATION.json"]["sha256"]
    if original_sha != HI_REGISTRATION_SHA:
        raise ValueError("Not the original registered HI packet")
    _check_hi_registration(original, runtime)
    result = _read_json(evidence / "HI_INPUTS/RESULT.json")
    freeze = _read_json(evidence / "HI_INPUTS/VALIDATION_FREEZE.json")
    selectors = validate_hi_bundle(original, result, freeze, original_sha)
    candidates = _hi_candidates(result, selectors, original_sha)
    if optional:
        candidates.update(_ablation_from_snapshot(evidence, input_pins, original, result, runtime))
    if (
        registration.get("candidates") != candidates
        or registration.get("windows") != WINDOWS
        or registration.get("split_support") != SPLIT_SUPPORT
    ):
        raise ValueError("Frozen candidate/window/support registration mismatch")
    for candidate in candidates.values():
        if input_pins[candidate["file"]]["sha256"] != candidate["model_sha256"]:
            raise ValueError("Owned model raw hash differs from frozen candidate")
    validate_source_bytes(source, sha256=SOURCE_SHA, size=SOURCE_BYTES)
    return registration, candidates


def register(
    output,
    evidence_root,
    *,
    source,
    hi_registration,
    hi_result,
    hi_freeze,
    hi_model_root,
    currency_ablation_result=None,
    currency_ablation_registration=None,
):
    """Snapshot raw owned HI inputs and pin one finite transfer packet, fit zero."""
    path, evidence = Path(output), Path(evidence_root)
    if path.exists() or path.is_symlink() or evidence.exists() or evidence.is_symlink():
        raise FileExistsError("Registration/output evidence already exists; preserve it")
    if bool(currency_ablation_result) != bool(currency_ablation_registration):
        raise ValueError("Both optional currency ablation paths are required together")
    optional = currency_ablation_result is not None
    runtime_full = runtime_manifest()
    runtime = _runtime_summary(runtime_full)
    original = _read_json(hi_registration)
    original_sha = file_sha(hi_registration)
    if original_sha != HI_REGISTRATION_SHA:
        raise ValueError("Not the original registered HI packet")
    _check_hi_registration(original, runtime)
    result, freeze = _read_json(hi_result), _read_json(hi_freeze)
    selectors = validate_hi_bundle(original, result, freeze, original_sha)
    sources = {
        "HI_INPUTS/REGISTRATION.json": Path(hi_registration),
        "HI_INPUTS/RESULT.json": Path(hi_result),
        "HI_INPUTS/VALIDATION_FREEZE.json": Path(hi_freeze),
        **{f"HI_INPUTS/hgb-{view}.joblib": Path(hi_model_root) / f"hgb-{view}.joblib" for view in VIEWS},
    }
    candidates = _hi_candidates(result, selectors, original_sha)
    if optional:
        extra_root = Path(currency_ablation_result).parent
        sources.update(
            {
                "HI_INPUTS/CURRENCY_ABLATION_REGISTRATION.json": Path(currency_ablation_registration),
                "HI_INPUTS/CURRENCY_ABLATION_RESULT.json": Path(currency_ablation_result),
                "HI_INPUTS/CURRENCY_ABLATION_FREEZE.json": extra_root / "VALIDATION_FREEZE.json",
                "HI_INPUTS/hgb-sender-minus4.joblib": extra_root / "hgb-sender-minus4.joblib",
            }
        )
        extra_registration = _read_json(currency_ablation_registration)
        _check_ablation_source(extra_registration, original)
        candidates.update(
            validate_ablation_bundle(
                extra_registration,
                _read_json(currency_ablation_result),
                _read_json(extra_root / "VALIDATION_FREEZE.json"),
                file_sha(currency_ablation_registration),
                original,
                result,
                {
                    role: _pin(sources[f"HI_INPUTS/{file}"])
                    for role, file in [
                        ("original_registration", "REGISTRATION.json"),
                        ("original_result", "RESULT.json"),
                        ("original_freeze", "VALIDATION_FREEZE.json"),
                    ]
                },
                runtime,
            )
        )
    inputs = {name: _pin(file) for name, file in sources.items()}
    for candidate in candidates.values():
        if inputs[candidate["file"]]["sha256"] != candidate["model_sha256"]:
            raise ValueError("Owned model raw hash differs from frozen candidate")
    validate_source_bytes(source, sha256=SOURCE_SHA, size=SOURCE_BYTES)
    pins = {name: file_sha(ROOT / name) for name in _source_names(optional)}
    validate_published_result_pins(inputs, pins, optional)
    evidence.mkdir(parents=True, exist_ok=False)
    for name, source_path in sources.items():
        _copy_exact(source_path, evidence / name, inputs[name])
    for name, digest in pins.items():
        _copy_exact(
            ROOT / name,
            evidence / "producer-snapshot" / name,
            {"bytes": (ROOT / name).stat().st_size, "sha256": digest},
        )
    save_json(evidence / "RUNTIME_MANIFEST.json", runtime_full, exclusive=True)
    save_json(
        evidence / "SNAPSHOT_MANIFEST.json",
        {
            "schema": "safeflow.aml-transfer-input-snapshot.v1",
            "inputs": inputs,
            "producer_source_sha256": pins,
            "runtime_manifest": _pin(evidence / "RUNTIME_MANIFEST.json"),
        },
        exclusive=True,
    )
    value = {
        "schema": "safeflow.aml-transfer-registration.v1",
        "registered_date": "09-10-2026",
        "producer_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source": SOURCE_DESCRIPTOR,
        "source_pins": pins,
        "runtime": runtime,
        "runtime_manifest_sha256": file_sha(evidence / "RUNTIME_MANIFEST.json"),
        "inputs": inputs,
        "snapshot_manifest_sha256": file_sha(evidence / "SNAPSHOT_MANIFEST.json"),
        "candidates": candidates,
        "currency_ablation": optional,
        "windows": WINDOWS,
        "split_support": SPLIT_SUPPORT,
        "primary_view": "bank_local",
        "thread_cap": 4,
        "target": TARGET,
        "fit_allowed": False,
        "retuning_allowed": False,
        "known_li_labels": "Source aggregate label/day/format census already opened; no LI model scores before freeze.",
        "native_payment_compatible": False,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    save_json(path, value, exclusive=True)
    check_inputs(path, source, evidence, file_sha(path))
    save_json(
        evidence / "REGISTRATION_RECEIPT.json",
        {
            "registration_sha256": file_sha(path),
            "producer_commit": value["producer_commit"],
            "fit_calls": 0,
            "predict_calls": 0,
            "model_load_calls": 0,
            "inputs": inputs,
            "snapshot_source_pins": pins,
        },
        exclusive=True,
    )
    return value


def run_registered(registration_path, source, output, evidence_root, registration_sha256):
    """Open one fresh execution directory and preserve every prior output."""
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    result = {
        "schema": "safeflow.aml-transfer-result.v1",
        "status": "RUNNING",
        "stage": "ADMISSION",
        "registration_sha256": registration_sha256,
        "source_sha256": SOURCE_SHA,
        "target": TARGET,
        "primary_view": "bank_local",
        "native_payment_compatible": False,
        "fit_calls": 0,
        "load_calls": 0,
        "transform_calls": 0,
        "predict_calls": 0,
        "fit_completed_calls": 0,
        "load_completed_calls": 0,
        "transform_completed_calls": 0,
        "predict_completed_calls": 0,
        "calls": {},
        "candidates": {},
    }
    checkpoint = out / "CHECKPOINT.json"
    save_json(checkpoint, result, exclusive=True)
    started = time.perf_counter()
    try:
        registration, candidates = check_inputs(registration_path, source, evidence_root, registration_sha256)
        result["producer_commit"] = registration["producer_commit"]
        result["input_pins"] = registration["inputs"]
        result["stage"] = "MATERIALIZING_LI_PRIMARY_HISTORY"
        save_json(checkpoint, result)
        projected, labels, days, formats = _materialize(source, out, result)
        check_inputs(registration_path, source, evidence_root, registration_sha256)
        result["after_materialization_admission"] = "PASS"
        result["stage"] = "FROZEN_MODEL_SCORING"
        save_json(checkpoint, result)
        for key, candidate in candidates.items():
            check_inputs(registration_path, source, evidence_root, registration_sha256)
            result["current_candidate"] = key
            result["candidates"][key] = {**candidate, "status": "LOADING_OWNED_ARTIFACT"}
            model_path = Path(evidence_root) / candidate["file"]
            artifact = measured_call(
                result,
                "load",
                load_verified,
                model_path,
                registration["inputs"][candidate["file"]],
                joblib.load,
                checkpoint_path=checkpoint,
            )
            validate_artifact(artifact, candidate)
            if not np.array_equal(artifact["model"].classes_, np.array([0, 1])):
                raise ValueError("Owned model probability class ordering mismatch")
            raw = projected[candidate["view"]].loc[:, candidate["features"]]
            with threadpool_limits(limits=4):
                encoded = measured_call(
                    result, "transform", artifact["preprocessor"].transform, raw, checkpoint_path=checkpoint
                )
                probabilities = measured_call(
                    result, "predict", artifact["model"].predict_proba, encoded, checkpoint_path=checkpoint
                )
            if probabilities.shape != (len(labels), 2):
                raise ValueError("Owned model probability shape mismatch")
            scores = probabilities[:, 1]
            np.savez_compressed(out / f"{key}-scores.npz", scores=scores)
            report = score_report(labels, scores, days, candidate["selectors"])
            report["daily"] = {
                str(day): score_report(
                    labels[days == day], scores[days == day], days[days == day], candidate["selectors"]
                )
                for day in sorted(set(days.tolist()))
            }
            report["format_breakdown"] = {
                name: score_report(
                    labels[formats == name], scores[formats == name], days[formats == name], candidate["selectors"]
                )
                for name in sorted(set(formats.tolist()))
            }
            result["candidates"][key] = {**candidate, "status": "MEASURED_FROZEN_TRANSFER", "check": report}
            save_json(checkpoint, result)
            print(
                json.dumps(
                    {
                        "stage": "frozen_transfer",
                        "candidate": key,
                        "rows": len(labels),
                        "ap": report["ap"],
                        "fit_calls": 0,
                    }
                )
            )
            del artifact, encoded, probabilities, raw, scores
            gc.collect()
        check_inputs(registration_path, source, evidence_root, registration_sha256)
        pairs = {
            "receiver_bank_local_minus_sender": ("hgb-bank_local", "hgb-sender"),
            "sender_minus_payment": ("hgb-sender", "hgb-payment"),
            "global_minus_bank_local": ("hgb-global", "hgb-bank_local"),
        }
        if registration["currency_ablation"]:
            pairs["sender_currency_minus4_recall_loss"] = ("hgb-sender", "hgb-sender-minus4")
        result["contrasts"] = {
            name: frozen_contrast(
                result["candidates"][a]["check"]["operating_points"]["fpr_001"],
                result["candidates"][b]["check"]["operating_points"]["fpr_001"],
                require_daily_nonnegative=name != "sender_currency_minus4_recall_loss",
            )
            for name, (a, b) in pairs.items()
        }
        if registration["currency_ablation"]:
            dependence = result["contrasts"]["sender_currency_minus4_recall_loss"]
            dependence["dependence_signal"] = dependence.pop("utility_signal")
        result.update(
            status="MEASURED_FROZEN_TRANSFER",
            stage="COMPLETE",
            final_source_producer_runtime_registration_check="PASS",
            primary_strict_gate=result["candidates"]["hgb-bank_local"]["check"]["operating_points"]["strict"][
                "strict_gate"
            ],
            scope="Synthetic same-generator HI-to-LI domain transfer; no independent real-bank or unauthorized-payment quality claim.",
        )
        result["output_pins"] = {p.name: _pin(p) for p in out.iterdir() if p.suffix == ".npz"}
        result["elapsed_wall_s"] = time.perf_counter() - started
        save_json(out / "RESULT.json", result, exclusive=True)
        return result
    except BaseException as exc:
        result.update(
            status="FAILED_RETAINED_EVIDENCE",
            error=f"{type(exc).__name__}: {exc}",
            elapsed_wall_s=time.perf_counter() - started,
        )
        save_json(out / "FAILURE_RECEIPT.json", result, exclusive=True)
        raise
    finally:
        save_json(checkpoint, result)


def _materialize(source, out, result):
    frame = load_transactions(source)
    target = frame.loc[frame["payment_format"].isin(["ACH", "Wire"])].copy()
    target_days = target["timestamp"].dt.day.to_numpy()
    all_labels = target["label"].to_numpy()
    masks = {
        "train": target_days <= 5,
        "validation": (target_days >= 6) & (target_days <= 7),
        "check": target_days >= 8,
    }
    support = {name: [int(mask.sum()), int(all_labels[mask].sum())] for name, mask in masks.items()}
    validate_li_census(
        [len(frame), int(frame["label"].sum())],
        support,
        {str(day): [int((target_days == day).sum()), int(all_labels[target_days == day].sum())] for day in (8, 9, 10)},
    )
    frame = frame.drop(columns=["label"])
    check = masks["check"]
    labels, days = all_labels[check].copy(), target_days[check].copy()
    row_indices = target["row_index"].to_numpy()[check].copy()
    formats = target["payment_format"].to_numpy(dtype=str)[check].copy()
    np.savez_compressed(
        out / "row-mapping.npz",
        labels=labels,
        days=days,
        row_indices=row_indices,
        formats=formats,
        timestamps=target["timestamp"].to_numpy()[check],
    )
    projected, cache = {}, {"row_indices": row_indices}
    for view in ("bank_local", "global"):
        print(json.dumps({"stage": "projecting", "view": view, "history_rows": len(frame)}))
        full = project_features(frame, view)
        np.testing.assert_array_equal(full["row_index"].to_numpy(), target["row_index"].to_numpy())
        projected[view] = full.loc[check].reset_index(drop=True).copy()
        del full
        gc.collect()
    for view in ("payment", "sender"):
        projected[view] = select_features(projected["bank_local"], view)
    for view in VIEWS:
        features = projected[view]
        numeric = [name for name in feature_names(view) if name not in {"payment_currency", "payment_format"}]
        cache[view + "_numeric"] = features[numeric].to_numpy(dtype=float)
        cache[view + "_numeric_names"] = np.asarray(numeric, dtype=str)
        cache[view + "_payment_currency"] = features["payment_currency"].to_numpy(dtype=str)
        cache[view + "_payment_format"] = features["payment_format"].to_numpy(dtype=str)
    np.savez_compressed(out / "features-check.npz", **cache)
    save_json(
        out / "FEATURE_PROVENANCE.json",
        {
            "source_sha256": SOURCE_SHA,
            "windows": WINDOWS,
            "history_rows": len(frame),
            "target_support": support,
            "views": {view: projected[view].attrs for view in VIEWS},
        },
        exclusive=True,
    )
    result["support"] = {"primary_history_rows": len(frame), "target_splits": support, "check_daily": CHECK_DAILY}
    del frame, target, cache
    gc.collect()
    return projected, labels, days, formats


def validate_li_census(primary, splits, daily):
    """Compare actual source support to the already disclosed source census."""
    if primary != [6923826, 3431] or splits != SPLIT_SUPPORT or daily != CHECK_DAILY:
        raise ValueError("LI fixed primary/target/split census mismatch")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    registration = commands.add_parser("register")
    registration.add_argument("--output", required=True)
    registration.add_argument("--evidence-root", required=True)
    registration.add_argument("--source", required=True)
    registration.add_argument("--hi-registration", required=True)
    registration.add_argument("--hi-result", required=True)
    registration.add_argument("--hi-freeze", required=True)
    registration.add_argument("--hi-model-root", required=True)
    registration.add_argument("--currency-ablation-result")
    registration.add_argument("--currency-ablation-registration")
    execution = commands.add_parser("run")
    execution.add_argument("--registration", required=True)
    execution.add_argument("--registration-sha256", required=True)
    execution.add_argument("--source", required=True)
    execution.add_argument("--evidence-root", required=True)
    execution.add_argument("--output", required=True)
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    if command == "register":
        value = register(**args)
        print(
            json.dumps(
                {
                    "status": "REGISTERED",
                    "registration_sha256": file_sha(args["output"]),
                    "candidates": list(value["candidates"]),
                    "fit_calls": 0,
                    "predict_calls": 0,
                }
            )
        )
    else:
        args["registration_path"] = args.pop("registration")
        value = run_registered(**args)
        print(
            json.dumps(
                {
                    "status": value["status"],
                    "fit_calls": value["fit_calls"],
                    "predict_calls": value["predict_calls"],
                    "primary_strict_gate": value["primary_strict_gate"],
                }
            )
        )


if __name__ == "__main__":
    main()
