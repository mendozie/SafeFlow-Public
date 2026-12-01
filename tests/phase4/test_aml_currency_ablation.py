import numpy as np
import pandas as pd
import pytest

from scripts.phase4.aml_currency_ablation import (
    ablation_feature_names,
    load_verified,
    register,
    run_registered,
    select_ablation_features,
    verify_input_pins,
)
from scripts.phase4.aml_prefix import feature_names


def packet():
    rows = 4
    cache = pd.DataFrame({name: np.arange(rows, dtype=float) for name in feature_names("bank_local")})
    cache["payment_currency"] = ["USD", "EUR", "USD", "USD"]
    cache["payment_format"] = ["ACH", "Wire", "ACH", "ACH"]
    cache.insert(0, "row_index", [7, 8, 9, 10])
    cache.attrs["view"] = "bank_local"
    mapping = {
        "row_indices": np.array([7, 8, 9, 10], dtype=np.int64),
        "labels": np.array([0, 0, 1, 1], dtype=np.int8),
        "days": np.array([1, 5, 6, 8], dtype=np.int32),
        "formats": np.array(["ACH", "Wire", "ACH", "ACH"]),
    }
    return cache, mapping


def test_exact_twelve_feature_ablation_preserves_values_and_categories():
    cache, mapping = packet()
    actual = select_ablation_features(cache, mapping)
    assert tuple(actual.columns) == ablation_feature_names()
    assert len(actual.columns) == 12
    assert {
        "sender_out_count_log1p",
        "sender_unique_receivers_log1p",
        "sender_last_out_minutes_log1p",
        "sender_receiver_count_log1p",
        "payment_currency",
        "payment_format",
    }.issubset(actual.columns)
    assert not {
        "row_index",
        "label",
        "sender_mean_paid_log1p",
        "amount_to_sender_mean_log1p",
        "sender_currency_history_missing",
        "sender_mean_zero",
    }.intersection(actual.columns)
    pd.testing.assert_frame_equal(actual, cache.loc[:, list(ablation_feature_names())])


@pytest.mark.parametrize("mutation", ["foreign", "missing", "row_order", "label", "days", "format", "nan", "view"])
def test_rejects_foreign_schema_and_cache_mapping_mismatches(mutation):
    cache, mapping = packet()
    if mutation == "foreign":
        cache["private_actor"] = 0
    elif mutation == "missing":
        cache = cache.drop(columns=["sender_mean_zero"])
    elif mutation == "row_order":
        mapping["row_indices"] = mapping["row_indices"][::-1]
    elif mutation == "label":
        mapping["labels"][0] = 2
    elif mutation == "days":
        mapping["days"][0] = 11
    elif mutation == "format":
        mapping["formats"][0] = "Wire"
    elif mutation == "nan":
        cache.loc[0, "sender_out_count_log1p"] = float("nan")
    elif mutation == "view":
        cache.attrs["view"] = "global"
    with pytest.raises(ValueError):
        select_ablation_features(cache, mapping)


