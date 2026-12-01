"""Frozen transfer contracts use literal packets; no learner is invoked."""

import hashlib
import json
from copy import deepcopy

import pytest

from scripts.phase4.aml_prefix import feature_names
from scripts.phase4.aml_transfer_check import (
    frozen_contrast,
    load_verified,
    register,
    run_registered,
    score_report,
    validate_ablation_bundle,
    validate_artifact,
    validate_file_pins,
    validate_hi_bundle,
    validate_li_census,
    validate_published_result_pins,
    validate_transfer_registration,
)


def hi_packet():
    registration = {
        "schema": "safeflow.aml-receiver-registration.v1",
        "producer_commit": "a" * 40,
        "target": "synthetic laundering among primary ACH/Wire",
    }
    freeze = {
        "schema": "safeflow.aml-receiver-result.v1",
        "status": "VALIDATION_FROZEN_BEFORE_TEST",
        "producer_commit": "a" * 40,
        "registration_sha256": "b" * 64,
        "target": registration["target"],
        "selected_family": "hgb",
        "fit_calls": 8,
        "candidates": {},
    }
    for family in ("logistic", "hgb"):
        for view in ("payment", "sender", "bank_local", "global"):
            freeze["candidates"][f"{family}-{view}"] = {
                "family": family,
                "view": view,
                "features": list(feature_names(view)),
                "status": "VALIDATION_COMPLETE",
                "model_sha256": "c" * 64,
                "selectors": {"fpr_001": {"threshold": 0.8, "tp": 3, "fp": 0}, "strict": None},
                "reload": {"status": "PASS", "model_sha256": "c" * 64},
            }
    result = deepcopy(freeze)
    result["status"] = "MEASURED_DEVELOPMENT_RESULT"
    result["final_source_producer_runtime_registration_check"] = "PASS"
    return registration, result, freeze


def test_result_changed_selector_cannot_replace_validation_freeze():
    registration, result, freeze = hi_packet()
    result["candidates"]["hgb-bank_local"]["selectors"]["fpr_001"]["threshold"] = 0.7
    with pytest.raises(ValueError, match="freeze"):
        validate_hi_bundle(registration, result, freeze, "b" * 64)


@pytest.mark.parametrize("violation", ["family", "registration", "feature", "reload"])
def test_consistent_but_unqualified_hi_bundle_is_rejected(violation):
    registration, result, freeze = hi_packet()
    for packet in (result, freeze):
        if violation == "family":
            packet["selected_family"] = "logistic"
        elif violation == "registration":
            packet["registration_sha256"] = "d" * 64
        elif violation == "feature":
            packet["candidates"]["hgb-bank_local"]["features"][0] = "label"
        else:
            packet["candidates"]["hgb-global"]["reload"]["status"] = "FAILED"
    with pytest.raises(ValueError):
        validate_hi_bundle(registration, result, freeze, "b" * 64)


@pytest.mark.parametrize("name", ["source.csv", "hgb-sender.joblib"])
def test_changed_raw_source_or_owned_model_cannot_pass_file_admission(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"registered bytes")
    pins = {name: {"bytes": 16, "sha256": hashlib.sha256(b"registered bytes").hexdigest()}}
    validate_file_pins({name: path}, pins)
    path.write_bytes(b"unregistered raw bytes")
    with pytest.raises(ValueError, match="source mismatch"):
        validate_file_pins({name: path}, pins)


def test_wire_without_positives_has_unsupported_ap_and_recall_but_actual_fp():
    report = score_report([0, 0, 0], [0.8, 0.9, 0.2], [8, 8, 9], {"strict": {"threshold": 0.8}})
    assert report["ap"] is None
    assert report["status"] == "UNSUPPORTED_NO_POSITIVES"
    assert report["support"] == {"rows": 3, "positive": 0, "negative": 3}
    point = report["operating_points"]["strict"]
    assert point["threshold"] == 0.8
    assert point["pooled"]["fp"] == 2
    assert point["pooled"]["recall"] is None
    assert point["strict_gate"] is False


