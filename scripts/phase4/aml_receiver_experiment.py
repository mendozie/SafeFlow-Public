"""Registered external AML contrast; import has no training side effects."""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from fractions import Fraction
from importlib import metadata
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase4.aml_prefix import feature_names, load_transactions, project_features, select_features  # noqa: E402

SOURCE_SHA = "b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040"
SOURCE_BYTES = 475664283
VIEWS = ("payment", "sender", "bank_local", "global")
FAMILIES = ("logistic", "hgb")
PACKAGES = ("numpy", "pandas", "scikit-learn", "scipy", "joblib", "threadpoolctl")
PIN_FILES = (
    "scripts/phase4/aml_prefix.py",
    "scripts/phase4/aml_receiver_experiment.py",
    "tests/phase4/test_aml_prefix.py",
    "tests/phase4/test_aml_receiver_experiment.py",
    "docs/phase4/AML_RECEIVER_PREFIX_PROTOCOL.md",
)
RECIPES = {
    "logistic": {"C": 1.0, "class_weight": "balanced", "max_iter": 2000, "random_state": 91009},
    "hgb": {
        "learning_rate": 0.08,
        "max_iter": 160,
        "max_leaf_nodes": 31,
        "min_samples_leaf": 100,
        "l2_regularization": 1.0,
        "class_weight": "balanced",
        "early_stopping": False,
        "random_state": 91009,
    },
}
SPLITS = {"train": [392128, 1639], "validation": [153163, 890], "development-test": [226253, 1299]}


