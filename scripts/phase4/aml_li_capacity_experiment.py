"""Registered cache-only AML-LIC01; import performs no learner or input calls."""

import argparse
import gc
import hashlib
import json
import re
import sys
import time
from copy import deepcopy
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

from scripts.phase4 import aml_li_local_experiment as local  # noqa: E402
from scripts.phase4.aml_prefix import feature_names  # noqa: E402

hi, shared = local.hi, local.shared
RESULT_FILE = "docs/phase4/AML_LI_LOCAL_RESULT.json"
REGISTRATION_FILE = "docs/phase4/AML_LI_LOCAL_REGISTRATION.json"
RESULT_SHA = "3ac56d5e2220c0ba74558d4599a0f2520a1d88984c9be168c1f2ee14753902c2"
BASELINE_REGISTRATION_SHA = "dc201a4ada5c06b194324da3dddc2aa1c6d6fad10ff24d2bb4d0ac30a0b7e875"
INPUT_FILES = {
    "features": "features-sender.npz",
    "mapping": "row-mapping.npz",
    "train": "hgb-li-sender-train.npz",
    "validation": "hgb-li-sender-validation.npz",
    "development-check": "hgb-li-sender-development-check.npz",
}
INPUT_PINS = {
    "features": {"bytes": 32966065, "sha256": "cdc01211b1ae9cc2e6cd60ee390b9489f1cdb0d367579b9cad3791248a5d1225"},
    "mapping": {"bytes": 3058582, "sha256": "c3c1bb6a3516e5a6891de562dd3eb2bbebc00f68e87a8187f94e0c00fd694bbe"},
    "train": {"bytes": 3773140, "sha256": "320b0929f8f9d061273d0d70f33a92cb32a02be68c1c1e778281f457462507f4"},
    "validation": {"bytes": 1510962, "sha256": "1331719d9c57a3f75e2b89e5675679c47d82a62979ac44127ae054a60175bcd3"},
    "development-check": {"bytes": 2155449, "sha256": "a1d1a59a8a641db21578ed631cc56d8d33da3ff3d6a283c97453a2d323bf6f2d"},
}
EXPERIMENT = "AML-LIC01"
KEY = "hgb-li-sender-capacity640"
RECIPE = {**local.hi.RECIPES["hgb"], "max_iter": 640}
PROTOCOL_FILE = "docs/phase4/AML_LI_CAPACITY_PROTOCOL.md"
PROTOCOL_SHA = "4fce6421486cab3e510434bc98174fda025659ce040d726649c3245f7fa549e0"
PIN_FILES = tuple(dict.fromkeys((
    *local.PIN_FILES,
    RESULT_FILE,
    REGISTRATION_FILE,
    PROTOCOL_FILE,
    "scripts/phase4/aml_li_capacity_experiment.py",
    "tests/phase4/test_aml_li_capacity_experiment.py",
)))


def registration_fields(runtime):
    return {
        "schema": "safeflow.aml-li-capacity-registration.v1", "status": "REGISTERED", "experiment": EXPERIMENT,
        "target": local.TARGET, "source": deepcopy(local.SOURCE), "recipe": deepcopy(RECIPE),
        "selectors": deepcopy(local.SELECTORS), "split_support": deepcopy(local.SUPPORT),
        "check_daily": deepcopy(local.DAILY), "features": list(feature_names("sender")), "candidate": KEY,
        "thread_cap": 4, "initial_model_fit_count": 1, "train_ap_role": "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION",
        "test_scope": local.SCOPE, "native_payment_compatible": False,
        "source_parse_calls": 0, "source_projection_calls": 0, "capacity_factor": {"max_iter": [160, 640]},
        "runtime": deepcopy(runtime),
    }


def validate_registration_contract(registration, runtime):
    if any(registration.get(key) != value for key, value in registration_fields(runtime).items()):
        raise ValueError("Registered AML-LIC01 contract or current runtime mismatch")


def input_paths(evidence_root):
    return {role: Path(evidence_root) / "BASELINE_INPUTS" / name for role, name in INPUT_FILES.items()}


def baseline_metadata(inputs, source_pins):
    result = shared._json(ROOT / RESULT_FILE, {"bytes": 103203, "sha256": RESULT_SHA})
    original = shared._json(
        ROOT / REGISTRATION_FILE,
        {"bytes": (ROOT / REGISTRATION_FILE).stat().st_size, "sha256": BASELINE_REGISTRATION_SHA},
    )
    return result, original, validate_baseline_origins(inputs, source_pins, result, original)


