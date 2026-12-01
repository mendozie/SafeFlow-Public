"""Registered LI-local sender16 diagnostic; import makes no learner calls."""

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

from scripts.phase4 import aml_receiver_experiment as hi  # noqa: E402
from scripts.phase4 import aml_sender_flow_experiment as shared  # noqa: E402
from scripts.phase4.aml_prefix import feature_names, load_transactions, project_features  # noqa: E402

MAPPING_NAMES = {"row_indices", "labels", "days", "formats", "timestamps"}
CATEGORIES = {"payment_currency", "payment_format"}
TARGET = "synthetic laundering among primary ACH/Wire"
SOURCE = {
    "version": 8,
    "file": "LI-Small_Trans.csv",
    "bytes": 650422357,
    "sha256": "f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d",
}
SUPPORT = {"train": [520885, 1137], "validation": [204350, 547], "development-check": [299690, 793]}
DAILY = {"8": [102379, 292], "9": [148832, 255], "10": [48479, 246]}
RESULT_FILE = "docs/phase4/AML_TRANSFER_RESULT.json"
REGISTRATION_FILE = "docs/phase4/AML_TRANSFER_REGISTRATION.json"
RESULT_SHA = "6ae04a9f4a8af8c528537c420ca2df73c2bf6247b2b1dd193b1f75f8a822e736"
TRANSFER_REGISTRATION_SHA = "5c91a26347eb0ded27f1ed9212d1bb52c382f1970bdc7bdace7d1e924d431200"
INPUT_FILES = {"features": "features-check.npz", "mapping": "row-mapping.npz", "scores": "hgb-sender-scores.npz"}
SELECTORS = {"fpr_001": {"fpr_max": 0.001, "precision_min": 0.0}, "strict": {"fpr_max": 0.005, "precision_min": 0.5}}
KEY = "hgb-li-sender"
SCOPE = "Viewed HI/LI synthetic development diagnostic; no protected final or native fraud qualification"
PIN_FILES = (
    *hi.PIN_FILES,
    "scripts/phase4/aml_sender_flow_experiment.py",
    "tests/phase4/test_aml_sender_flow_experiment.py",
    "scripts/phase4/aml_sender_flow.py",
    "tests/phase4/test_aml_sender_flow.py",
    "scripts/phase4/aml_li_local_experiment.py",
    "tests/phase4/test_aml_li_local_experiment.py",
    "docs/phase4/AML_LI_LOCAL_PROTOCOL.md",
    RESULT_FILE,
    REGISTRATION_FILE,
)


def validate_baseline_origins(inputs, source_pins, result, original):
    """Require accepted published origins rather than consistent local packets."""
    if source_pins.get(RESULT_FILE) != RESULT_SHA or source_pins.get(REGISTRATION_FILE) != TRANSFER_REGISTRATION_SHA:
        raise ValueError("Baseline must match accepted published raw origins")
    if (
        result.get("schema") != "safeflow.aml-transfer-result.v1"
        or result.get("status") != "MEASURED_FROZEN_TRANSFER"
        or result.get("registration_sha256") != TRANSFER_REGISTRATION_SHA
        or result.get("producer_commit") != original.get("producer_commit")
        or result.get("source_sha256") != SOURCE["sha256"]
        or result.get("target") != TARGET
        or result.get("native_payment_compatible") is not False
        or result.get("fit_calls") != 0
        or result.get("final_source_producer_runtime_registration_check") != "PASS"
        or original.get("schema") != "safeflow.aml-transfer-registration.v1"
        or original.get("source") != SOURCE
        or original.get("fit_allowed") is not False
        or original.get("retuning_allowed") is not False
        or result.get("input_pins") != original.get("inputs")
    ):
        raise ValueError("Accepted transfer result/registration contract mismatch")
    if set(inputs) != set(INPUT_FILES) or any(
        inputs[role] != result["output_pins"][name] for role, name in INPUT_FILES.items()
    ):
        raise ValueError("Baseline buffers differ from accepted published output pins")
    expected_support = {
        "primary_history_rows": 6923826,
        "target_splits": {
            "train": SUPPORT["train"],
            "validation": SUPPORT["validation"],
            "check": SUPPORT["development-check"],
        },
        "check_daily": DAILY,
    }
    if result.get("support") != expected_support:
        raise ValueError("Accepted transfer support mismatch")
    baseline, registered = result["candidates"]["hgb-sender"], original["candidates"]["hgb-sender"]
    fields = ("family", "view", "features", "registration_sha256", "source_sha256", "model_sha256", "selectors")
    if any(baseline.get(name) != registered.get(name) for name in fields) or (
        baseline["family"] != "hgb"
        or baseline["view"] != "sender"
        or baseline["features"] != list(feature_names("sender"))
        or set(baseline["selectors"]) != set(SELECTORS)
    ):
        raise ValueError("Accepted frozen sender16 descriptor mismatch")
    return {
        "key": "hgb-sender",
        **{name: deepcopy(baseline[name]) for name in fields},
        "model_load_policy": "NEVER_DESERIALIZE",
    }