def file_sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def measured_call(evidence, kind, function, *args, checkpoint_path=None, **kwargs):
    """Record attempted and completed owned calls, including exceptions."""
    slot = evidence.setdefault("calls", {}).setdefault(kind, {"attempted": 0, "completed": 0, "wall_s": 0.0})
    slot["attempted"] += 1
    evidence[kind + "_calls"] = slot["attempted"]
    if checkpoint_path is not None:
        save_json(checkpoint_path, evidence)
    start = time.perf_counter()
    try:
        value = function(*args, **kwargs)
        slot["completed"] += 1
        return value
    except BaseException as exc:
        slot["last_error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        slot["wall_s"] += time.perf_counter() - start
        evidence[kind + "_completed_calls"] = slot["completed"]
        if checkpoint_path is not None:
            save_json(checkpoint_path, evidence)


def validate_source_bytes(path, *, sha256, size):
    """Recheck the immutable source identity at each consequential boundary."""
    source = Path(path)
    if source.stat().st_size != size or file_sha(source) != sha256:
        raise ValueError("Actual external source mismatch")


def save_json(path, value, *, exclusive=False):
    with Path(path).open("x" if exclusive else "w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def runtime_manifest():
    """Hash selected installed ML distributions; excludes caches and RECORD itself."""
    files, versions = [], {}
    for package in PACKAGES:
        distribution = metadata.distribution(package)
        versions[package] = distribution.version
        for relative in sorted(distribution.files or [], key=str):
            if relative.suffix == ".pyc" or str(relative).endswith("/RECORD"):
                continue
            resolved = distribution.locate_file(relative)
            if not resolved.is_file():
                raise ValueError(f"Missing registered runtime file: {package}/{relative}")
            files.append({"package": package, "path": relative.as_posix(), "sha256": file_sha(resolved)})
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {
        "python": platform.python_version(),
        "packages": versions,
        "python_launcher_sha256": file_sha(sys.executable),
        "base_python_sha256": file_sha(sys._base_executable),
        "selected_distribution_files": len(files),
        "selected_distribution_manifest_sha256": hashlib.sha256(canonical).hexdigest(),
        "files": files,
    }


def register(output, evidence_root):
    """Pin checked producer and recipes before any learner call."""
    path = Path(output)
    if path.exists():
        raise ValueError("Registration already exists; preserve it")
    evidence = Path(evidence_root)
    reserved = (
        evidence / "RUNTIME_MANIFEST.json",
        evidence / "producer-snapshot",
        evidence / "REGISTRATION_RECEIPT.json",
    )
    if any(item.exists() or item.is_symlink() for item in reserved):
        raise ValueError("Reserved registration evidence already exists; preserve it")
    evidence.mkdir(parents=True, exist_ok=True)
    runtime = runtime_manifest()
    snapshot = evidence / "producer-snapshot"
    snapshot.mkdir()
    save_json(evidence / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
    pins = {name: file_sha(ROOT / name) for name in PIN_FILES}
    for name in PIN_FILES:
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write((ROOT / name).read_bytes())
    producer = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    value = {
        "schema": "safeflow.aml-receiver-registration.v1",
        "registered_date": "09-10-2026",
        "producer_commit": producer,
        "target": "synthetic laundering among primary ACH/Wire",
        "source": {"version": 8, "file": "HI-Small_Trans.csv", "bytes": SOURCE_BYTES, "sha256": SOURCE_SHA},
        "source_pins": pins,
        "runtime": {k: v for k, v in runtime.items() if k != "files"},
        "feature_names": {view: list(feature_names(view)) for view in VIEWS},
        "recipes": RECIPES,
        "split_support": SPLITS,
        "thread_cap": 4,
        "selectors": {
            "fpr_001": {"fpr_max": 0.001, "precision_min": 0.0},
            "strict": {"fpr_max": 0.005, "precision_min": 0.5},
        },
        "family_selection": "validation bank_local AP; tie hgb before logistic; no test tuning",
        "primary_receiver_contrast": "bank_local minus sender, same family, fpr_001",
        "payment_gate_closed_by_this_result": False,
    }
    save_json(path, value, exclusive=True)
    save_json(
        evidence / "REGISTRATION_RECEIPT.json",
        {"registration_sha256": file_sha(path), "producer": producer, "fit_calls": 0, "predict_calls": 0},
        exclusive=True,
    )
    return value


def check_registration(registration, source):
    """Admission binds every required code file, runtime and actual source bytes."""
    if registration.get("schema") != "safeflow.aml-receiver-registration.v1":
        raise ValueError("Unsupported registration")
    if registration.get("recipes") != RECIPES or registration.get("split_support") != SPLITS:
        raise ValueError("Recipe/split registration mismatch")
    if registration.get("thread_cap") != 4 or registration.get("feature_names") != {
        view: list(feature_names(view)) for view in VIEWS
    }:
        raise ValueError("Feature/resource registration mismatch")
    if registration.get("selectors") != {
        "fpr_001": {"fpr_max": 0.001, "precision_min": 0.0},
        "strict": {"fpr_max": 0.005, "precision_min": 0.5},
    }:
        raise ValueError("Selector registration mismatch")
    pins = registration.get("source_pins", {})
    if set(pins) != set(PIN_FILES) or any(file_sha(ROOT / name) != pins[name] for name in PIN_FILES):
        raise ValueError("Exact registered producer source mismatch")
    runtime = runtime_manifest()
    if {k: v for k, v in runtime.items() if k != "files"} != registration.get("runtime"):
        raise ValueError("Registered selected runtime mismatch")
    src = Path(source)
    if registration.get("source") != {
        "version": 8,
        "file": "HI-Small_Trans.csv",
        "bytes": SOURCE_BYTES,
        "sha256": SOURCE_SHA,
    }:
        raise ValueError("Registered external source mismatch")
    validate_source_bytes(src, sha256=SOURCE_SHA, size=SOURCE_BYTES)


def _preprocessor(frame, family):
    categorical = ["payment_currency", "payment_format"]
    numeric = [name for name in frame.columns if name not in categorical]
    if family == "logistic":
        return ColumnTransformer(
            [
                ("numeric", StandardScaler(), numeric),
                ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False), categorical),
            ]
        ), None
    transformer = ColumnTransformer(
        [
            ("numeric", "passthrough", numeric),
            ("categorical", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=np.nan), categorical),
        ]
    )
    return transformer, [False] * len(numeric) + [True] * len(categorical)


def _score_report(y, scores, days, selected):
    return {
        "ap": float(average_precision_score(y, scores)),
        "operating_points": {
            name: evaluate_operating_point(y, scores, days, point["threshold"] if point else None)
            for name, point in selected.items()
        },
    }


