import pytest

from scripts.phase4.pic01_compare import family_reweighting, finite_suite_decision


def row(identifier, family, gold, correct):
    return {"id": identifier, "family": family, "gold_contradictions": gold, "correct_contradictions": correct}


def test_paired_reweighting_preserves_gold_and_reports_effect_concentration():
    base = [row("a", "f1", 2, 1), row("b", "f2", 1, 1), row("guard", "g", 0, 0)]
    candidate = [row("a", "f1", 2, 2), row("b", "f2", 1, 1), row("guard", "g", 0, 0)]
    first = family_reweighting(base, candidate, ["f1", "f2"], seed=42, repetitions=500)
    assert first["delta_micro_recall"] == pytest.approx(1 / 3)
    assert first["positive_families"] == 1
    assert first["negative_families"] == 0
    assert first["maximum_positive_gain_share"] == 1
    assert first["undefined_replicates"] == 0
    assert first["percentile_interval_95"] == [0, 0.5]
    assert first == family_reweighting(base, candidate, ["f2", "f1"], seed=42, repetitions=500)


def test_zero_effect_remains_zero_in_every_reweighted_sample():
    records = [row("a", "f1", 2, 1), row("b", "f2", 1, 0)]
    result = family_reweighting(records, records, ["f1", "f2"], seed=42, repetitions=200)
    assert result["percentile_interval_95"] == [0, 0]
    assert result["maximum_positive_gain_share"] is None


def test_primary_family_with_no_gold_contradiction_is_rejected_instead_of_conditionally_dropped():
    records = [row("a", "f1", 2, 1), row("b", "f2", 0, 0)]
    with pytest.raises(ValueError, match="every primary family"):
        family_reweighting(records, records, ["f1", "f2"], seed=42, repetitions=200)


def test_unpaired_or_inconsistent_records_are_rejected():
    records = [row("a", "f1", 2, 1), row("b", "f2", 1, 0)]
    with pytest.raises(ValueError, match="paired"):
        family_reweighting(records, records[:1], ["f1", "f2"], seed=42, repetitions=200)
    changed = [row("a", "f1", 3, 1), row("b", "f2", 1, 0)]
    with pytest.raises(ValueError, match="gold"):
        family_reweighting(records, changed, ["f1", "f2"], seed=42, repetitions=200)


def decision_inputs():
    metrics = {
        "counts": {
            "gold_contradictions": 10,
            "correct_contradictions": 10,
            "noncontradictory": 20,
            "false_warning": 0,
            "error": 0,
            "false_supported_claims": 0,
        },
        "case_records": [
            {"family": "guard", "unsupported_warning_claims": 0, "unsupported_supported_claims": 0, "error": 0}
        ],
        "contradiction_recall": 1,
        "false_warning_rate": 0,
        "contradiction_precision": 1,
        "support_precision": 1,
        "fact_coverage": 0.75,
        "eligible_decision_coverage": 1,
        "eligible_claim_decision_coverage": 1,
        "semantic_claim_recall": 1,
        "semantic_claim_precision": 1,
        "quote_present_in_input_rate": 1,
        "by_kind": {
            kind: {
                "gold_contradictions": n,
                "correct_contradictions": n,
                "gold_eligible_claims": n * 2,
                "eligible_definite_claims": n * 2,
                "supported_claims": n,
                "correct_supported_claims": n,
                "predicted_contradictions": n,
            }
            for kind, n in [("own_account", 4), ("payment_state", 4), ("cancel_action", 2)]
        },
    }
    baseline = {**metrics, "contradiction_recall": 0.9, "counts": {**metrics["counts"], "correct_contradictions": 9}}
    weighting = {"positive_families": 3, "maximum_positive_gain_share": 0.4, "percentile_interval_95": [0.01, 0.3]}
    criteria = {
        "minimum_delta_recall": 0.1,
        "minimum_positive_families": 3,
        "maximum_gain_share": 0.5,
        "maximum_false_warning_rate": 0.05,
        "maximum_false_warning_delta": 0.02,
        "minimum_precision": 0.95,
        "minimum_support_precision": 0.95,
        "minimum_fact_coverage": 0.5,
        "minimum_eligible_coverage": 0.9,
        "minimum_semantic_recall": 0.9,
        "minimum_semantic_precision": 0.95,
        "minimum_kind_recall": 0.75,
        "minimum_kind_eligible_coverage": 0.85,
        "minimum_kind_precision": 0.95,
        "minimum_kind_support_precision": 0.95,
    }
    return baseline, metrics, weighting, {"guard"}, criteria