def test_pin_mismatch_rejected_without_modifying_source(tmp_path):
    import hashlib

    path = tmp_path / "cached.bin"
    path.write_bytes(b"literal source")
    pin = {"feature_cache": {"file": path.name, "bytes": 14, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}
    verify_input_pins(pin, {"feature_cache": path})
    path.write_bytes(b"changed source")
    with pytest.raises(ValueError, match="pin"):
        verify_input_pins(pin, {"feature_cache": path})
    assert path.read_bytes() == b"changed source"


def test_existing_outputs_rejected_before_admission_and_preserved(tmp_path):
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    sentinel = occupied / "sentinel"
    sentinel.write_bytes(b"preserve")
    with pytest.raises(FileExistsError):
        run_registered("missing", "missing", "missing", "missing", occupied)
    reg = tmp_path / "registration.json"
    reg.write_text("preserve", encoding="utf-8")
    with pytest.raises(FileExistsError):
        register(reg, occupied, "missing", "missing", "missing", "a" * 40)
    assert reg.read_text() == "preserve"
    assert sentinel.read_bytes() == b"preserve"


def test_verified_load_rejects_changed_bytes_before_serializer(tmp_path):
    import hashlib

    path = tmp_path / "cache"
    path.write_bytes(b"expected")
    pin = {"file": path.name, "bytes": 8, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    seen = []

    def loader(stream):
        seen.append(stream.read())
        return "loaded"

    assert load_verified(path, pin, loader) == "loaded"
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="pin"):
        load_verified(path, pin, loader)
    assert seen == [b"expected"]


@pytest.mark.parametrize("failure", [None, "pre_fit_pin", "test_predict"])
def test_fake_backend_freezes_before_test_once_and_retains_failed_attempts(tmp_path, monkeypatch, failure):
    """Lifecycle unit control only: no real estimator/preprocessor or subprocess."""
    import json
    from types import SimpleNamespace

    from scripts.phase4 import aml_currency_ablation as module

    source_reg = tmp_path / "new-registration.json"
    source_reg.write_text(
        json.dumps(
            {
                "original_registration_sha256": "original",
                "producer_commit": "a" * 40,
                "test_scope": module.TEST_SCOPE,
                "inputs": {},
                "recipe": module.hi.RECIPES["hgb"],
                "selectors": {
                    "fpr_001": {"fpr_max": 0.001, "precision_min": 0.0},
                    "strict": {"fpr_max": 0.005, "precision_min": 0.5},
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "fresh"
    count = 116
    data = pd.DataFrame({name: np.tile([0.1, 0.9], count // 2) for name in ablation_feature_names()})
    data["payment_currency"], data["payment_format"] = "USD", "ACH"
    labels = np.tile([0, 1], count // 2).astype(np.int8)
    days = np.r_[np.ones(16, int), np.repeat([6, 7], 32), np.repeat([8, 9, 10], 12)]
    mapping = {"labels": labels, "days": days, "row_indices": np.arange(count), "formats": np.repeat("ACH", count)}
    masks = {"train": days <= 5, "validation": np.isin(days, [6, 7]), "development-test": days >= 8}
    events = []
    held = {}
    checks = 0

    def check(*args):
        nonlocal checks
        checks += 1
        if failure == "pre_fit_pin" and checks == 2:
            raise ValueError("changed cache pin")

    class Preprocessor:
        def fit_transform(self, frame):
            events.append(("preprocess_fit", len(frame)))
            return self.transform(frame)

        def transform(self, frame):
            return frame.drop(columns=["payment_currency", "payment_format"]).to_numpy()

    class Estimator:
        def __init__(self, **kwargs):
            self.predictions = 0

        def fit(self, X, y):
            events.append(("fit", len(y)))
            return self

        def predict_proba(self, X):
            self.predictions += 1
            if self.predictions == 3:
                frozen = json.loads((out / "VALIDATION_FREEZE.json").read_text())
                assert frozen["status"] == "VALIDATION_FROZEN_BEFORE_TEST"
                assert "development-test" not in frozen["candidates"][module.KEY]
                assert frozen["candidates"][module.KEY]["features"] == list(ablation_feature_names())
                if failure == "test_predict":
                    raise RuntimeError("fake test failure")
            events.append(("predict", self.predictions))
            return np.column_stack([1 - X[:, 0], X[:, 0]])

    def dump(artifact, path, **kwargs):
        held["artifact"] = artifact
        path.write_bytes(b"task-owned fake artifact")

    def reload(parent, candidate, *args):
        candidate["reload"] = {"status": "PASS"}
        return SimpleNamespace(returncode=0)

    selectors = {key: {"threshold": 0.1, "tp": 32, "fp": 32} for key in ("fpr_001", "strict")}
    old = {
        split: module.hi._score_report(labels[m], np.full(m.sum(), 0.9), days[m], selectors)
        for split, m in masks.items()
        if split != "train"
    }
    monkeypatch.setattr(module, "_check_registration", check)
    monkeypatch.setattr(module, "_materialize", lambda *args: (data, mapping, masks))
    monkeypatch.setattr(module, "_baseline", lambda *args: (None, {"candidates": {"hgb-sender": old}}, None))
    monkeypatch.setattr(module.hi, "_preprocessor", lambda *args: (Preprocessor(), np.zeros(12, bool)))
    monkeypatch.setattr(module, "HistGradientBoostingClassifier", Estimator)
    monkeypatch.setattr(module.joblib, "dump", dump)
    monkeypatch.setattr(module.joblib, "load", lambda *args: held["artifact"])
    monkeypatch.setattr(module.hi, "run_reload_process", reload)
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            run_registered(source_reg, "source", "old-experiment", "old-registration", out)
    else:
        run_registered(source_reg, "source", "old-experiment", "old-registration", out)
    result = json.loads((out / "CURRENCY_ABLATION_RESULT.json").read_text())
    assert result["status"] == ("FAILED_RETAINED" if failure else "MEASURED_DEVELOPMENT_RESULT")
    assert result["fit_calls"] == result["fit_completed_calls"] == (0 if failure == "pre_fit_pin" else 1)
    if failure == "pre_fit_pin":
        assert events == []
    else:
        assert events[0] == ("preprocess_fit", 16)
        assert sum(name == "fit" for name, _ in events) == 1
        if failure == "test_predict":
            assert result["predict_calls"] == 3 and result["predict_completed_calls"] == 2
            assert not (out / f"{module.KEY}-development-test.npz").exists()
        else:
            assert result["predict_calls"] == result["predict_completed_calls"] == 3
            frozen = json.loads((out / "VALIDATION_FREEZE.json").read_text())
            for key in ("features", "selectors", "model_sha256"):
                assert result["candidates"][module.KEY][key] == frozen["candidates"][module.KEY][key]


def test_contrast_preserves_undefined_daily_precision_without_crashing():
    from scripts.phase4 import aml_currency_ablation as module

    y = np.array([0, 1, 0, 1])
    d = np.array([8, 8, 9, 9])
    selectors = {"fpr_001": {"threshold": 0.8, "tp": 1, "fp": 0}}
    old = module.hi._score_report(y, np.array([0.1, 0.9, 0.1, 0.9]), d, selectors)
    new = module.hi._score_report(y, np.array([0.1, 0.9, 0.1, 0.1]), d, selectors)
    contrast = module._contrast(new, old)
    assert contrast["operating_points"]["fpr_001"]["daily"]["9"]["precision"] is None
    assert contrast["operating_points"]["fpr_001"]["daily"]["9"]["flags"] == -1
