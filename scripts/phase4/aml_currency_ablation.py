"""One registered HI sender currency-history ablation; no import-time fits."""

import argparse
import hashlib
import io
import json
import re
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase4 import aml_receiver_experiment as hi  # noqa: E402
from scripts.phase4.aml_prefix import feature_names  # noqa: E402

KEY = "hgb-sender-minus4"
TARGET = "synthetic laundering among primary ACH/Wire"
TEST_SCOPE = "HI viewed posthoc development diagnostic; prospective frozen LI transfer remains separate"
PIN_FILES = (
    *hi.PIN_FILES,
    "scripts/phase4/aml_currency_ablation.py",
    "tests/phase4/test_aml_currency_ablation.py",
    "docs/phase4/AML_CURRENCY_ABLATION_PROTOCOL.md",
)
INPUT_FILES = {
    "original_result": "RESULT.json",
    "original_freeze": "VALIDATION_FREEZE.json",
    "feature_cache": "features-bank_local.joblib",
    "row_mapping": "row-mapping.npz",
    "baseline_model": "hgb-sender.joblib",
    "baseline_validation_scores": "hgb-sender-validation.npz",
    "baseline_test_scores": "hgb-sender-development-test.npz",
    "baseline_raw_sample": "hgb-sender-reload-raw.json",
}

REMOVED = (
    "sender_mean_paid_log1p",
    "amount_to_sender_mean_log1p",
    "sender_currency_history_missing",
    "sender_mean_zero",
)


def ablation_feature_names():
    return tuple(name for name in feature_names("sender") if name not in REMOVED)


def select_ablation_features(cached, mapping):
    if not isinstance(cached, pd.DataFrame) or tuple(cached.columns) != ("row_index", *feature_names("bank_local")):
        raise ValueError("exact original bank-local cache schema required; foreign columns rejected")
    if cached.attrs.get("view") != "bank_local":
        raise ValueError("bank-local cache metadata required")
    if set(mapping) != {"row_indices", "labels", "days", "formats"}:
        raise ValueError("exact original row-mapping arrays required")
    for name, values in mapping.items():
        if np.asarray(values).shape != (len(cached),) or len(cached) == 0:
            raise ValueError("cache/mapping length mismatch")
    row_ids = np.asarray(mapping["row_indices"])
    if not np.issubdtype(row_ids.dtype, np.integer) or (row_ids < 0).any() or len(np.unique(row_ids)) != len(row_ids):
        raise ValueError("invalid row indices")
    if not np.array_equal(cached["row_index"].to_numpy(), row_ids):
        raise ValueError("cache/mapping row order mismatch")
    if not np.isin(mapping["labels"], [0, 1]).all() or not np.isin(mapping["days"], np.arange(1, 11)).all():
        raise ValueError("invalid binary labels or primary days")
    if not np.isin(mapping["formats"], ["ACH", "Wire"]).all() or not np.array_equal(
        cached["payment_format"].to_numpy(), mapping["formats"]
    ):
        raise ValueError("cache/mapping target format mismatch")
    for name in feature_names("bank_local"):
        column = cached[name]
        if name in {"payment_currency", "payment_format"}:
            if not pd.api.types.is_string_dtype(column) or column.isna().any() or column.eq("").any():
                raise ValueError("invalid cached category")
        elif not pd.api.types.is_numeric_dtype(column) or not np.isfinite(column.to_numpy()).all():
            raise ValueError("invalid numeric cached feature")
    return cached.loc[:, list(ablation_feature_names())].copy()


def verify_input_pins(pins, paths):
    if set(pins) != set(paths):
        raise ValueError("input pin roles mismatch")
    for role, path in paths.items():
        pin = pins[role]
        if not isinstance(pin, dict) or set(pin) != {"file", "bytes", "sha256"}:
            raise ValueError("input pin descriptor mismatch")
        path = Path(path)
        if pin != {"file": path.name, "bytes": path.stat().st_size, "sha256": hi.file_sha(path)}:
            raise ValueError(f"input pin mismatch: {role}")