def test_exact_ten_percentage_point_gain_is_not_lost_to_float_subtraction():
    result = finite_suite_decision(*decision_inputs())
    assert result["verdict"] == "PASS_FINITE_SUITE"


def test_baseline_runtime_error_cannot_be_used_as_comparative_success():
    values = decision_inputs()
    values[0]["counts"]["error"] = 1
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    assert any(c["name"] == "baseline_technical_errors" and not c["pass"] for c in result["checks"])


def test_wrong_definite_answer_on_guard_case_fails_even_with_good_global_rates():
    values = decision_inputs()
    values[1]["case_records"][0]["unsupported_supported_claims"] = 1
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    assert any(c["name"] == "hard_guard_wrong_definite_claims" and not c["pass"] for c in result["checks"])


def test_baseline_hard_guards_are_not_waived_for_comparative_gain():
    values = decision_inputs()
    # Do not mutate the candidate's shared test-fixture containers.
    values[0]["counts"] = {**values[0]["counts"], "false_supported_claims": 1}
    values[0]["case_records"] = [
        {"family": "guard", "unsupported_warning_claims": 0, "unsupported_supported_claims": 1, "error": 0}
    ]
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    failed = {check["name"] for check in result["checks"] if not check["pass"]}
    assert {"baseline_false_supported_gold_contradictions", "baseline_hard_guard_wrong_definite_claims"} <= failed


def test_strong_aggregate_cannot_hide_losing_an_entire_target_kind():
    values = decision_inputs()
    values[1]["by_kind"]["own_account"]["correct_contradictions"] = 0
    values[1]["by_kind"]["own_account"]["eligible_definite_claims"] = 0
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    failed = {c["name"] for c in result["checks"] if not c["pass"]}
    assert {"own_account_contradiction_recall", "own_account_eligible_claim_coverage"} <= failed


def test_missing_kind_denominator_is_a_failed_guard_not_perfect_abstention():
    values = decision_inputs()
    values[1]["by_kind"].pop("cancel_action")
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"


def test_one_kind_false_warning_cannot_hide_behind_forty_correct_global_warnings():
    values = decision_inputs()
    base, candidate = values[0], values[1]
    base["counts"] = {**base["counts"], "gold_contradictions": 40, "correct_contradictions": 34, "noncontradictory": 80}
    candidate["counts"] = {
        **candidate["counts"],
        "gold_contradictions": 40,
        "correct_contradictions": 40,
        "noncontradictory": 80,
        "false_warning": 1,
    }
    candidate.update(contradiction_precision=40 / 41, false_warning_rate=1 / 80)
    candidate["by_kind"]["own_account"].update(
        gold_contradictions=6, correct_contradictions=6, predicted_contradictions=7
    )
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    assert any(c["name"] == "own_account_contradiction_precision" and not c["pass"] for c in result["checks"])


def test_kind_support_precision_is_required_even_when_global_support_is_good():
    values = decision_inputs()
    values[1]["by_kind"]["cancel_action"].update(supported_claims=7, correct_supported_claims=6)
    result = finite_suite_decision(*values)
    assert result["verdict"] == "FAIL_FINITE_SUITE"
    assert any(c["name"] == "cancel_action_support_precision" and not c["pass"] for c in result["checks"])