def reload_check(model_path, sample_path, raw_path, receipt_path):
    """Load only a task-owned artifact explicitly supplied by the runner."""
    receipt = {"status": "RUNNING", "fit_calls": 0, "new_process": True}
    try:
        artifact = measured_call(receipt, "load", joblib.load, model_path, checkpoint_path=receipt_path)
        if artifact.get("schema") != "safeflow.external-aml-artifact.v1":
            raise ValueError("Not a task-owned AML artifact")
        raw = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        if raw["columns"] != artifact["feature_names"]:
            raise ValueError("Reload raw feature schema mismatch")
        features = pd.DataFrame(raw["data"], columns=raw["columns"])
        with np.load(sample_path, allow_pickle=False) as sample, threadpool_limits(limits=4):
            encoded = measured_call(
                receipt, "transform", artifact["preprocessor"].transform, features, checkpoint_path=receipt_path
            )
            np.testing.assert_array_equal(encoded, sample["encoded"])
            actual = measured_call(
                receipt, "predict", artifact["model"].predict_proba, encoded, checkpoint_path=receipt_path
            )[:, 1]
            np.testing.assert_array_equal(actual, sample["expected"])
        receipt.update(
            {
                "status": "PASS",
                "model_sha256": file_sha(model_path),
                "sample_sha256": file_sha(sample_path),
                "raw_features_sha256": file_sha(raw_path),
                "rows": len(actual),
                "preprocessor_and_estimator_parity": True,
            }
        )
    except BaseException as exc:
        receipt.update({"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        save_json(receipt_path, receipt)


def _merge_child_calls(parent, child):
    for kind, calls in child.get("calls", {}).items():
        slot = parent.setdefault("calls", {}).setdefault(kind, {"attempted": 0, "completed": 0, "wall_s": 0.0})
        for field in ("attempted", "completed", "wall_s"):
            slot[field] += calls[field]
        if "last_error" in calls:
            slot["last_error"] = calls["last_error"]
        parent[kind + "_calls"], parent[kind + "_completed_calls"] = slot["attempted"], slot["completed"]


def run_reload_process(result, candidate, args, receipt_path, stdout_path, stderr_path, checkpoint_path):
    """Read back child evidence even when launch/communication is interrupted."""
    child = None
    try:
        child = measured_call(
            result,
            "reload_process",
            subprocess.run,
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            checkpoint_path=checkpoint_path,
        )
        return child
    finally:
        active_error = sys.exception()
        for name, path in (("stdout", stdout_path), ("stderr", stderr_path)):
            data = getattr(child if child is not None else active_error, name, None) or ""
            if isinstance(data, bytes):
                data = data.decode("utf-8", errors="replace")
            Path(path).write_text(data, encoding="utf-8")
        result["reload_processes"] = result["reload_process_calls"]
        candidate["reload_process_exit_code"] = child.returncode if child is not None else None
        try:
            receipt = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
            if receipt.get("status") not in {"PASS", "FAILED", "RUNNING"} or not receipt.get("calls"):
                raise ValueError("Missing child status/call ledger")
            for calls in receipt["calls"].values():
                if not (
                    isinstance(calls["attempted"], int)
                    and isinstance(calls["completed"], int)
                    and calls["attempted"] >= calls["completed"] >= 0
                    and np.isfinite(calls["wall_s"])
                    and calls["wall_s"] >= 0
                ):
                    raise ValueError("Malformed child call ledger")
            candidate["reload"] = receipt
            _merge_child_calls(result, receipt)
            candidate["reload_child_accounting"] = "RECORDED"
            if receipt["status"] == "RUNNING":
                result["call_accounting_complete"] = False
                candidate["reload_child_accounting"] = "PARTIAL_INTERRUPTED_RECEIPT"
        except Exception as exc:
            result["call_accounting_complete"] = False
            candidate["reload_child_accounting"] = "UNKNOWN_NO_VALID_RECEIPT"
            candidate["reload_receipt_error"] = f"{type(exc).__name__}: {exc}"
        save_json(checkpoint_path, result)


def run_registered(registration_path, source, output):
    """One frozen contrast; test scores are generated after full validation freeze."""
    registration_path, out = Path(registration_path), Path(output)
    registration_raw = registration_path.read_bytes()
    registration = json.loads(registration_raw.decode("utf-8"))
    registration_sha = hashlib.sha256(registration_raw).hexdigest()
    admission_start = time.perf_counter()
    check_registration(registration, source)
    admission_wall = time.perf_counter() - admission_start
    out.mkdir(parents=True, exist_ok=False)
    result = {
        "schema": "safeflow.aml-receiver-result.v1",
        "date": "09-10-2026",
        "status": "RUNNING",
        "registration_sha256": registration_sha,
        "producer_commit": registration["producer_commit"],
        "target": registration["target"],
        "fit_calls": 0,
        "predict_calls": 0,
        "reload_processes": 0,
        "load_calls": 0,
        "call_accounting_complete": True,
        "source_runtime_admission_wall_s": admission_wall,
        "candidates": {},
        "payment_quality_improved": False,
        "native_activation": False,
    }
    started = time.perf_counter()
    save_json(out / "CHECKPOINT.json", result)
    try:
        frame = load_transactions(source)
        target = frame.loc[frame["payment_format"].isin(["ACH", "Wire"])].reset_index(drop=True)
        y, days = target["label"].to_numpy(), target["timestamp"].dt.day.to_numpy()
        masks = {"train": days <= 5, "validation": (days >= 6) & (days <= 7), "development-test": days >= 8}
        for part, mask in masks.items():
            if [int(mask.sum()), int(y[mask].sum())] != SPLITS[part]:
                raise ValueError("Actual primary split support mismatch")
        print(
            json.dumps({"stage": "source_loaded", "primary_rows": len(frame), "target_rows": len(target)}), flush=True
        )
        projected = {}
        for view in ("bank_local", "global"):
            t = time.perf_counter()
            projected[view] = project_features(frame, view)
            if not np.array_equal(projected[view]["row_index"].to_numpy(), target["row_index"].to_numpy()):
                raise ValueError("Projection row mapping mismatch")
            joblib.dump(projected[view], out / f"features-{view}.joblib", compress=1)
            print(json.dumps({"stage": "projected", "view": view, "elapsed_s": time.perf_counter() - t}), flush=True)
        projected["sender"] = select_features(projected["bank_local"], "sender")
        projected["payment"] = select_features(projected["bank_local"], "payment")
        np.savez_compressed(
            out / "row-mapping.npz",
            labels=y,
            days=days,
            row_indices=target["row_index"].to_numpy(),
            formats=target["payment_format"].to_numpy(dtype=str),
        )
        del frame
        validate_source_bytes(source, sha256=SOURCE_SHA, size=SOURCE_BYTES)
        if file_sha(registration_path) != registration_sha:
            raise ValueError("Registration changed during source materialization")
        for family in FAMILIES:
            for view in VIEWS:
                key = f"{family}-{view}"
                features = projected[view].loc[:, list(feature_names(view))]
                preprocessor, categorical_mask = _preprocessor(features, family)
                candidate = {
                    "family": family,
                    "view": view,
                    "features": list(feature_names(view)),
                    "status": "PREPARING",
                }
                result["candidates"][key] = candidate
                with threadpool_limits(limits=4):
                    train = measured_call(
                        result,
                        "preprocess_fit",
                        preprocessor.fit_transform,
                        features.loc[masks["train"]],
                        checkpoint_path=out / "CHECKPOINT.json",
                    )
                    validation = measured_call(
                        result,
                        "transform",
                        preprocessor.transform,
                        features.loc[masks["validation"]],
                        checkpoint_path=out / "CHECKPOINT.json",
                    )
                    model = (
                        LogisticRegression(**RECIPES[family])
                        if family == "logistic"
                        else (HistGradientBoostingClassifier(**RECIPES[family], categorical_features=categorical_mask))
                    )
                    t, cpu = time.perf_counter(), time.process_time()
                    candidate["status"] = "FITTING"
                    try:
                        measured_call(
                            result, "fit", model.fit, train, y[masks["train"]], checkpoint_path=out / "CHECKPOINT.json"
                        )
                    finally:
                        fit_wall, fit_cpu = time.perf_counter() - t, time.process_time() - cpu
                        candidate.update({"fit_wall_s": fit_wall, "fit_cpu_s": fit_cpu})
                    prediction_start = time.perf_counter()
                    scores = measured_call(
                        result, "predict", model.predict_proba, validation, checkpoint_path=out / "CHECKPOINT.json"
                    )[:, 1]
                    validation_predict_wall = time.perf_counter() - prediction_start
                selectors = {
                    name: select_operating_point(y[masks["validation"]], scores, days[masks["validation"]], **params)
                    for name, params in registration["selectors"].items()
                }
                artifact = {
                    "schema": "safeflow.external-aml-artifact.v1",
                    "family": family,
                    "view": view,
                    "target": result["target"],
                    "feature_names": list(feature_names(view)),
                    "model": model,
                    "preprocessor": preprocessor,
                    "registration_sha256": result["registration_sha256"],
                    "source_sha256": SOURCE_SHA,
                    "native_payment_compatible": False,
                }
                model_path = out / f"{key}.joblib"
                joblib.dump(artifact, model_path, compress=1)
                np.savez_compressed(out / f"{key}-validation.npz", scores=scores)
                candidate.update(
                    {
                        "validation_predict_wall_s": validation_predict_wall,
                        "model_sha256": file_sha(model_path),
                        "selectors": selectors,
                        "validation": _score_report(
                            y[masks["validation"]], scores, days[masks["validation"]], selectors
                        ),
                    }
                )
                sample_indices = np.unique(np.r_[np.arange(32), np.flatnonzero(y[masks["validation"]])[:32]])
                sample = out / f"{key}-reload-sample.npz"
                with threadpool_limits(limits=4):
                    sample_scores = measured_call(
                        result,
                        "predict",
                        model.predict_proba,
                        validation[sample_indices],
                        checkpoint_path=out / "CHECKPOINT.json",
                    )[:, 1]
                np.savez_compressed(sample, encoded=validation[sample_indices], expected=sample_scores)
                raw_sample = out / f"{key}-reload-raw.json"
                sample_frame = features.loc[masks["validation"]].iloc[sample_indices]
                save_json(raw_sample, {"columns": list(sample_frame.columns), "data": sample_frame.to_numpy().tolist()})
                reload_receipt = out / f"{key}-reload.json"
                child = run_reload_process(
                    result,
                    candidate,
                    [
                        sys.executable,
                        "-X",
                        "utf8",
                        str(Path(__file__).resolve()),
                        "reload-check",
                        "--model",
                        str(model_path),
                        "--sample",
                        str(sample),
                        "--raw-features",
                        str(raw_sample),
                        "--receipt",
                        str(reload_receipt),
                    ],
                    reload_receipt,
                    out / f"{key}-reload.stdout.log",
                    out / f"{key}-reload.stderr.log",
                    out / "CHECKPOINT.json",
                )
                if child.returncode != 0 or candidate.get("reload", {}).get("status") != "PASS":
                    raise RuntimeError(f"Reload failed for {key}; retained child stderr and receipt")
                candidate["status"] = "VALIDATION_COMPLETE"
                save_json(out / "CHECKPOINT.json", result)
                print(
                    json.dumps(
                        {
                            "stage": "fit_validation",
                            "key": key,
                            "fit_s": fit_wall,
                            "ap": candidate["validation"]["ap"],
                            "selectors": selectors,
                        }
                    ),
                    flush=True,
                )
        selected = max(
            FAMILIES,
            key=lambda family: (result["candidates"][f"{family}-bank_local"]["validation"]["ap"], family == "hgb"),
        )
        result["selected_family"] = selected
        result["status"] = "VALIDATION_FROZEN_BEFORE_TEST"
        save_json(out / "VALIDATION_FREEZE.json", result)
        for key, candidate in result["candidates"].items():
            artifact = measured_call(
                result, "load", joblib.load, out / f"{key}.joblib", checkpoint_path=out / "CHECKPOINT.json"
            )
            features = projected[candidate["view"]].loc[
                masks["development-test"], list(feature_names(candidate["view"]))
            ]
            with threadpool_limits(limits=4):
                encoded = measured_call(
                    result,
                    "transform",
                    artifact["preprocessor"].transform,
                    features,
                    checkpoint_path=out / "CHECKPOINT.json",
                )
                prediction_start = time.perf_counter()
                scores = measured_call(
                    result, "predict", artifact["model"].predict_proba, encoded, checkpoint_path=out / "CHECKPOINT.json"
                )[:, 1]
                candidate["development_test_predict_wall_s"] = time.perf_counter() - prediction_start
            np.savez_compressed(out / f"{key}-development-test.npz", scores=scores)
            candidate["development-test"] = _score_report(
                y[masks["development-test"]], scores, days[masks["development-test"]], candidate["selectors"]
            )
            formats = target.loc[masks["development-test"], "payment_format"].to_numpy()
            candidate["format_breakdown"] = {
                str(fmt): _score_report(
                    y[masks["development-test"]][formats == fmt],
                    scores[formats == fmt],
                    days[masks["development-test"]][formats == fmt],
                    candidate["selectors"],
                )
                for fmt in np.unique(formats)
            }
            print(
                json.dumps(
                    {
                        "stage": "development_test",
                        "key": key,
                        "ap": candidate["development-test"]["ap"],
                        "points": candidate["development-test"]["operating_points"],
                    }
                ),
                flush=True,
            )
        result["contrasts"] = {}
        for family in FAMILIES:
            baseline = result["candidates"][f"{family}-sender"]["development-test"]["operating_points"]["fpr_001"]
            local = result["candidates"][f"{family}-bank_local"]["development-test"]["operating_points"]["fpr_001"]
            if baseline["pooled"] is None or local["pooled"] is None:
                contrast = {"status": "FAILED_OPERATING_POINT", "utility_signal": False}
            else:
                delta = local["pooled"]["recall"] - baseline["pooled"]["recall"]
                daily_delta = {
                    day: local["daily"][day]["recall"] - baseline["daily"][day]["recall"] for day in local["daily"]
                }
                burden = all(
                    row["fp"] * 1000 <= row["negative"]
                    for point in (baseline, local)
                    for row in point["daily"].values()
                )
                contrast = {
                    "status": "MEASURED",
                    "pooled_recall_delta": delta,
                    "daily_recall_delta": daily_delta,
                    "daily_burden_pass": burden,
                    "utility_signal": delta >= 0.05 and min(daily_delta.values()) >= 0 and burden,
                }
            result["contrasts"][family] = contrast
        if file_sha(registration_path) != registration_sha:
            raise ValueError("Registration changed during experiment")
        check_registration(registration, source)
        result["final_source_producer_runtime_registration_check"] = "PASS"
        result["status"] = "MEASURED_DEVELOPMENT_RESULT"
        result["elapsed_wall_s"] = time.perf_counter() - started
        save_json(out / "RESULT.json", result)
        save_json(out / "CHECKPOINT.json", result)
        return result
    except BaseException as exc:
        result["status"], result["error"] = "FAILED_RETAINED_EVIDENCE", f"{type(exc).__name__}: {exc}"
        save_json(out / "CHECKPOINT.json", result)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register")
    reg.add_argument("--output", required=True)
    reg.add_argument("--evidence-root", required=True)
    run = sub.add_parser("run")
    run.add_argument("--registration", required=True)
    run.add_argument("--source", required=True)
    run.add_argument("--output", required=True)
    reload = sub.add_parser("reload-check")
    reload.add_argument("--model", required=True)
    reload.add_argument("--sample", required=True)
    reload.add_argument("--raw-features", required=True)
    reload.add_argument("--receipt", required=True)
    args = parser.parse_args()
    if args.command == "register":
        print(json.dumps(register(args.output, args.evidence_root), ensure_ascii=False))
    elif args.command == "run":
        result = run_registered(args.registration, args.source, args.output)
        print(
            json.dumps(
                {"status": result["status"], "fit_calls": result["fit_calls"], "contrasts": result["contrasts"]}
            ),
            flush=True,
        )
    else:
        reload_check(args.model, args.sample, args.raw_features, args.receipt)


def _evaluation_arrays(labels, scores, days):
    y, risk, groups = np.asarray(labels), np.asarray(scores, dtype=float), np.asarray(days)
    if y.ndim != 1 or risk.shape != y.shape or groups.shape != y.shape or len(y) == 0:
        raise ValueError("Nonempty matching one-dimensional labels/scores/groups required")
    if not np.isin(y, [0, 1]).all() or not np.isfinite(risk).all() or ((risk < 0) | (risk > 1)).any():
        raise ValueError("Binary labels and finite probability scores required")
    return y.astype(np.int8), risk, groups


def select_operating_point(labels, scores, days, *, fpr_max, precision_min=0.0):
    """Choose one whole-tie threshold from validation only."""
    y, risk, groups = _evaluation_arrays(labels, scores, days)
    fpr, precision = Fraction(str(fpr_max)), Fraction(str(precision_min))
    if not 0 <= fpr <= 1 or not 0 <= precision <= 1:
        raise ValueError("Operating budgets must lie in [0,1]")
    order = np.argsort(-risk, kind="stable")
    y, risk, groups = y[order], risk[order], groups[order]
    endpoints = np.r_[np.flatnonzero(risk[:-1] != risk[1:]), len(risk) - 1]
    valid = np.ones(len(endpoints), dtype=bool)
    for group in np.unique(groups):
        mask = groups == group
        positives, negatives = int(y[mask].sum()), int(mask.sum() - y[mask].sum())
        if positives == 0 or negatives == 0:
            return None
        tp = np.cumsum(mask & (y == 1))[endpoints]
        fp = np.cumsum(mask & (y == 0))[endpoints]
        flags = tp + fp
        valid &= (flags > 0) & (fp * fpr.denominator <= negatives * fpr.numerator)
        valid &= tp * precision.denominator >= flags * precision.numerator
    if not valid.any():
        return None
    tp_all, fp_all = np.cumsum(y)[endpoints], np.cumsum(y == 0)[endpoints]
    choices = np.flatnonzero(valid)
    best = min(choices, key=lambda i: (-int(tp_all[i]), int(fp_all[i]), -float(risk[endpoints[i]])))
    return {"threshold": float(risk[endpoints[best]]), "tp": int(tp_all[best]), "fp": int(fp_all[best])}


def evaluate_operating_point(labels, scores, days, threshold):
    """Report a frozen threshold without selecting it again."""
    y, risk, groups = _evaluation_arrays(labels, scores, days)
    if threshold is None:
        return {
            "status": "NO_ADMISSIBLE_VALIDATION_POINT",
            "threshold": None,
            "pooled": None,
            "daily": {},
            "strict_gate": False,
        }
    if not np.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("Frozen threshold must be a finite probability")
    flags = risk >= threshold

    def counts(mask):
        target, selected = y[mask], flags[mask]
        positive, negative = int(target.sum()), int(len(target) - target.sum())
        tp, fp = int((selected & (target == 1)).sum()), int((selected & (target == 0)).sum())
        alerts = tp + fp
        return {
            "rows": int(mask.sum()),
            "positive": positive,
            "negative": negative,
            "tp": tp,
            "fp": fp,
            "flags": alerts,
            "recall": tp / positive if positive else None,
            "fpr": fp / negative if negative else None,
            "precision": tp / alerts if alerts else None,
            "gate": bool(
                positive
                and negative
                and alerts
                and tp * 5 >= positive * 3
                and fp * 200 <= negative
                and tp * 2 >= alerts
            ),
        }

    daily = {str(group): counts(groups == group) for group in np.unique(groups)}
    return {
        "status": "EVALUATED",
        "threshold": float(threshold),
        "pooled": counts(np.ones(len(y), dtype=bool)),
        "daily": daily,
        "strict_gate": all(row["gate"] for row in daily.values()),
    }


if __name__ == "__main__":
    main()