def check_registration(registration_path, source, evidence_root, registration_sha256):
    """Admit complete raw registration/source/runtime/producer/origin before decode."""
    if not isinstance(registration_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", registration_sha256):
        raise ValueError("Externally supplied exact registration SHA256 required")
    raw = Path(registration_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != registration_sha256:
        raise ValueError("Registration raw bytes differ from supplied SHA256")
    registration = json.loads(raw.decode("utf-8"))
    imported = {
        "scripts/phase4/aml_prefix.py": feature_names.__code__.co_filename,
        "scripts/phase4/aml_receiver_experiment.py": hi.__file__,
        "scripts/phase4/aml_sender_flow_experiment.py": shared.__file__,
        "scripts/phase4/aml_sender_flow.py": shared.project_sender_flow.__code__.co_filename,
        "scripts/phase4/aml_li_local_experiment.py": local.__file__,
    }
    if any(Path(actual).resolve() != (ROOT / name).resolve() for name, actual in imported.items()):
        raise ValueError("Imported helper source tree mismatch")
    runtime = hi.runtime_manifest()
    summary = {key: value for key, value in runtime.items() if key != "files"}
    validate_registration_contract(registration, summary)
    if not re.fullmatch(r"[0-9a-f]{40}", registration.get("producer_commit", "")):
        raise ValueError("Explicit committed producer required")
    pins, provenance = registration.get("source_pins", {}), registration.get("git_source_provenance", {})
    if set(pins) != set(PIN_FILES) or set(provenance) != set(PIN_FILES) or pins.get(PROTOCOL_FILE) != PROTOCOL_SHA:
        raise ValueError("Incomplete producer or changed accepted protocol")
    for name, digest in pins.items():
        if (
            hi.file_sha(ROOT / name) != digest
            or hi.file_sha(Path(evidence_root) / "producer-snapshot" / name) != digest
            or provenance[name].get("executed_sha256") != digest
        ):
            raise ValueError("Registered current/snapshot producer bytes mismatch")
    inputs = registration.get("inputs", {})
    _, original, descriptor = baseline_metadata(inputs, pins)
    if descriptor != registration.get("baseline") or original["runtime"] != summary:
        raise ValueError("Registered accepted baseline descriptor/runtime mismatch")
    for role, path in input_paths(evidence_root).items():
        hi.validate_source_bytes(path, sha256=inputs[role]["sha256"], size=inputs[role]["bytes"])
    if shared._json(Path(evidence_root) / "SNAPSHOT_MANIFEST.json", registration["snapshot_manifest_pin"]) != {
        "schema": "safeflow.aml-li-capacity-snapshot.v1", "inputs": inputs, "source_pins": pins,
    }:
        raise ValueError("Registered complete snapshot manifest mismatch")
    if shared._json(Path(evidence_root) / "RUNTIME_MANIFEST.json", registration["runtime_manifest_pin"]) != runtime:
        raise ValueError("Registered full runtime snapshot mismatch")
    hi.validate_source_bytes(source, sha256=local.SOURCE["sha256"], size=local.SOURCE["bytes"])
    return registration


def register(output, evidence_root, source, baseline_dir, producer_commit):
    """Snapshot one cache-only capacity packet without decoding NPZ or models."""
    output, evidence = Path(output), Path(evidence_root)
    if any(path.exists() or path.is_symlink() for path in (output, evidence)):
        raise FileExistsError("Registration/evidence already exists; preserve prior bytes")
    evidence.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    ledger = new_ledger("safeflow.aml-li-capacity-registration-receipt.v1")
    checkpoint = evidence / "CHECKPOINT.json"
    hi.save_json(checkpoint, ledger, exclusive=True)
    try:
        source_pins = {name: hi.file_sha(ROOT / name) for name in PIN_FILES}
        if source_pins[PROTOCOL_FILE] != PROTOCOL_SHA:
            raise ValueError("Accepted capacity protocol bytes changed")
        provenance = shared.verify_producer_source(producer_commit, source_pins)
        _, original, baseline = baseline_metadata(INPUT_PINS, source_pins)
        runtime = hi.runtime_manifest()
        summary = {key: value for key, value in runtime.items() if key != "files"}
        if original["runtime"] != summary:
            raise ValueError("Capacity must preserve the accepted LI01 runtime")
        hi.validate_source_bytes(source, sha256=local.SOURCE["sha256"], size=local.SOURCE["bytes"])
        for role, name in INPUT_FILES.items():
            shared._copy_exact(Path(baseline_dir) / name, input_paths(evidence)[role], INPUT_PINS[role])
        for name, digest in source_pins.items():
            shared._copy_exact(
                ROOT / name, evidence / "producer-snapshot" / name,
                {"bytes": (ROOT / name).stat().st_size, "sha256": digest},
            )
        hi.save_json(evidence / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
        hi.save_json(
            evidence / "SNAPSHOT_MANIFEST.json",
            {"schema": "safeflow.aml-li-capacity-snapshot.v1", "inputs": INPUT_PINS, "source_pins": source_pins},
            exclusive=True,
        )
        value = {
            **registration_fields(summary), "registered_date": shared.local_date(), "producer_commit": producer_commit,
            "git_source_provenance": provenance, "source_pins": source_pins, "inputs": deepcopy(INPUT_PINS),
            "baseline": baseline, "runtime_manifest_pin": local.raw_pin(evidence / "RUNTIME_MANIFEST.json"),
            "snapshot_manifest_pin": local.raw_pin(evidence / "SNAPSHOT_MANIFEST.json"),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        hi.save_json(output, value, exclusive=True)
        digest = hi.file_sha(output)
        check_registration(output, source, evidence, digest)
        ledger.update(status="REGISTERED", registration_sha256=digest, producer_commit=producer_commit)
        ledger["elapsed_wall_s"] = time.perf_counter() - started
        local.record_process_peak(ledger)
        hi.save_json(checkpoint, ledger)
        hi.save_json(evidence / "REGISTRATION_RECEIPT.json", ledger, exclusive=True)
        return value
    except BaseException as exc:
        ledger.update(status="FAILED_RETAINED_EVIDENCE", error=f"{type(exc).__name__}: {exc}")
        hi.save_json(evidence / "REGISTRATION_FAILURE_RECEIPT.json", ledger, exclusive=True)
        raise
    finally:
        if ledger["status"] != "REGISTERED":
            ledger["elapsed_wall_s"] = time.perf_counter() - started
            hi.save_json(checkpoint, ledger)


def new_ledger(schema):
    value = local.new_ledger(schema)
    value.update(experiment=EXPERIMENT, source_parse_calls=0, source_projection_calls=0, baseline_model_predict_calls=0)
    value["load_semantics"] = (
        "buffer_read admits owned serialized byte buffers; load decodes verified NPZ/joblib buffers; "
        "raw_read decodes child raw JSON; metadata guard reads and checksum-only source reads are separate"
    )
    return value


def validate_capacity_artifact(artifact, registration_sha256):
    """Validate the new LI640 artifact without adapting any old recipe validator."""
    expected = {
        "schema": "safeflow.external-aml-artifact.v1", "experiment": EXPERIMENT, "candidate": KEY,
        "family": "hgb", "view": "sender", "target": local.TARGET,
        "feature_names": list(feature_names("sender")), "registration_sha256": registration_sha256,
        "source_sha256": local.SOURCE["sha256"], "native_payment_compatible": False,
        "model_class": "HistGradientBoostingClassifier", "recipe": RECIPE, "classes": [0, 1],
    }
    if not isinstance(artifact, dict) or any(artifact.get(key) != value for key, value in expected.items()):
        raise ValueError("New capacity artifact identity/class/source/recipe mismatch")
    model = artifact.get("model")
    if (
        not isinstance(model, HistGradientBoostingClassifier)
        or not np.array_equal(getattr(model, "classes_", None), np.array([0, 1]))
        or any(model.get_params().get(name) != value for name, value in RECIPE.items())
        or not np.array_equal(model.get_params().get("categorical_features"), [False] * 14 + [True] * 2)
        or not callable(getattr(artifact.get("preprocessor"), "transform", None))
    ):
        raise ValueError("New capacity artifact fitted estimator/recipe mismatch")


def reload_check(registration_path, source, evidence_root, registration_sha256, model, sample, raw_features, receipt, pins):
    """Admit the whole packet and every buffer before raw/NPZ/model decoding."""
    started, cpu_started = time.perf_counter(), time.process_time()
    receipt = Path(receipt)
    result = new_ledger("safeflow.aml-li-capacity-reload.v1")
    result.update(new_process=True, stage="ADMISSION", registration_sha256=registration_sha256,
                  source_sha256=local.SOURCE["sha256"], target=local.TARGET)
    hi.save_json(receipt, result, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=receipt)

    try:
        check_registration(registration_path, source, evidence_root, registration_sha256)
        paths = {"model": model, "sample": sample, "raw_features": raw_features}
        if set(pins) != set(paths):
            raise ValueError("Exact model/sample/raw buffer pins required")
        buffers = {
            role: call("buffer_read", shared.load_verified, path, pins[role], lambda stream: stream)
            for role, path in paths.items()
        }
        raw = call("raw_read", json.load, buffers["raw_features"])
        names = list(feature_names("sender"))
        if not isinstance(raw, dict) or set(raw) != {"columns", "data"} or raw["columns"] != names:
            raise ValueError("Reload ordered raw sender16 schema mismatch")
        features = pd.DataFrame(raw["data"], columns=names)
        for name in names:
            column = features[name]
            if name in local.CATEGORIES:
                if not column.map(lambda value: isinstance(value, str) and bool(value)).all():
                    raise ValueError("Reload feature category mismatch")
            elif (
                not pd.api.types.is_numeric_dtype(column)
                or pd.api.types.is_bool_dtype(column)
                or not np.isfinite(column.to_numpy()).all()
            ):
                raise ValueError("Reload finite real numeric features required")
        arrays = call("load", shared.load_arrays, buffers["sample"])
        if (
            set(arrays) != {"encoded", "expected"}
            or not len(features)
            or arrays["encoded"].shape != (len(features), len(names))
            or arrays["encoded"].dtype.kind not in "fiu"
            or np.isinf(arrays["encoded"]).any()
            or arrays["expected"].shape != (len(features),)
            or not np.isfinite(arrays["expected"]).all()
            or ((arrays["expected"] < 0) | (arrays["expected"] > 1)).any()
        ):
            raise ValueError("Reload sample shape/probability mismatch")
        artifact = call("load", joblib.load, buffers["model"])
        validate_capacity_artifact(artifact, registration_sha256)
        result["stage"] = "RAW_PREPROCESSOR_ESTIMATOR_PARITY"
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features)
            np.testing.assert_array_equal(encoded, arrays["encoded"])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
            np.testing.assert_array_equal(scores, arrays["expected"])
        result.update(
            status="PASS", stage="COMPLETE", rows=len(scores), model_sha256=pins["model"]["sha256"],
            sample_sha256=pins["sample"]["sha256"], raw_features_sha256=pins["raw_features"]["sha256"],
            preprocessor_and_estimator_parity=True, whole_packet_admission="PASS",
        )
        return result
    except BaseException as exc:
        result.update(status="FAILED", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        result.update(elapsed_wall_s=time.perf_counter() - started, process_cpu_s=time.process_time() - cpu_started)
        local.record_process_peak(result)
        hi.save_json(receipt, result)


def compare_capacity(mapping, capacity_scores, capacity_selectors, baseline_scores, baseline_selectors):
    """Describe frozen burdens; assess the new candidate's strict gate independently."""
    names = {
        "local": "capacity640", "transfer": "baseline160", "local_strict_gate": "capacity_strict_gate",
        "local_ap": "capacity_ap", "transfer_ap": "baseline_ap",
        "local_threshold": "capacity_threshold", "transfer_threshold": "baseline_threshold",
    }

    def renamed(value):
        return {names.get(key, key): renamed(item) for key, item in value.items()} if isinstance(value, dict) else value

    def comparison(mask):
        subset = {name: values[mask] for name, values in mapping.items()}
        return renamed(local.compare_local_transfer(
            subset, capacity_scores[mask], capacity_selectors, baseline_scores[mask], baseline_selectors
        ))

    capacity_scores, baseline_scores = np.asarray(capacity_scores), np.asarray(baseline_scores)
    output = comparison(np.ones(len(mapping["labels"]), dtype=bool))
    output["format_breakdown"] = {
        str(fmt): comparison(mapping["formats"] == fmt) for fmt in np.unique(mapping["formats"])
    }
    return output


def validate_baseline_origins(inputs, source_pins, result, original):
    """Bind admitted cache/score bytes to accepted raw public LI01 origins."""
    if source_pins.get(RESULT_FILE) != RESULT_SHA or source_pins.get(REGISTRATION_FILE) != BASELINE_REGISTRATION_SHA:
        raise ValueError("Baseline must match accepted published raw LI01 origins")
    local.validate_registration_contract(original, original.get("runtime"))
    if any(source_pins.get(name) != original.get("source_pins", {}).get(name) for name in local.PIN_FILES):
        raise ValueError("Accepted LI01 producer/helper bytes must remain immutable")
    if (
        result.get("schema") != "safeflow.aml-li-local-result.v1"
        or result.get("status") != "MEASURED_DEVELOPMENT_RESULT"
        or result.get("stage") != "COMPLETE"
        or result.get("registration_sha256") != BASELINE_REGISTRATION_SHA
        or result.get("source_sha256") != local.SOURCE["sha256"]
        or result.get("target") != local.TARGET
        or result.get("producer_commit") != original.get("producer_commit")
        or result.get("call_accounting_complete") is not True
        or result.get("fit_calls") != 1
        or result.get("fit_completed_calls") != 1
        or result.get("native_activation") is not False
        or result.get("payment_quality_improved") is not False
        or result.get("final_source_producer_runtime_registration_check") != "PASS"
        or inputs != INPUT_PINS
        or any(result.get("output_pins", {}).get(name) != inputs[role] for role, name in INPUT_FILES.items())
    ):
        raise ValueError("Accepted LI01 result/registration/cache contract mismatch")
    expected_qualification = {
        "status": "PASS", "rows": 299690, "sender_feature_count": 16, "row_order": "EXACT",
        "source_sha256": local.SOURCE["sha256"], "source_bytes": local.SOURCE["bytes"],
        "primary_history_rows": 6923826, "labels_excluded_from_projection": True,
        "actual_source_mapping": "EXACT_ALL_CHECK_ROWS",
    }
    candidate = result.get("candidate", {})
    if (
        result.get("source_qualification") != expected_qualification
        or candidate.get("key") != local.KEY
        or candidate.get("family") != "hgb"
        or candidate.get("view") != "sender"
        or candidate.get("features") != list(feature_names("sender"))
        or candidate.get("status") != "MEASURED_VIEWED_DEVELOPMENT_CHECK"
        or set(candidate.get("selectors", {})) != set(local.SELECTORS)
        or candidate.get("model_pin") != result["output_pins"].get(local.KEY + ".joblib")
        or candidate.get("train_ap_role") != "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION"
    ):
        raise ValueError("Accepted LI01 sender16 qualification/descriptor mismatch")
    return {
        "key": local.KEY, "family": "hgb", "view": "sender",
        "features": list(feature_names("sender")), "recipe": deepcopy(original["recipe"]),
        "selectors": deepcopy(candidate["selectors"]), "model_pin": deepcopy(candidate["model_pin"]),
        "registration_sha256": BASELINE_REGISTRATION_SHA, "source_sha256": local.SOURCE["sha256"],
        "model_load_policy": "NEVER_DESERIALIZE", "model_predict_policy": "NEVER_CALL",
    }


def validate_cached_sender16(cache, mapping):
    """Admit exact ordered cached cells and all five raw mapping arrays."""
    required = {"row_indices", "sender_numeric", "sender_numeric_names", "sender_payment_currency", "sender_payment_format"}
    names = feature_names("sender")
    numeric = [name for name in names if name not in local.CATEGORIES]
    if set(cache) != required or set(mapping) != local.MAPPING_NAMES:
        raise ValueError("Exact sender16 cache and five-array mapping schemas required")
    ids = np.asarray(mapping["row_indices"])
    count = ids.size
    if (
        ids.ndim != 1
        or not count
        or ids.dtype.kind not in "iu"
        or cache["row_indices"].dtype.kind not in "iu"
        or (ids < 0).any()
        or (ids >= 6924049).any()
        or (np.diff(ids.astype(np.int64)) <= 0).any()
        or any(np.asarray(value).shape != (count,) for value in mapping.values())
        or not np.array_equal(cache["row_indices"], ids)
    ):
        raise ValueError("Complete source row identity/order mismatch")
    if (
        cache["sender_numeric"].shape != (count, len(numeric))
        or cache["sender_numeric"].dtype.kind not in "fiu"
        or not np.array_equal(cache["sender_numeric_names"], np.asarray(numeric))
        or any(cache["sender_" + name].shape != (count,) for name in local.CATEGORIES)
        or any(mapping[name].dtype.kind not in "iu" for name in ("labels", "days"))
    ):
        raise ValueError("Exact ordered numeric cells/categories or integer truth/day required")
    features = pd.DataFrame(cache["sender_numeric"], columns=numeric)
    for category in local.CATEGORIES:
        features[category] = cache["sender_" + category]
    features = features.loc[:, names]
    projected = features.copy()
    projected.insert(0, "row_index", ids)
    projected.attrs["view"] = "sender"
    check = mapping["days"] >= 8
    check_cache = {
        key: value if key == "sender_numeric_names" else value[check]
        for key, value in cache.items()
    }
    local.validate_check_parity(projected, mapping, check_cache, {key: value[check] for key, value in mapping.items()})
    days = mapping["days"]
    return features, {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-check": days >= 8}


def validate_cached_census(mapping):
    days, labels, formats = (mapping[name] for name in ("days", "labels", "formats"))
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-check": days >= 8}
    support = {name: [int(mask.sum()), int(labels[mask].sum())] for name, mask in masks.items()}
    daily = {str(day): [int((days == day).sum()), int(labels[days == day].sum())] for day in (8, 9, 10)}
    check = masks["development-check"]
    by_format = {
        fmt: [int((check & (formats == fmt)).sum()), int(labels[check & (formats == fmt)].sum())]
        for fmt in ("ACH", "Wire")
    }
    if support != local.SUPPORT or daily != local.DAILY or by_format != {"ACH": [235116, 793], "Wire": [64574, 0]}:
        raise ValueError("Complete LI target/split/day/format cache census mismatch")
    return {"split_support": support, "check_daily": daily, "check_formats": by_format}


def qualify_saved_scores(mapping, masks, arrays, published, selectors):
    """Reproduce every accepted score report without accessing an old model."""
    scores, reports = {}, {}
    for role, mask in masks.items():
        packet = arrays[role]
        values = np.asarray(packet.get("scores"))
        if (
            set(packet) != {"scores"} or values.shape != (int(mask.sum()),) or values.dtype.kind not in "fiu"
            or not np.isfinite(values).all() or ((values < 0) | (values > 1)).any()
        ):
            raise ValueError("Complete finite baseline score schema/shape/range mismatch")
        report = local.full_report(mapping, mask, values, selectors)
        if report != published.get("candidate", {}).get(role):
            raise ValueError("Saved baseline scores differ from accepted report")
        scores[role], reports[role] = values, report
    if reports["train"]["ap"] != published["candidate"].get("train_ap"):
        raise ValueError("Accepted diagnostic train AP differs from saved score report")
    return {"scores": scores, "reports": reports}


def materialize_dataset(evidence_root, registration, result, checkpoint):
    """Admit all five raw buffers before NPZ decode; use only retained inputs."""
    published, _, descriptor = baseline_metadata(registration["inputs"], registration["source_pins"])

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=checkpoint)

    buffers = {
        role: call("buffer_read", shared.load_verified, path, registration["inputs"][role], lambda stream: stream)
        for role, path in input_paths(evidence_root).items()
    }
    arrays = {role: call("load", shared.load_arrays, stream) for role, stream in buffers.items()}
    features, masks = validate_cached_sender16(arrays["features"], arrays["mapping"])
    mapping = arrays["mapping"]
    census = validate_cached_census(mapping)
    baseline = qualify_saved_scores(mapping, masks, arrays, published, descriptor["selectors"])
    baseline["descriptor"] = descriptor
    result["cache_qualification"] = {
        "status": "PASS", "rows": len(features), "sender_feature_count": 16, "row_order": "EXACT",
        "five_mapping_arrays": "COMPLETE_PRIMARY_TARGET", "saved_baseline_reports": "EXACT_ALL_THREE_SPLITS",
        "origin_registration_sha256": BASELINE_REGISTRATION_SHA, "origin_result_sha256": RESULT_SHA,
        "inputs": deepcopy(registration["inputs"]), **census,
    }
    return features, mapping, masks, baseline


def require_child_reload(result, candidate, child, registration_sha256, pins, rows):
    receipt = candidate.get("reload", {})
    identity = {
        "schema": "safeflow.aml-li-capacity-reload.v1", "experiment": EXPERIMENT, "new_process": True,
        "registration_sha256": registration_sha256, "model_sha256": pins["model"]["sha256"],
        "sample_sha256": pins["sample"]["sha256"], "raw_features_sha256": pins["raw_features"]["sha256"],
        "rows": rows, "preprocessor_and_estimator_parity": True, "whole_packet_admission": "PASS",
        "call_accounting_complete": True, "stage": "COMPLETE",
        "source_sha256": local.SOURCE["sha256"], "target": local.TARGET,
        "baseline_model_load_calls": 0, "baseline_model_predict_calls": 0,
        "source_parse_calls": 0, "source_projection_calls": 0,
    }
    counts = {"fit": 0, "preprocess_fit": 0, "predict": 1, "transform": 1,
              "load": 2, "buffer_read": 3, "raw_read": 1, "reload_process": 0}
    complete = all(
        receipt.get(kind + "_calls") == expected == receipt.get(kind + "_completed_calls")
        and receipt.get("calls", {}).get(kind, {}).get("attempted") == expected
        and receipt.get("calls", {}).get(kind, {}).get("completed") == expected
        for kind, expected in counts.items()
    )
    if receipt.get("status") == "PASS" and (not complete or any(receipt.get(k) != v for k, v in identity.items())):
        result["call_accounting_complete"] = False
        candidate["reload_child_accounting"] = "UNKNOWN_NO_VALID_RECEIPT"
    if child.returncode != 0 or receipt.get("status") != "PASS" or not result["call_accounting_complete"]:
        raise RuntimeError("Capacity raw-feature reload failed; retained child evidence")


def run_registered(registration_path, source, output, evidence_root, registration_sha256):
    """One fixed capacity fit; saved baselines stay model-free and descriptive."""
    started, cpu_started = time.perf_counter(), time.process_time()
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    result = new_ledger("safeflow.aml-li-capacity-result.v1")
    result.update(
        stage="ADMISSION", registration_sha256=registration_sha256, source_sha256=local.SOURCE["sha256"],
        target=local.TARGET, test_scope=local.SCOPE, native_activation=False, payment_quality_improved=False,
        capacity_factor={"max_iter": [160, 640]},
    )
    checkpoint = out / "CHECKPOINT.json"
    hi.save_json(checkpoint, result, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=checkpoint)

    try:
        registration = check_registration(registration_path, source, evidence_root, registration_sha256)
        result.update(producer_commit=registration["producer_commit"], stage="QUALIFYING_RETAINED_CACHE_AND_SCORES")
        features, mapping, masks, baseline = materialize_dataset(evidence_root, registration, result, checkpoint)
        local.save_arrays(out / "row-mapping.npz", **mapping)
        hi.save_json(
            out / "FEATURE_PROVENANCE.json",
            {"source": local.SOURCE, "cached_origin_registration_sha256": BASELINE_REGISTRATION_SHA,
             "cached_origin_result_sha256": RESULT_SHA, "inputs": registration["inputs"],
             "feature_names": list(feature_names("sender")), "labels_excluded_from_inputs": True,
             "source_parse_calls": 0, "source_projection_calls": 0, "native_payment_compatible": False},
            exclusive=True,
        )
        result["baseline"] = {"descriptor": baseline["descriptor"], **baseline["reports"]}
        candidate = {
            "key": KEY, "family": "hgb", "view": "sender", "features": list(feature_names("sender")),
            "recipe": deepcopy(registration["recipe"]), "status": "PREPARING",
            "train_ap_role": registration["train_ap_role"],
        }
        result.update(candidate=candidate, stage="FITTING_TRAIN_ONLY")
        preprocessor, categorical = hi._preprocessor(features, "hgb")
        model = HistGradientBoostingClassifier(**registration["recipe"], categorical_features=categorical)
        with threadpool_limits(limits=registration["thread_cap"]):
            train = call("preprocess_fit", preprocessor.fit_transform, features.loc[masks["train"]])
            fit_start, fit_cpu = time.perf_counter(), time.process_time()
            try:
                call("fit", model.fit, train, mapping["labels"][masks["train"]])
            finally:
                candidate.update(fit_wall_s=time.perf_counter() - fit_start, fit_cpu_s=time.process_time() - fit_cpu)
            train_scores = call("predict", shared.probability_scores, model, train)
            candidate["train_ap"] = float(average_precision_score(mapping["labels"][masks["train"]], train_scores))
            local.save_arrays(out / f"{KEY}-train.npz", scores=train_scores)
            del train
            validation = call("transform", preprocessor.transform, features.loc[masks["validation"]])
            validation_scores = call("predict", shared.probability_scores, model, validation)
        selectors = {
            name: hi.select_operating_point(mapping["labels"][masks["validation"]], validation_scores,
                                            mapping["days"][masks["validation"]], **params)
            for name, params in registration["selectors"].items()
        }
        artifact = {
            "schema": "safeflow.external-aml-artifact.v1", "experiment": EXPERIMENT, "candidate": KEY,
            "family": "hgb", "view": "sender", "target": local.TARGET, "feature_names": candidate["features"],
            "model": model, "preprocessor": preprocessor, "registration_sha256": registration_sha256,
            "source_sha256": local.SOURCE["sha256"], "native_payment_compatible": False,
            "model_class": "HistGradientBoostingClassifier", "recipe": deepcopy(registration["recipe"]),
            "classes": [int(value) for value in model.classes_],
        }
        validate_capacity_artifact(artifact, registration_sha256)
        model_path = out / f"{KEY}.joblib"
        with model_path.open("xb") as stream:
            joblib.dump(artifact, stream, compress=1)
        local.save_arrays(out / f"{KEY}-validation.npz", scores=validation_scores)
        candidate.update(
            model_pin=local.raw_pin(model_path), selectors=selectors,
            train=local.full_report(mapping, masks["train"], train_scores, selectors),
            validation=local.full_report(mapping, masks["validation"], validation_scores, selectors),
        )
        result["comparisons"] = {
            role: compare_capacity({name: values[masks[role]] for name, values in mapping.items()},
                                   scores, selectors, baseline["scores"][role], baseline["descriptor"]["selectors"])
            for role, scores in (("train", train_scores), ("validation", validation_scores))
        }
        sample_ids = np.unique(
            np.r_[np.arange(min(32, len(validation))), np.flatnonzero(mapping["labels"][masks["validation"]])[:32]]
        )
        sample, raw, receipt = (out / f"{KEY}-reload-{suffix}" for suffix in ("sample.npz", "raw.json", "receipt.json"))
        local.save_arrays(sample, encoded=validation[sample_ids], expected=validation_scores[sample_ids])
        raw_frame = features.loc[masks["validation"]].iloc[sample_ids]
        hi.save_json(raw, {"columns": list(raw_frame.columns), "data": raw_frame.to_numpy().tolist()}, exclusive=True)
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
        child = hi.run_reload_process(result, candidate, args, receipt, out / f"{KEY}-reload.stdout.log",
                                      out / f"{KEY}-reload.stderr.log", checkpoint)
        require_child_reload(result, candidate, child, registration_sha256, pins, len(sample_ids))
        del artifact, model, preprocessor, validation, validation_scores, train_scores, raw_frame
        gc.collect()
        candidate["status"] = "VALIDATION_COMPLETE"
        result.update(status="VALIDATION_FROZEN_BEFORE_TEST", stage="VALIDATION_FROZEN_BEFORE_TEST")
        freeze_path = out / "VALIDATION_FREEZE.json"
        hi.save_json(freeze_path, result, exclusive=True)
        freeze_sha = hi.file_sha(freeze_path)
        result["validation_freeze_sha256"] = freeze_sha
        check_registration(registration_path, source, evidence_root, registration_sha256)
        result["stage"] = "SCORING_VIEWED_DEVELOPMENT_CHECK"
        model_buffer = call("buffer_read", shared.load_verified, model_path, candidate["model_pin"], lambda stream: stream)
        artifact = call("load", joblib.load, model_buffer)
        validate_capacity_artifact(artifact, registration_sha256)
        with threadpool_limits(limits=registration["thread_cap"]):
            encoded = call("transform", artifact["preprocessor"].transform, features.loc[masks["development-check"]])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
        local.save_arrays(out / f"{KEY}-development-check.npz", scores=scores)
        candidate["development-check"] = local.full_report(mapping, masks["development-check"], scores, selectors)
        result["comparisons"]["development-check"] = compare_capacity(
            {name: values[masks["development-check"]] for name, values in mapping.items()}, scores, selectors,
            baseline["scores"]["development-check"], baseline["descriptor"]["selectors"],
        )
        del artifact, model_buffer, encoded, features
        gc.collect()
        check_registration(registration_path, source, evidence_root, registration_sha256)
        if hi.file_sha(freeze_path) != freeze_sha or local.raw_pin(model_path) != candidate["model_pin"]:
            raise ValueError("Frozen validation/model bytes changed during check")
        candidate["status"] = "MEASURED_VIEWED_DEVELOPMENT_CHECK"
        result.update(
            status="MEASURED_DEVELOPMENT_RESULT", stage="COMPLETE",
            final_source_producer_runtime_registration_check="PASS",
            primary_strict_gate=result["comparisons"]["development-check"]["capacity_strict_gate"],
            elapsed_wall_s=time.perf_counter() - started, parent_cpu_s=time.process_time() - cpu_started,
        )
        result["output_pins"] = {
            path.name: local.raw_pin(path) for path in out.iterdir() if path.name != "CHECKPOINT.json"
        }
        local.record_process_peak(result)
        hi.save_json(checkpoint, result)
        hi.save_json(out / "RESULT.json", result, exclusive=True)
        return result
    except BaseException as exc:
        result.update(status="FAILED_RETAINED_EVIDENCE", error=f"{type(exc).__name__}: {exc}",
                      elapsed_wall_s=time.perf_counter() - started, parent_cpu_s=time.process_time() - cpu_started)
        if result.get("candidate", {}).get("reload_child_accounting") in {
            "PARTIAL_INTERRUPTED_RECEIPT", "UNKNOWN_NO_VALID_RECEIPT",
        }:
            result["candidate"]["reload_call_outcome"] = "UNKNOWN"
        local.record_process_peak(result)
        hi.save_json(out / "FAILURE_RECEIPT.json", result, exclusive=True)
        raise
    finally:
        if result["status"] != "MEASURED_DEVELOPMENT_RESULT":
            hi.save_json(checkpoint, result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    registration = commands.add_parser("register")
    for name in ("output", "evidence-root", "source", "baseline-dir", "producer-commit"):
        registration.add_argument("--" + name, required=True)
    run, reload = commands.add_parser("run"), commands.add_parser("reload-check")
    for command in (run, reload):
        for name in ("registration", "source", "evidence-root", "registration-sha256"):
            command.add_argument("--" + name, required=True)
    run.add_argument("--output", required=True)
    reload.add_argument("--receipt", required=True)
    for name in ("model", "sample", "raw-features"):
        reload.add_argument("--" + name, required=True)
        reload.add_argument("--" + name + "-sha256", required=True)
        reload.add_argument("--" + name + "-bytes", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "register":
        value = register(args.output, args.evidence_root, args.source, args.baseline_dir, args.producer_commit)
    elif args.command == "run":
        value = run_registered(args.registration, args.source, args.output, args.evidence_root, args.registration_sha256)
    else:
        pins = {role: {"sha256": getattr(args, role + "_sha256"), "bytes": getattr(args, role + "_bytes")}
                for role in ("model", "sample", "raw_features")}
        value = reload_check(args.registration, args.source, args.evidence_root, args.registration_sha256,
                             args.model, args.sample, args.raw_features, args.receipt, pins)
    print(json.dumps({"status": value["status"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