def _paths(experiment, original_registration):
    return {
        "original_registration": Path(original_registration),
        **{role: Path(experiment) / name for role, name in INPUT_FILES.items()},
    }


def _baseline(paths):
    original = json.loads(paths["original_registration"].read_text(encoding="utf-8"))
    result = json.loads(paths["original_result"].read_text(encoding="utf-8"))
    freeze = json.loads(paths["original_freeze"].read_text(encoding="utf-8"))
    original_sha = hi.file_sha(paths["original_registration"])
    if result.get("status") != "MEASURED_DEVELOPMENT_RESULT" or freeze.get("status") != "VALIDATION_FROZEN_BEFORE_TEST":
        raise ValueError("original HI result/freeze incomplete")
    if any(d.get("registration_sha256") != original_sha for d in (result, freeze)):
        raise ValueError("original result registration mismatch")
    if any(
        d.get("producer_commit") != original.get("producer_commit")
        or d.get("target") != TARGET
        or not d.get("call_accounting_complete")
        for d in (result, freeze)
    ):
        raise ValueError("original result producer/target/accounting mismatch")
    baseline = result["candidates"]["hgb-sender"]
    old = freeze["candidates"]["hgb-sender"]
    for field in ("family", "view", "features", "model_sha256", "selectors", "validation"):
        if baseline[field] != old[field]:
            raise ValueError("original baseline changed after validation freeze")
    if (
        baseline["family"] != "hgb"
        or baseline["view"] != "sender"
        or baseline["features"] != list(feature_names("sender"))
    ):
        raise ValueError("original sender descriptor mismatch")
    if baseline["model_sha256"] != hi.file_sha(paths["baseline_model"]):
        raise ValueError("original baseline model hash mismatch")
    descriptor = {field: baseline[field] for field in ("family", "view", "features", "model_sha256", "selectors")}
    return original, result, {"key": "hgb-sender", **descriptor}


def load_verified(path, pin, loader):
    """Pass precisely hash-verified bytes to a trusted task-owned serializer."""
    path = Path(path)
    data = path.read_bytes()
    if pin != {"file": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}:
        raise ValueError("load input pin mismatch")
    return loader(io.BytesIO(data))


def _load_mapping(stream):
    with np.load(stream, allow_pickle=False) as arrays:
        return {key: arrays[key] for key in arrays.files}


def _materialize(paths, pins, result=None, checkpoint=None):
    def call(function, *args):
        return (
            function(*args)
            if result is None
            else hi.measured_call(result, "load", function, *args, checkpoint_path=checkpoint)
        )

    cached = call(load_verified, paths["feature_cache"], pins["feature_cache"], joblib.load)
    mapping = call(load_verified, paths["row_mapping"], pins["row_mapping"], _load_mapping)
    features = select_ablation_features(cached, mapping)
    masks = {
        "train": mapping["days"] <= 5,
        "validation": np.isin(mapping["days"], [6, 7]),
        "development-test": mapping["days"] >= 8,
    }
    for split, mask in masks.items():
        if [int(mask.sum()), int(mapping["labels"][mask].sum())] != hi.SPLITS[split]:
            raise ValueError("cached split support mismatch")
    raw = json.loads(paths["baseline_raw_sample"].read_text(encoding="utf-8"))
    sample_ids = np.unique(np.r_[np.arange(32), np.flatnonzero(mapping["labels"][masks["validation"]])[:32]])
    expected = cached.loc[masks["validation"], list(feature_names("sender"))].iloc[sample_ids].to_numpy()
    if raw.get("columns") != list(feature_names("sender")) or not np.array_equal(
        expected, np.asarray(raw["data"], dtype=object)
    ):
        raise ValueError("cache disagrees with original raw reload sample")
    return features, mapping, masks