def test_existing_execution_output_is_rejected_before_any_input_or_model_access(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    marker = out / "RESULT.json"
    marker.write_bytes(b"prior result must remain")
    with pytest.raises(FileExistsError):
        run_registered(
            tmp_path / "absent-registration", tmp_path / "absent-source", out, tmp_path / "absent-inputs", "a" * 64
        )
    assert marker.read_bytes() == b"prior result must remain"


def test_fixed_threshold_includes_the_whole_tie_and_null_never_becomes_zero_alert_success():
    report = score_report([1, 0, 0], [0.8, 0.8, 0.1], [8, 8, 9], {"strict": {"threshold": 0.8}, "fpr_001": None})
    assert report["ap"] == 0.5
    point = report["operating_points"]["strict"]
    assert point["threshold"] == 0.8
    assert point["pooled"]["tp"] == 1
    assert point["pooled"]["fp"] == 1
    assert point["pooled"]["fn"] == 0
    assert point["pooled"]["tn"] == 1
    assert point["strict_gate"] is False
    assert report["operating_points"]["fpr_001"]["status"] == "NO_ADMISSIBLE_VALIDATION_POINT"


@pytest.mark.parametrize("violation", ["native", "feature", "origin"])
def test_artifact_metadata_rejects_native_claim_truth_feature_or_other_registration(violation):
    candidate = {
        "family": "hgb",
        "view": "sender",
        "features": list(feature_names("sender")),
        "registration_sha256": "b" * 64,
        "source_sha256": "e" * 64,
    }
    artifact = {
        "schema": "safeflow.external-aml-artifact.v1",
        "family": "hgb",
        "view": "sender",
        "target": "synthetic laundering among primary ACH/Wire",
        "feature_names": list(feature_names("sender")),
        "registration_sha256": "b" * 64,
        "source_sha256": "e" * 64,
        "native_payment_compatible": False,
    }
    if violation == "native":
        artifact["native_payment_compatible"] = True
    elif violation == "feature":
        artifact["feature_names"][0] = "Is Laundering"
    else:
        artifact["registration_sha256"] = "d" * 64
    with pytest.raises(ValueError, match="artifact"):
        validate_artifact(artifact, candidate)


@pytest.mark.parametrize("violation", ["source", "runtime", "thread", "primary"])
def test_registration_cannot_change_source_runtime_budget_or_primary_view(violation):
    runtime = {"python": "3.14.7", "selected_distribution_manifest_sha256": "a" * 64}
    registration = {
        "schema": "safeflow.aml-transfer-registration.v1",
        "source": {
            "version": 8,
            "file": "LI-Small_Trans.csv",
            "bytes": 650422357,
            "sha256": "f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d",
        },
        "runtime": runtime.copy(),
        "thread_cap": 4,
        "primary_view": "bank_local",
        "target": "synthetic laundering among primary ACH/Wire",
        "fit_allowed": False,
        "retuning_allowed": False,
        "native_payment_compatible": False,
    }
    validate_transfer_registration(registration, runtime)
    if violation == "source":
        registration["source"]["sha256"] = "d" * 64
    elif violation == "runtime":
        registration["runtime"]["selected_distribution_manifest_sha256"] = "d" * 64
    elif violation == "thread":
        registration["thread_cap"] = 8
    else:
        registration["primary_view"] = "global"
    with pytest.raises(ValueError):
        validate_transfer_registration(registration, runtime)


def test_failed_input_admission_retains_zero_call_failure_receipt(tmp_path):
    out = tmp_path / "new-output"
    with pytest.raises(FileNotFoundError):
        run_registered(tmp_path / "missing-reg", tmp_path / "missing-csv", out, tmp_path / "missing-inputs", "a" * 64)
    saved = json.loads((out / "CHECKPOINT.json").read_text())
    assert saved["status"] == "FAILED_RETAINED_EVIDENCE"
    assert saved["fit_calls"] == saved["load_calls"] == saved["transform_calls"] == saved["predict_calls"] == 0
    assert saved["calls"] == {}
    assert json.loads((out / "FAILURE_RECEIPT.json").read_text())["error"].startswith("FileNotFoundError:")


def ablation_packet():
    original, hi_result, _ = hi_packet()
    original.update(
        source={"sha256": "e" * 64},
        runtime={"python": "3.14.7"},
        recipes={"hgb": {"max_iter": 160}},
        selectors={"strict": {"precision_min": 0.5}},
    )
    names = [
        "amount_paid_log1p",
        "payment_currency",
        "payment_format",
        "hour_sin",
        "hour_cos",
        "same_bank",
        "self_payment",
        "sender_out_count_log1p",
        "sender_unique_receivers_log1p",
        "sender_last_out_minutes_log1p",
        "sender_history_missing",
        "sender_receiver_count_log1p",
    ]
    pins = {
        role: {"bytes": 16, "sha256": digest * 64}
        for role, digest in [("original_registration", "b"), ("original_result", "f"), ("original_freeze", "d")]
    }
    registration = {
        "schema": "safeflow.aml-currency-ablation-registration.v1",
        "producer_commit": "9" * 40,
        "source": original["source"],
        "runtime": original["runtime"],
        "original_registration_sha256": "b" * 64,
        "feature_names": names,
        "recipe": original["recipes"]["hgb"],
        "selectors": original["selectors"],
        "baseline": {
            "key": "hgb-sender",
            "family": "hgb",
            "view": "sender",
            "features": list(feature_names("sender")),
            "model_sha256": "c" * 64,
            "selectors": hi_result["candidates"]["hgb-sender"]["selectors"],
        },
        "inputs": {role: {"file": role + ".json", **pin} for role, pin in pins.items()},
    }
    for role in [
        "feature_cache",
        "row_mapping",
        "baseline_model",
        "baseline_validation_scores",
        "baseline_test_scores",
        "baseline_raw_sample",
    ]:
        registration["inputs"][role] = {"file": role + ".npz", "bytes": 1, "sha256": "c" * 64}
    freeze = {
        "schema": "safeflow.aml-currency-ablation-result.v1",
        "status": "VALIDATION_FROZEN_BEFORE_TEST",
        "source_sha256": "e" * 64,
        "original_registration_sha256": "b" * 64,
        "registration_sha256": "8" * 64,
        "producer_commit": "9" * 40,
        "target": original["target"],
        "selected_family": "hgb",
        "candidates": {
            "hgb-sender-minus4": {
                "family": "hgb",
                "view": "sender",
                "features": names,
                "model_sha256": "7" * 64,
                "selectors": {"strict": {"threshold": 0.7, "tp": 3, "fp": 1}, "fpr_001": None},
                "status": "VALIDATION_COMPLETE",
                "reload": {"status": "PASS", "model_sha256": "7" * 64},
            }
        },
    }
    result = deepcopy(freeze)
    result.update(status="MEASURED_DEVELOPMENT_RESULT", final_source_producer_runtime_registration_check="PASS")
    return registration, result, freeze, original, hi_result, pins


@pytest.mark.parametrize("violation", ["features", "origin", "freeze", "baseline", "input"])
def test_optional_ablation_is_exact_contract_not_arbitrary_fifth_loader(violation):
    reg, result, freeze, original, hi_result, pins = ablation_packet()
    if violation == "features":
        reg["feature_names"][0] = "label"
    elif violation == "origin":
        reg["original_registration_sha256"] = "0" * 64
    elif violation == "freeze":
        result["candidates"]["hgb-sender-minus4"]["selectors"]["strict"]["threshold"] = 0.6
    elif violation == "baseline":
        reg["baseline"]["model_sha256"] = "0" * 64
    else:
        reg["inputs"]["original_result"]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        validate_ablation_bundle(reg, result, freeze, "8" * 64, original, hi_result, pins, original["runtime"])


def test_valid_optional_ablation_uses_its_own_frozen_threshold():
    reg, result, freeze, original, hi_result, pins = ablation_packet()
    candidate = validate_ablation_bundle(reg, result, freeze, "8" * 64, original, hi_result, pins, original["runtime"])
    assert set(candidate) == {"hgb-sender-minus4"}
    assert candidate["hgb-sender-minus4"]["selectors"]["strict"]["threshold"] == 0.7
    assert candidate["hgb-sender-minus4"]["registration_sha256"] == "8" * 64


@pytest.mark.parametrize("existing", ["registration", "snapshot"])
def test_registration_preserves_existing_paths_without_source_access(tmp_path, existing):
    path, snapshot = tmp_path / "registration.json", tmp_path / "snapshots"
    marker = path if existing == "registration" else snapshot
    marker.write_bytes(b"unknown prior bytes")
    with pytest.raises(FileExistsError):
        register(
            path,
            snapshot,
            source=tmp_path / "missing",
            hi_registration=tmp_path / "missing",
            hi_result=tmp_path / "missing",
            hi_freeze=tmp_path / "missing",
            hi_model_root=tmp_path / "missing",
        )
    assert marker.read_bytes() == b"unknown prior bytes"


@pytest.mark.parametrize("violation", ["primary", "split", "day"])
def test_li_census_drift_is_rejected_before_model_access(violation):
    splits = {"train": [520885, 1137], "validation": [204350, 547], "check": [299690, 793]}
    daily = {"8": [102379, 292], "9": [148832, 255], "10": [48479, 246]}
    primary = [6923826, 3431]
    if violation == "primary":
        primary[1] += 1
    elif violation == "split":
        splits["check"][0] -= 1
    else:
        daily["8"][1] -= 1
    with pytest.raises(ValueError, match="census"):
        validate_li_census(primary, splits, daily)


@pytest.mark.parametrize("extra_fp,expected", [(0, True), (1, False)])
def test_recall_gain_needs_both_actual_daily_budgets(extra_fp, expected):
    high = {
        "pooled": {"tp": 12, "positive": 20, "negative": 2000, "fp": extra_fp * 3},
        "daily": {"8": {"tp": 12, "positive": 20, "negative": 2000, "fp": extra_fp * 3}},
    }
    low = {
        "pooled": {"tp": 11, "positive": 20, "negative": 2000, "fp": 0},
        "daily": {"8": {"tp": 11, "positive": 20, "negative": 2000, "fp": 0}},
    }
    result = frozen_contrast(high, low)
    assert result["pooled_recall_delta"] == 0.05
    assert result["utility_signal"] is expected
    assert result["daily_burden_pass"] is expected


def test_currency_dependence_can_hold_with_a_negative_single_day_delta():
    baseline = {
        "pooled": {"tp": 20, "positive": 30, "negative": 3000, "fp": 0},
        "daily": {
            "8": {"tp": 8, "positive": 10, "negative": 1000, "fp": 0},
            "9": {"tp": 8, "positive": 10, "negative": 1000, "fp": 0},
            "10": {"tp": 4, "positive": 10, "negative": 1000, "fp": 0},
        },
    }
    ablation = {
        "pooled": {"tp": 18, "positive": 30, "negative": 3000, "fp": 0},
        "daily": {
            "8": {"tp": 7, "positive": 10, "negative": 1000, "fp": 0},
            "9": {"tp": 6, "positive": 10, "negative": 1000, "fp": 0},
            "10": {"tp": 5, "positive": 10, "negative": 1000, "fp": 0},
        },
    }
    measured = frozen_contrast(baseline, ablation, require_daily_nonnegative=False)
    assert measured["pooled_recall_delta"] == 2 / 30
    assert measured["daily_recall_delta"]["10"] == -0.1
    assert measured["daily_burden_pass"] is True
    assert measured["utility_signal"] is True
    assert frozen_contrast(baseline, ablation)["utility_signal"] is False


@pytest.mark.parametrize("violation", ["imported_hi", "published_hi", "imported_ca", "published_ca"])
def test_matched_result_freeze_mutation_cannot_replace_published_raw_result(violation):
    hi_sha = "ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695"
    ca_sha = "44f635350a690bb16f025277a85951aab1a891d08f2d49d096177f64001286f6"
    inputs = {
        "HI_INPUTS/RESULT.json": {"sha256": hi_sha},
        "HI_INPUTS/CURRENCY_ABLATION_RESULT.json": {"sha256": ca_sha},
    }
    published = {
        "docs/phase4/AML_RECEIVER_PREFIX_RESULT.json": hi_sha,
        "docs/phase4/AML_CURRENCY_ABLATION_RESULT.json": ca_sha,
    }
    validate_published_result_pins(inputs, published, True)
    if violation == "imported_hi":
        inputs["HI_INPUTS/RESULT.json"]["sha256"] = "0" * 64
    elif violation == "published_hi":
        published["docs/phase4/AML_RECEIVER_PREFIX_RESULT.json"] = "0" * 64
    elif violation == "imported_ca":
        inputs["HI_INPUTS/CURRENCY_ABLATION_RESULT.json"]["sha256"] = "0" * 64
    else:
        published["docs/phase4/AML_CURRENCY_ABLATION_RESULT.json"] = "0" * 64
    with pytest.raises(ValueError, match="published"):
        validate_published_result_pins(inputs, published, True)


def test_loader_consumes_exact_verified_bytes_even_if_path_changes(tmp_path):
    source = tmp_path / "owned-model.joblib"
    source.write_bytes(b"registered bytes")
    pin = {"bytes": 16, "sha256": hashlib.sha256(b"registered bytes").hexdigest()}
    seen = []

    def loader(value):
        source.write_bytes(b"different after verification")
        seen.append(hasattr(value, "read"))
        return value.read() if hasattr(value, "read") else value.read_bytes()

    actual = load_verified(source, pin, loader)
    assert seen == [True]
    assert actual == b"registered bytes"
    assert source.read_bytes() == b"different after verification"


def test_loader_is_not_called_for_unregistered_raw_bytes(tmp_path):
    source = tmp_path / "owned-model.joblib"
    source.write_bytes(b"changed bytes")
    calls = []
    with pytest.raises(ValueError):
        load_verified(source, {"bytes": 16, "sha256": hashlib.sha256(b"registered bytes").hexdigest()}, calls.append)
    assert calls == []


def test_matching_local_json_threshold_changes_still_have_unaccepted_origin():
    registration, result, freeze = hi_packet()
    for packet in (result, freeze):
        packet["candidates"]["hgb-bank_local"]["selectors"]["fpr_001"]["threshold"] = 0.7
    assert validate_hi_bundle(registration, result, freeze, "b" * 64)["bank_local"]["fpr_001"]["threshold"] == 0.7
    raw_hash = hashlib.sha256(json.dumps(result).encode()).hexdigest()
    accepted = "ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695"
    with pytest.raises(ValueError, match="published"):
        validate_published_result_pins(
            {"HI_INPUTS/RESULT.json": {"sha256": raw_hash}},
            {"docs/phase4/AML_RECEIVER_PREFIX_RESULT.json": accepted},
            False,
        )