def validate_registration_contract(registration, runtime):
    """Reject contract drift before admitted buffers or learners are opened."""
    expected = {
        "schema": "safeflow.aml-li-local-registration.v1",
        "status": "REGISTERED",
        "target": TARGET,
        "source": SOURCE,
        "recipe": hi.RECIPES["hgb"],
        "selectors": SELECTORS,
        "split_support": SUPPORT,
        "check_daily": DAILY,
        "features": list(feature_names("sender")),
        "candidate": KEY,
        "thread_cap": 4,
        "initial_model_fit_count": 1,
        "train_ap_role": "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION",
        "test_scope": SCOPE,
        "native_payment_compatible": False,
    }
    if any(registration.get(key) != value for key, value in expected.items()):
        raise ValueError("Registered LI-local contract mismatch")
    if registration.get("runtime") != runtime:
        raise ValueError("Registered current runtime mismatch")


def raw_pin(path):
    path = Path(path)
    return {"bytes": path.stat().st_size, "sha256": hi.file_sha(path)}


def new_ledger(schema):
    value = shared.new_ledger(schema)
    value["calls"]["buffer_read"] = {"attempted": 0, "completed": 0, "wall_s": 0.0}
    value["buffer_read_calls"] = value["buffer_read_completed_calls"] = 0
    value["load_semantics"] += "; child buffer_read verifies all three raw buffers before decoder load/raw_read"
    return value


def baseline_paths(evidence_root):
    return {role: Path(evidence_root) / "BASELINE_INPUTS" / name for role, name in INPUT_FILES.items()}


def baseline_metadata(inputs, source_pins):
    values = [
        shared._json(ROOT / name, {"bytes": (ROOT / name).stat().st_size, "sha256": digest})
        for name, digest in ((RESULT_FILE, RESULT_SHA), (REGISTRATION_FILE, TRANSFER_REGISTRATION_SHA))
    ]
    return values[0], validate_baseline_origins(inputs, source_pins, *values)