def _check_registration(registration, source, paths):
    if registration.get("schema") != "safeflow.aml-currency-ablation-registration.v1":
        raise ValueError("unsupported currency ablation registration")
    verify_input_pins(registration["inputs"], paths)
    original, _, descriptor = _baseline(paths)
    hi.check_registration(original, source)
    expected = {
        "feature_names": list(ablation_feature_names()),
        "removed": list(REMOVED),
        "recipe": hi.RECIPES["hgb"],
        "split_support": hi.SPLITS,
        "selectors": original["selectors"],
        "source": original["source"],
        "baseline": descriptor,
        "target": TARGET,
        "candidate": KEY,
        "original_registration_sha256": hi.file_sha(paths["original_registration"]),
        "thread_cap": 4,
        "test_scope": TEST_SCOPE,
    }
    if any(registration.get(key) != value for key, value in expected.items()):
        raise ValueError("registered ablation contract mismatch")
    if not re.fullmatch(r"[0-9a-f]{40}", registration.get("producer_commit", "")):
        raise ValueError("producer commit must be explicit verified Git commit")
    pins = registration.get("source_pins", {})
    if set(pins) != set(PIN_FILES) or any(hi.file_sha(ROOT / name) != pins[name] for name in PIN_FILES):
        raise ValueError("registered source code pin mismatch")
    runtime = hi.runtime_manifest()
    if registration.get("runtime") != {k: v for k, v in runtime.items() if k != "files"}:
        raise ValueError("registered runtime mismatch")


def register(output, evidence_root, source, experiment, original_registration, producer_commit):
    output, evidence_root = Path(output), Path(evidence_root)
    if output.exists() or output.is_symlink() or evidence_root.exists() or evidence_root.is_symlink():
        raise FileExistsError("registration outputs already exist; preserve them")
    if not re.fullmatch(r"[0-9a-f]{40}", producer_commit):
        raise ValueError("explicit verified producer commit required")
    paths = _paths(experiment, original_registration)
    original, _, descriptor = _baseline(paths)
    hi.check_registration(original, source)
    pins = {
        role: {"file": path.name, "bytes": path.stat().st_size, "sha256": hi.file_sha(path)}
        for role, path in paths.items()
    }
    verify_input_pins(pins, paths)
    _materialize(paths, pins)
    runtime = hi.runtime_manifest()
    value = {
        "schema": "safeflow.aml-currency-ablation-registration.v1",
        "registered_date": "09-10-2026",
        "producer_commit": producer_commit,
        "candidate": KEY,
        "target": TARGET,
        "source": original["source"],
        "original_registration_sha256": hi.file_sha(paths["original_registration"]),
        "inputs": pins,
        "baseline": descriptor,
        "feature_names": list(ablation_feature_names()),
        "removed": list(REMOVED),
        "recipe": hi.RECIPES["hgb"],
        "split_support": hi.SPLITS,
        "selectors": original["selectors"],
        "thread_cap": 4,
        "source_pins": {name: hi.file_sha(ROOT / name) for name in PIN_FILES},
        "runtime": {k: v for k, v in runtime.items() if k != "files"},
        "test_scope": TEST_SCOPE,
    }
    _check_registration(value, source, paths)
    evidence_root.mkdir(parents=True, exist_ok=False)
    hi.save_json(evidence_root / "RUNTIME_MANIFEST.json", runtime, exclusive=True)
    snapshot = evidence_root / "producer-snapshot"
    snapshot.mkdir()
    for name in PIN_FILES:
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write((ROOT / name).read_bytes())
        if hi.file_sha(target) != value["source_pins"][name]:
            raise ValueError("registration snapshot source mismatch; retained preparation")
    _check_registration(value, source, paths)
    hi.save_json(output, value, exclusive=True)
    hi.save_json(
        evidence_root / "REGISTRATION_RECEIPT.json",
        {
            "registration_sha256": hi.file_sha(output),
            "producer_commit": producer_commit,
            "fit_calls": 0,
            "predict_calls": 0,
            "cache_loads": 2,
            "cache_raw_sample_rows": 49,
        },
        exclusive=True,
    )
    return value


def run_registered(registration_path, source, experiment, original_registration, output):
    out = Path(output)
    if out.exists() or out.is_symlink():
        raise FileExistsError("run outputs already exist; preserve them")
    registration_path = Path(registration_path)
    registration = json.loads(registration_path.read_text(encoding="utf-8"))
    registration_sha = hi.file_sha(registration_path)
    paths = _paths(experiment, original_registration)
    _check_registration(registration, source, paths)
    out.mkdir(parents=True, exist_ok=False)
    result = {
        "schema": "safeflow.aml-currency-ablation-result.v1",
        "date": "09-10-2026",
        "status": "RUNNING",
        "registration_sha256": registration_sha,
        "original_registration_sha256": registration["original_registration_sha256"],
        "producer_commit": registration["producer_commit"],
        "source_sha256": hi.SOURCE_SHA,
        "target": TARGET,
        "selected_family": "hgb",
        "candidates": {},
        "call_accounting_complete": True,
        "payment_quality_improved": False,
        "native_activation": False,
        "test_scope": registration["test_scope"],
    }
    checkpoint = out / "CHECKPOINT.json"
    for kind in ("preprocess_fit", "fit", "load", "transform", "predict", "reload_process"):
        result.setdefault("calls", {})[kind] = {"attempted": 0, "completed": 0, "wall_s": 0.0}
        result[kind + "_calls"] = result[kind + "_completed_calls"] = 0
    candidate = {"family": "hgb", "view": "sender", "features": list(ablation_feature_names()), "status": "PREPARING"}
    result["candidates"][KEY] = candidate
    started = time.perf_counter()

    def call(kind, function, *args):
        return hi.measured_call(result, kind, function, *args, checkpoint_path=checkpoint)

    try:
        hi.save_json(checkpoint, result)
        features, mapping, masks = _materialize(paths, registration["inputs"], result, checkpoint)
        _check_registration(registration, source, paths)
        if hi.file_sha(registration_path) != registration_sha:
            raise ValueError("registration changed during materialization")
        np.savez_compressed(out / "row-mapping.npz", **mapping)
        preprocessor, categorical_mask = hi._preprocessor(features, "hgb")
        model = HistGradientBoostingClassifier(**registration["recipe"], categorical_features=categorical_mask)
        with threadpool_limits(limits=4):
            train = call("preprocess_fit", preprocessor.fit_transform, features.loc[masks["train"]])
            validation = call("transform", preprocessor.transform, features.loc[masks["validation"]])
            candidate["status"] = "FITTING"
            call("fit", model.fit, train, mapping["labels"][masks["train"]])
            validation_scores = call("predict", model.predict_proba, validation)[:, 1]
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
            "feature_names": list(ablation_feature_names()),
            "model": model,
            "preprocessor": preprocessor,
            "registration_sha256": registration_sha,
            "source_sha256": hi.SOURCE_SHA,
            "native_payment_compatible": False,
        }
        model_path = out / f"{KEY}.joblib"
        joblib.dump(artifact, model_path, compress=1)
        np.savez_compressed(out / f"{KEY}-validation.npz", scores=validation_scores)
        candidate.update(
            {
                "selectors": selectors,
                "model_sha256": hi.file_sha(model_path),
                "validation": hi._score_report(
                    mapping["labels"][masks["validation"]],
                    validation_scores,
                    mapping["days"][masks["validation"]],
                    selectors,
                ),
            }
        )
        sample_ids = np.unique(np.r_[np.arange(32), np.flatnonzero(mapping["labels"][masks["validation"]])[:32]])
        with threadpool_limits(limits=4):
            sample_scores = call("predict", model.predict_proba, validation[sample_ids])[:, 1]
        sample = out / f"{KEY}-reload-sample.npz"
        raw = out / f"{KEY}-reload-raw.json"
        np.savez_compressed(sample, encoded=validation[sample_ids], expected=sample_scores)
        sample_frame = features.loc[masks["validation"]].iloc[sample_ids]
        hi.save_json(
            raw, {"columns": list(sample_frame.columns), "data": sample_frame.to_numpy().tolist()}, exclusive=True
        )
        receipt = out / f"{KEY}-reload.json"
        child = hi.run_reload_process(
            result,
            candidate,
            [
                sys.executable,
                "-X",
                "utf8",
                str(ROOT / "scripts/phase4/aml_receiver_experiment.py"),
                "reload-check",
                "--model",
                str(model_path),
                "--sample",
                str(sample),
                "--raw-features",
                str(raw),
                "--receipt",
                str(receipt),
            ],
            receipt,
            out / "reload.stdout.log",
            out / "reload.stderr.log",
            checkpoint,
        )
        if child.returncode != 0 or candidate.get("reload", {}).get("status") != "PASS":
            raise RuntimeError("ablation reload failed; retained outputs")
        candidate["status"] = "VALIDATION_COMPLETE"
        _check_registration(registration, source, paths)
        if hi.file_sha(registration_path) != registration_sha:
            raise ValueError("registration changed before freeze")
        result["status"] = "VALIDATION_FROZEN_BEFORE_TEST"
        hi.save_json(out / "VALIDATION_FREEZE.json", result, exclusive=True)
        model_pin = {"file": model_path.name, "bytes": model_path.stat().st_size, "sha256": candidate["model_sha256"]}
        loaded = call("load", load_verified, model_path, model_pin, joblib.load)
        if loaded["feature_names"] != candidate["features"] or loaded["registration_sha256"] != registration_sha:
            raise ValueError("ablation artifact changed after freeze")
        with threadpool_limits(limits=4):
            test = call("transform", loaded["preprocessor"].transform, features.loc[masks["development-test"]])
            scores = call("predict", loaded["model"].predict_proba, test)[:, 1]
        np.savez_compressed(out / f"{KEY}-development-test.npz", scores=scores)
        candidate["development-test"] = hi._score_report(
            mapping["labels"][masks["development-test"]], scores, mapping["days"][masks["development-test"]], selectors
        )
        candidate["format_breakdown"] = {
            fmt: hi._score_report(
                mapping["labels"][masks["development-test"]][mask],
                scores[mask],
                mapping["days"][masks["development-test"]][mask],
                selectors,
            )
            for fmt in np.unique(mapping["formats"])
            if (mask := mapping["formats"][masks["development-test"]] == fmt).any()
        }
        _, original_result, _ = _baseline(paths)
        baseline = original_result["candidates"]["hgb-sender"]
        result["contrasts"] = {
            split: _contrast(candidate[split], baseline[split]) for split in ("validation", "development-test")
        }
        _check_registration(registration, source, paths)
        if hi.file_sha(registration_path) != registration_sha or hi.file_sha(model_path) != candidate["model_sha256"]:
            raise ValueError("final registration/artifact mismatch")
        result["final_source_producer_runtime_registration_check"] = "PASS"
        result["status"] = "MEASURED_DEVELOPMENT_RESULT"
    except BaseException as exc:
        result["status"] = "FAILED_RETAINED"
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        result["elapsed_wall_s"] = time.perf_counter() - started
        hi.save_json(checkpoint, result)
        hi.save_json(out / "CURRENCY_ABLATION_RESULT.json", result, exclusive=True)
    return result