def check_registration(registration_path, source, evidence_root, registration_sha256):
    """Verify the whole packet before NPZ reads, deserialization or fitting."""
    if not isinstance(registration_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", registration_sha256):
        raise ValueError("Externally supplied exact registration SHA256 required")
    raw = Path(registration_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != registration_sha256:
        raise ValueError("Registration raw bytes differ from supplied SHA256")
    registration = json.loads(raw.decode("utf-8"))
    imported = {
        "scripts/phase4/aml_prefix.py": project_features.__code__.co_filename,
        "scripts/phase4/aml_receiver_experiment.py": hi.__file__,
        "scripts/phase4/aml_sender_flow_experiment.py": shared.__file__,
    }
    if any(Path(actual).resolve() != (ROOT / name).resolve() for name, actual in imported.items()):
        raise ValueError("Imported helper source tree mismatch")
    runtime = hi.runtime_manifest()
    validate_registration_contract(registration, {key: value for key, value in runtime.items() if key != "files"})
    if not re.fullmatch(r"[0-9a-f]{40}", registration.get("producer_commit", "")):
        raise ValueError("Explicit committed producer required")
    source_pins, provenance = registration.get("source_pins", {}), registration.get("git_source_provenance", {})
    if set(source_pins) != set(PIN_FILES) or set(provenance) != set(PIN_FILES):
        raise ValueError("Incomplete registered producer source set")
    for name, digest in source_pins.items():
        if (
            hi.file_sha(ROOT / name) != digest
            or hi.file_sha(Path(evidence_root) / "producer-snapshot" / name) != digest
            or provenance[name].get("executed_sha256") != digest
        ):
            raise ValueError("Registered current/snapshot producer bytes mismatch")
    inputs = registration.get("inputs", {})
    _, descriptor = baseline_metadata(inputs, source_pins)
    if descriptor != registration.get("baseline"):
        raise ValueError("Registered accepted baseline descriptor mismatch")
    for role, path in baseline_paths(evidence_root).items():
        hi.validate_source_bytes(path, sha256=inputs[role]["sha256"], size=inputs[role]["bytes"])
    manifest = shared._json(Path(evidence_root) / "SNAPSHOT_MANIFEST.json", registration["snapshot_manifest_pin"])
    if manifest != {"schema": "safeflow.aml-li-local-snapshot.v1", "inputs": inputs, "source_pins": source_pins}:
        raise ValueError("Registered complete snapshot manifest mismatch")
    if shared._json(Path(evidence_root) / "RUNTIME_MANIFEST.json", registration["runtime_manifest_pin"]) != runtime:
        raise ValueError("Registered full runtime snapshot mismatch")
    hi.validate_source_bytes(source, sha256=SOURCE["sha256"], size=SOURCE["bytes"])
    return registration


def register(output, evidence_root, source, transfer_dir, producer_commit):
    """Create a fresh immutable packet; no baseline arrays or models are loaded."""
    started = time.perf_counter()
    output, evidence = Path(output), Path(evidence_root)
    if any(path.exists() or path.is_symlink() for path in (output, evidence)):
        raise FileExistsError("Registration/evidence already exists; preserve prior bytes")
    evidence.mkdir(parents=True, exist_ok=False)
    ledger = new_ledger("safeflow.aml-li-local-registration-receipt.v1")
    checkpoint = evidence / "CHECKPOINT.json"
    hi.save_json(checkpoint, ledger, exclusive=True)
    try:
        source_pins = {name: hi.file_sha(ROOT / name) for name in PIN_FILES}
        provenance = shared.verify_producer_source(producer_commit, source_pins)
        accepted = shared._json(
            ROOT / RESULT_FILE, {"bytes": (ROOT / RESULT_FILE).stat().st_size, "sha256": RESULT_SHA}
        )
        inputs = {role: deepcopy(accepted["output_pins"][name]) for role, name in INPUT_FILES.items()}
        _, baseline = baseline_metadata(inputs, source_pins)
        runtime = hi.runtime_manifest()
        hi.validate_source_bytes(source, sha256=SOURCE["sha256"], size=SOURCE["bytes"])
        for role, name in INPUT_FILES.items():
            shared._copy_exact(Path(transfer_dir) / name, baseline_paths(evidence)[role], inputs[role])
        for name, digest in source_pins.items():
            shared._copy_exact(
                ROOT / name,
                evidence / "producer-snapshot" / name,
                {"bytes": (ROOT / name).stat().st_size, "sha256": digest},
            )
        hi.save_json(evidence / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
        hi.save_json(
            evidence / "SNAPSHOT_MANIFEST.json",
            {"schema": "safeflow.aml-li-local-snapshot.v1", "inputs": inputs, "source_pins": source_pins},
            exclusive=True,
        )
        value = {
            "schema": "safeflow.aml-li-local-registration.v1",
            "status": "REGISTERED",
            "registered_date": shared.local_date(),
            "producer_commit": producer_commit,
            "git_source_provenance": provenance,
            "source_pins": source_pins,
            "source": SOURCE,
            "inputs": inputs,
            "baseline": baseline,
            "target": TARGET,
            "recipe": hi.RECIPES["hgb"],
            "selectors": SELECTORS,
            "split_support": SUPPORT,
            "check_daily": DAILY,
            "features": list(feature_names("sender")),
            "candidate": KEY,
            "thread_cap": 4,
            "initial_model_fit_count": 1,
            "train_ap_role": "IN_SAMPLE_DIAGNOSTIC_NEVER_SELECTION",
            "test_scope": SCOPE,
            "native_payment_compatible": False,
            "runtime": {key: value for key, value in runtime.items() if key != "files"},
            "runtime_manifest_pin": raw_pin(evidence / "RUNTIME_MANIFEST.json"),
            "snapshot_manifest_pin": raw_pin(evidence / "SNAPSHOT_MANIFEST.json"),
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        hi.save_json(output, value, exclusive=True)
        check_registration(output, source, evidence, hi.file_sha(output))
        ledger.update(
            status="REGISTERED",
            registration_sha256=hi.file_sha(output),
            producer_commit=producer_commit,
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


def validate_census(frame, mapping):
    primary = [len(frame), int(frame["label"].sum())]
    days, labels = mapping["days"], mapping["labels"]
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-check": days >= 8}
    support = {name: [int(mask.sum()), int(labels[mask].sum())] for name, mask in masks.items()}
    daily = {str(day): [int((days == day).sum()), int(labels[days == day].sum())] for day in (8, 9, 10)}
    check = masks["development-check"]
    formats = {
        str(fmt): [
            int((check & (mapping["formats"] == fmt)).sum()),
            int(labels[check & (mapping["formats"] == fmt)].sum()),
        ]
        for fmt in ("ACH", "Wire")
    }
    if (
        primary != [6923826, 3431]
        or support != SUPPORT
        or daily != DAILY
        or formats != {"ACH": [235116, 793], "Wire": [64574, 0]}
    ):
        raise ValueError("LI fixed primary/target/split/day/format census mismatch")
    return masks


def materialize_dataset(source, evidence_root, registration, result, checkpoint):
    """Use fully admitted NPZ buffers, then qualify all source-projected check rows."""
    paths = baseline_paths(evidence_root)
    arrays = {
        role: hi.measured_call(
            result,
            "load",
            shared.load_verified,
            path,
            registration["inputs"][role],
            shared.load_arrays,
            checkpoint_path=checkpoint,
        )
        for role, path in paths.items()
    }
    published, baseline = baseline_metadata(registration["inputs"], registration["source_pins"])
    if set(arrays["scores"]) != {"scores"}:
        raise ValueError("Exact accepted baseline score array required")
    started = time.perf_counter()
    frame = load_transactions(source)
    result["source_csv_load_wall_s"] = time.perf_counter() - started
    target = frame.loc[frame["payment_format"].isin(["ACH", "Wire"])]
    mapping = {
        "row_indices": target["row_index"].to_numpy().copy(),
        "labels": target["label"].to_numpy().copy(),
        "days": target["timestamp"].dt.day.to_numpy(),
        "formats": target["payment_format"].to_numpy(dtype=str),
        "timestamps": target["timestamp"].to_numpy().copy(),
    }
    masks = validate_census(frame, mapping)
    started = time.perf_counter()
    projected = project_features(frame.drop(columns=["label"]), "sender")
    result["projection_wall_s"] = time.perf_counter() - started
    parity = validate_check_parity(projected, mapping, arrays["features"], arrays["mapping"])
    parity.update(
        source_sha256=SOURCE["sha256"],
        source_bytes=SOURCE["bytes"],
        primary_history_rows=len(frame),
        labels_excluded_from_projection=True,
        actual_source_mapping="EXACT_ALL_CHECK_ROWS",
    )
    result["source_qualification"] = parity
    scores = arrays["scores"]["scores"]
    report = full_report(mapping, masks["development-check"], scores, baseline["selectors"])
    if report != published["candidates"]["hgb-sender"]["check"]:
        raise ValueError("Accepted saved baseline scores differ from published measurement")
    hi.save_json(Path(checkpoint).parent / "BASELINE_PARITY.json", parity, exclusive=True)
    del frame, target, arrays
    gc.collect()
    return projected, mapping, masks, {"descriptor": baseline, "report": report, "scores": scores}


def validate_li_artifact(artifact, registration_sha256):
    expected = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": "hgb",
        "view": "sender",
        "target": TARGET,
        "feature_names": list(feature_names("sender")),
        "registration_sha256": registration_sha256,
        "source_sha256": SOURCE["sha256"],
        "native_payment_compatible": False,
        "model_class": "HistGradientBoostingClassifier",
        "recipe": hi.RECIPES["hgb"],
        "classes": [0, 1],
    }
    if not isinstance(artifact, dict) or any(artifact.get(name) != value for name, value in expected.items()):
        raise ValueError("New LI sender16 artifact identity/class/source mismatch")


def reload_check(
    registration_path, source, evidence_root, registration_sha256, model, sample, raw_features, receipt, pins
):
    """Whole packet admission precedes every verified buffer and deserializer."""
    receipt = Path(receipt)
    result = new_ledger("safeflow.aml-li-local-reload.v1")
    result.update(new_process=True, stage="ADMISSION", registration_sha256=registration_sha256)
    hi.save_json(receipt, result, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=receipt)

    try:
        check_registration(registration_path, source, evidence_root, registration_sha256)
        paths = {"model": model, "sample": sample, "raw_features": raw_features}
        if set(pins) != set(paths):
            raise ValueError("Exact model/sample/raw pins required")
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
            values = features[name]
            if name in CATEGORIES:
                if not values.map(lambda value: isinstance(value, str) and bool(value)).all():
                    raise ValueError("Reload feature category mismatch")
            elif not pd.api.types.is_numeric_dtype(values) or not np.isfinite(values.to_numpy()).all():
                raise ValueError("Reload finite numeric feature required")
        arrays = call("load", shared.load_arrays, buffers["sample"])
        if (
            set(arrays) != {"encoded", "expected"}
            or not len(features)
            or arrays["encoded"].ndim != 2
            or arrays["encoded"].shape[0] != len(features)
            or arrays["expected"].shape != (len(features),)
        ):
            raise ValueError("Reload sample shape mismatch")
        artifact = call("load", joblib.load, buffers["model"])
        validate_li_artifact(artifact, registration_sha256)
        result["stage"] = "RAW_PREPROCESSOR_ESTIMATOR_PARITY"
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features)
            np.testing.assert_array_equal(encoded, arrays["encoded"])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
            np.testing.assert_array_equal(scores, arrays["expected"])
        result.update(
            status="PASS",
            stage="COMPLETE",
            rows=len(scores),
            model_sha256=pins["model"]["sha256"],
            sample_sha256=pins["sample"]["sha256"],
            raw_features_sha256=pins["raw_features"]["sha256"],
            preprocessor_and_estimator_parity=True,
            whole_packet_admission="PASS",
        )
        return result
    except BaseException as exc:
        result.update(status="FAILED", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        record_process_peak(result)
        hi.save_json(receipt, result)


def run_registered(registration_path, source, output, evidence_root, registration_sha256):
    """One LI fit and validation freeze; old models are never loaded or called."""
    started = time.perf_counter()
    out = Path(output)
    out.mkdir(parents=True, exist_ok=False)
    result = new_ledger("safeflow.aml-li-local-result.v1")
    result.update(
        stage="ADMISSION",
        registration_sha256=registration_sha256,
        source_sha256=SOURCE["sha256"],
        target=TARGET,
        test_scope=SCOPE,
        native_activation=False,
        payment_quality_improved=False,
    )
    checkpoint = out / "CHECKPOINT.json"
    hi.save_json(checkpoint, result, exclusive=True)

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=checkpoint)

    try:
        registration = check_registration(registration_path, source, evidence_root, registration_sha256)
        result.update(producer_commit=registration["producer_commit"], stage="MATERIALIZING_AND_QUALIFYING_SOURCE")
        projected, mapping, masks, baseline = materialize_dataset(
            source, evidence_root, registration, result, checkpoint
        )
        check_registration(registration_path, source, evidence_root, registration_sha256)
        numeric = [name for name in feature_names("sender") if name not in CATEGORIES]
        save_arrays(out / "row-mapping.npz", **mapping)
        save_arrays(
            out / "features-sender.npz",
            row_indices=mapping["row_indices"],
            sender_numeric=projected[numeric].to_numpy(dtype=float),
            sender_numeric_names=np.asarray(numeric),
            sender_payment_currency=projected["payment_currency"].to_numpy(dtype=str),
            sender_payment_format=projected["payment_format"].to_numpy(dtype=str),
        )
        hi.save_json(
            out / "FEATURE_PROVENANCE.json",
            {
                "source": SOURCE,
                "projection": projected.attrs,
                "feature_names": list(feature_names("sender")),
                "labels_excluded_from_projection": True,
                "native_payment_compatible": False,
            },
            exclusive=True,
        )
        result["baseline"] = {"descriptor": baseline["descriptor"], "development-check": baseline["report"]}
        candidate = {
            "key": KEY,
            "family": "hgb",
            "view": "sender",
            "features": list(feature_names("sender")),
            "status": "PREPARING",
            "train_ap_role": registration["train_ap_role"],
        }
        result.update(candidate=candidate, stage="FITTING_TRAIN_ONLY")
        features = projected.loc[:, candidate["features"]]
        preprocessor, categorical = hi._preprocessor(features, "hgb")
        model = HistGradientBoostingClassifier(**registration["recipe"], categorical_features=categorical)
        with threadpool_limits(limits=4):
            train = call("preprocess_fit", preprocessor.fit_transform, features.loc[masks["train"]])
            fit_start, cpu_start = time.perf_counter(), time.process_time()
            try:
                call("fit", model.fit, train, mapping["labels"][masks["train"]])
            finally:
                candidate.update(fit_wall_s=time.perf_counter() - fit_start, fit_cpu_s=time.process_time() - cpu_start)
            train_scores = call("predict", shared.probability_scores, model, train)
            candidate["train_ap"] = float(average_precision_score(mapping["labels"][masks["train"]], train_scores))
            save_arrays(out / f"{KEY}-train.npz", scores=train_scores)
            del train
            validation = call("transform", preprocessor.transform, features.loc[masks["validation"]])
            validation_scores = call("predict", shared.probability_scores, model, validation)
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
            "view": "sender",
            "target": TARGET,
            "feature_names": candidate["features"],
            "model": model,
            "preprocessor": preprocessor,
            "registration_sha256": registration_sha256,
            "source_sha256": SOURCE["sha256"],
            "native_payment_compatible": False,
            "model_class": "HistGradientBoostingClassifier",
            "recipe": registration["recipe"],
            "classes": [int(value) for value in model.classes_],
        }
        validate_li_artifact(artifact, registration_sha256)
        model_path = out / f"{KEY}.joblib"
        with model_path.open("xb") as stream:
            joblib.dump(artifact, stream, compress=1)
        save_arrays(out / f"{KEY}-validation.npz", scores=validation_scores)
        candidate.update(
            model_pin=raw_pin(model_path),
            selectors=selectors,
            train=full_report(mapping, masks["train"], train_scores, selectors),
            validation=full_report(mapping, masks["validation"], validation_scores, selectors),
        )
        sample_ids = np.unique(
            np.r_[np.arange(min(32, len(validation))), np.flatnonzero(mapping["labels"][masks["validation"]])[:32]]
        )
        sample, raw, receipt = (out / f"{KEY}-reload-{suffix}" for suffix in ("sample.npz", "raw.json", "receipt.json"))
        save_arrays(sample, encoded=validation[sample_ids], expected=validation_scores[sample_ids])
        raw_frame = features.loc[masks["validation"]].iloc[sample_ids]
        hi.save_json(raw, {"columns": list(raw_frame.columns), "data": raw_frame.to_numpy().tolist()}, exclusive=True)
        args = [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            "reload-check",
            "--registration",
            str(registration_path),
            "--source",
            str(source),
            "--evidence-root",
            str(evidence_root),
            "--registration-sha256",
            registration_sha256,
            "--receipt",
            str(receipt),
        ]
        for name, path in (("model", model_path), ("sample", sample), ("raw-features", raw)):
            pin = raw_pin(path)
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
        child = hi.run_reload_process(
            result,
            candidate,
            args,
            receipt,
            out / f"{KEY}-reload.stdout.log",
            out / f"{KEY}-reload.stderr.log",
            checkpoint,
        )
        if (
            child.returncode != 0
            or candidate.get("reload", {}).get("status") != "PASS"
            or not result["call_accounting_complete"]
        ):
            raise RuntimeError("LI raw-feature reload failed; retained child evidence")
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
        artifact = call("load", shared.load_verified, model_path, candidate["model_pin"], joblib.load)
        validate_li_artifact(artifact, registration_sha256)
        with threadpool_limits(limits=4):
            encoded = call("transform", artifact["preprocessor"].transform, features.loc[masks["development-check"]])
            scores = call("predict", shared.probability_scores, artifact["model"], encoded)
        save_arrays(out / f"{KEY}-development-check.npz", scores=scores)
        candidate["development-check"] = full_report(mapping, masks["development-check"], scores, selectors)
        check_mapping = {name: values[masks["development-check"]] for name, values in mapping.items()}
        result["comparison"] = compare_local_transfer(
            check_mapping, scores, selectors, baseline["scores"], baseline["descriptor"]["selectors"]
        )
        check_registration(registration_path, source, evidence_root, registration_sha256)
        if hi.file_sha(freeze_path) != freeze_sha or raw_pin(model_path) != candidate["model_pin"]:
            raise ValueError("Frozen validation/model bytes changed during check")
        candidate["status"] = "MEASURED_VIEWED_DEVELOPMENT_CHECK"
        result.update(
            status="MEASURED_DEVELOPMENT_RESULT",
            stage="COMPLETE",
            final_source_producer_runtime_registration_check="PASS",
            primary_strict_gate=result["comparison"]["local_strict_gate"],
            elapsed_wall_s=time.perf_counter() - started,
        )
        result["output_pins"] = {
            path.name: raw_pin(path)
            for path in out.iterdir()
            if path.suffix in {".npz", ".joblib"} or "-reload-raw.json" in path.name
        }
        record_process_peak(result)
        hi.save_json(out / "RESULT.json", result, exclusive=True)
        return result
    except BaseException as exc:
        result.update(
            status="FAILED_RETAINED_EVIDENCE",
            error=f"{type(exc).__name__}: {exc}",
            elapsed_wall_s=time.perf_counter() - started,
        )
        if result.get("candidate", {}).get("reload_child_accounting") in {
            "PARTIAL_INTERRUPTED_RECEIPT",
            "UNKNOWN_NO_VALID_RECEIPT",
        }:
            result["candidate"]["reload_call_outcome"] = "UNKNOWN"
        record_process_peak(result)
        hi.save_json(out / "FAILURE_RECEIPT.json", result, exclusive=True)
        raise
    finally:
        hi.save_json(checkpoint, result)


def save_arrays(path, **arrays):
    with Path(path).open("xb") as stream:
        np.savez_compressed(stream, **arrays)


def record_process_peak(result):
    """Record Windows lifetime peak working set without an external dependency."""
    if sys.platform != "win32":
        result["peak_working_set_bytes"] = None
        return
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("faults", wintypes.DWORD),
            *[
                (name, ctypes.c_size_t)
                for name in (
                    "peak_working",
                    "working",
                    "peak_paged",
                    "paged",
                    "peak_nonpaged",
                    "nonpaged",
                    "pagefile",
                    "peak_pagefile",
                )
            ],
        ]

    try:
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        get_process = ctypes.windll.kernel32.GetCurrentProcess
        get_process.restype = wintypes.HANDLE
        get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
        get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not get_memory(get_process(), ctypes.byref(counters), counters.cb):
            raise OSError("GetProcessMemoryInfo failed")
        result.update(
            peak_working_set_bytes=counters.peak_working,
            peak_pagefile_usage_bytes=counters.peak_pagefile,
            peak_measurement_scope="Calling process lifetime; child measured separately",
        )
    except Exception as exc:
        result.update(peak_working_set_bytes=None, peak_measurement_error=f"{type(exc).__name__}: {exc}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    registration = commands.add_parser("register")
    for name in ("output", "evidence-root", "source", "transfer-dir", "producer-commit"):
        registration.add_argument("--" + name, required=True)
    run = commands.add_parser("run")
    reload = commands.add_parser("reload-check")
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
        value = register(args.output, args.evidence_root, args.source, args.transfer_dir, args.producer_commit)
    elif args.command == "run":
        value = run_registered(
            args.registration, args.source, args.output, args.evidence_root, args.registration_sha256
        )
    else:
        pins = {
            role: {"sha256": getattr(args, role + "_sha256"), "bytes": getattr(args, role + "_bytes")}
            for role in ("model", "sample", "raw_features")
        }
        value = reload_check(
            args.registration,
            args.source,
            args.evidence_root,
            args.registration_sha256,
            args.model,
            args.sample,
            args.raw_features,
            args.receipt,
            pins,
        )
    print(json.dumps({"status": value["status"]}, ensure_ascii=False))


def full_report(mapping, mask, scores, selectors):
    report = shared.full_report(mapping, mask, scores, selectors)
    labels, days = mapping["labels"][mask], mapping["days"][mask]
    report["daily"] = {
        str(day): shared.score_report(labels[days == day], scores[days == day], days[days == day], selectors)
        for day in np.unique(days)
    }
    return report


def compare_local_transfer(mapping, local_scores, local_selectors, old_scores, old_selectors):
    """Report local qualification separately from the frozen transfer burden."""
    mask = np.ones(len(mapping["labels"]), dtype=bool)
    local = full_report(mapping, mask, local_scores, local_selectors)
    old = full_report(mapping, mask, old_scores, old_selectors)
    comparisons = {}
    for name in ("fpr_001", "strict"):
        high, low = local["operating_points"][name], old["operating_points"][name]
        if high["pooled"] is None or low["pooled"] is None:
            comparisons[name] = {"status": "UNAVAILABLE_FROZEN_POINT", "same_burden_claim": False}
            continue
        new_flags, old_flags = local_scores >= high["threshold"], old_scores >= low["threshold"]

        def paired(group, new_counts, old_counts):
            positive = mapping["labels"] == 1
            return {
                "local": new_counts,
                "transfer": old_counts,
                "recall_delta": new_counts["recall"] - old_counts["recall"] if new_counts["positive"] else None,
                "tp_delta": new_counts["tp"] - old_counts["tp"],
                "fp_delta": new_counts["fp"] - old_counts["fp"],
                "rescued_positives": int((group & positive & new_flags & ~old_flags).sum()),
                "lost_positives": int((group & positive & old_flags & ~new_flags).sum()),
            }

        comparisons[name] = {
            "status": "DESCRIPTIVE_DIFFERENT_FROZEN_THRESHOLDS",
            "same_burden_claim": False,
            "local_threshold": high["threshold"],
            "transfer_threshold": low["threshold"],
            "pooled": paired(mask, high["pooled"], low["pooled"]),
            "daily": {
                day: paired(mapping["days"] == int(day), high["daily"][day], low["daily"][day]) for day in high["daily"]
            },
        }
    return {
        "local_strict_gate": local["operating_points"]["strict"]["strict_gate"],
        "ap_delta": local["ap"] - old["ap"] if local["ap"] is not None else None,
        "local_ap": local["ap"],
        "transfer_ap": old["ap"],
        "operating_points": comparisons,
    }


def validate_check_parity(projected, mapping, cache, original_mapping):
    """Qualify the new projection against the accepted LI transfer rows."""
    names = feature_names("sender")
    if not isinstance(projected, pd.DataFrame) or tuple(projected.columns) != ("row_index", *names):
        raise ValueError("Exact ordered sender16 projection schema required")
    if projected.attrs.get("view") != "sender" or set(mapping) != MAPPING_NAMES:
        raise ValueError("Sender16 view or raw mapping schema mismatch")
    count = len(projected)
    if not count or any(np.asarray(values).shape != (count,) for values in mapping.values()):
        raise ValueError("Nonempty matching raw mapping arrays required")
    ids = mapping["row_indices"]
    if (
        not np.issubdtype(ids.dtype, np.integer)
        or (ids < 0).any()
        or len(np.unique(ids)) != count
        or not np.array_equal(projected["row_index"].to_numpy(), ids)
    ):
        raise ValueError("Raw row identity/order mismatch")
    if not np.isin(mapping["labels"], [0, 1]).all() or not np.isin(mapping["days"], np.arange(1, 11)).all():
        raise ValueError("Binary labels and primary days required")
    timestamps = np.asarray(mapping["timestamps"])
    if not np.issubdtype(timestamps.dtype, np.datetime64) or np.isnat(timestamps).any():
        raise ValueError("Naive primary timestamps required")
    if (
        not np.array_equal(timestamps, timestamps.astype("datetime64[m]"))
        or (timestamps < np.datetime64("2022-09-01")).any()
        or (timestamps >= np.datetime64("2022-09-11")).any()
        or not np.array_equal(pd.DatetimeIndex(timestamps).day.to_numpy(), mapping["days"])
    ):
        raise ValueError("Primary minute timestamp/day mismatch")
    if not np.isin(mapping["formats"], ["ACH", "Wire"]).all() or not np.array_equal(
        projected["payment_format"].to_numpy(), mapping["formats"]
    ):
        raise ValueError("Raw target format mismatch")
    numeric = [name for name in names if name not in CATEGORIES]
    for name in names:
        column = projected[name]
        if name in CATEGORIES:
            if column.isna().any() or not column.map(lambda value: isinstance(value, str) and bool(value)).all():
                raise ValueError("Nonempty sender16 categories required")
        elif not pd.api.types.is_numeric_dtype(column) or not np.isfinite(column.to_numpy()).all():
            raise ValueError("Finite numeric sender16 cells required")
    check = mapping["days"] >= 8
    if not check.any() or set(original_mapping) != MAPPING_NAMES:
        raise ValueError("Exact five-array original check mapping required")
    if any(not np.array_equal(mapping[key][check], original_mapping[key]) for key in MAPPING_NAMES):
        raise ValueError("Source check rows/labels/days/formats/timestamps differ from accepted mapping")
    required = {
        "row_indices",
        "sender_numeric",
        "sender_numeric_names",
        "sender_payment_currency",
        "sender_payment_format",
    }
    if not required.issubset(cache) or not np.array_equal(cache["sender_numeric_names"], np.asarray(numeric)):
        raise ValueError("Exact original ordered sender16 numeric names required")
    if not np.array_equal(cache["row_indices"], original_mapping["row_indices"]):
        raise ValueError("Original feature cache row order mismatch")
    if not np.array_equal(projected.loc[check, numeric].to_numpy(dtype=float), cache["sender_numeric"]) or any(
        not np.array_equal(projected.loc[check, name].to_numpy(dtype=str), cache["sender_" + name])
        for name in CATEGORIES
    ):
        raise ValueError("Source-projected sender16 cells/categories differ from accepted transfer cache")
    return {"status": "PASS", "rows": int(check.sum()), "sender_feature_count": len(names), "row_order": "EXACT"}


if __name__ == "__main__":
    main()