def _contrast(candidate, baseline):
    result = {"ap_delta": candidate["ap"] - baseline["ap"], "operating_points": {}}

    def differences(new, old):
        return {
            field: None if new[field] is None or old[field] is None else new[field] - old[field]
            for field in ("recall", "fpr", "precision", "flags")
        }

    for name, point in candidate["operating_points"].items():
        old = baseline["operating_points"][name]
        result["operating_points"][name] = (
            None
            if point["pooled"] is None or old["pooled"] is None
            else {
                "pooled": differences(point["pooled"], old["pooled"]),
                "daily": {day: differences(row, old["daily"][day]) for day, row in point["daily"].items()},
            }
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("register", "run"):
        sub = commands.add_parser(command)
        for name in ("source", "experiment", "original-registration", "output"):
            sub.add_argument("--" + name, required=True)
        if command == "register":
            sub.add_argument("--evidence-root", required=True)
            sub.add_argument("--producer-commit", required=True)
        else:
            sub.add_argument("--registration", required=True)
    args = parser.parse_args()
    if args.command == "register":
        register(
            args.output,
            args.evidence_root,
            args.source,
            args.experiment,
            args.original_registration,
            args.producer_commit,
        )
    else:
        run_registered(args.registration, args.source, args.experiment, args.original_registration, args.output)


if __name__ == "__main__":
    main()
