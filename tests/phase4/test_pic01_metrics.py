import pytest

from scripts.phase4.pic01_metrics import score_results


def claim(verdict):
    return {"kind": "own_account", "expected": True, "object_ref": "X", "time": "current", "verdict": verdict}


def case(index, verdict):
    return {
        "id": f"c{index}",
        "family": f"f{index}",
        "gold": {"claims": [claim(verdict)], "summary": verdict, "eligibility": "eligible"},
    }


def test_hand_worked_denominators_include_abstentions_and_uncheckable_cases():
    cases = [case(1, "contradicted"), case(2, "contradicted"), case(3, "supported"), case(4, "unknown")]
    predictions = [
        {"id": "c1", "claims": [claim("contradicted")], "summary": "contradicted"},
        {"id": "c2", "claims": [claim("unknown")], "summary": "unknown"},
        {"id": "c3", "claims": [claim("contradicted")], "summary": "contradicted"},
        {"id": "c4", "claims": [], "summary": "not_applicable"},
    ]
    result = score_results(cases, predictions)
    assert result["contradiction_recall"] == 0.5
    assert result["counts"]["gold_contradictions"] == 2
    assert result["false_warning_rate"] == 0.5
    assert result["fact_coverage"] == 0.75
    assert result["decision_coverage"] == 0.5
    assert result["eligible_decision_coverage"] == 2 / 3


@pytest.mark.parametrize("ids", [[], ["c1", "c1"], ["c2"]])
def test_missing_duplicate_or_foreign_predictions_are_rejected(ids):
    predictions = [{"id": value, "claims": [], "summary": "error"} for value in ids]
    with pytest.raises(ValueError, match="match exactly once"):
        score_results([case(1, "contradicted")], predictions)


def test_wrong_claim_warning_is_not_a_true_positive_and_error_retains_denominator():
    wrong = {**claim("contradicted"), "expected": False}
    result = score_results(
        [case(1, "contradicted"), case(2, "contradicted")],
        [
            {"id": "c1", "claims": [wrong, wrong], "summary": "contradicted"},
            {"id": "c2", "claims": [], "summary": "error"},
        ],
    )
    assert result["counts"]["gold_contradictions"] == 2
    assert result["counts"]["correct_contradictions"] == 0
    assert result["counts"]["predicted_contradictions"] == 1
    assert result["counts"]["unsupported_warning_claims"] == 1
    assert result["counts"]["error"] == 1
    assert result["contradiction_recall"] == 0


def test_unrelated_definite_answer_does_not_count_as_eligible_claim_coverage():
    sample = case(1, "contradicted")
    sample["text"] = "Это ваш счёт."
    predicted = {**claim("supported"), "object_ref": "Y", "quote": sample["text"]}
    result = score_results([sample], [{"id": "c1", "claims": [predicted], "summary": "supported"}])
    assert result["eligible_decision_coverage"] == 1
    assert result["eligible_claim_decision_coverage"] == 0
    assert result["semantic_claim_recall"] == 0
    assert result["counts"]["content_matches_without_object"] == 1
    assert result["counts"]["correct_semantic_claims"] == 0
    assert result["binding_accuracy_given_content_match"] == 0
    assert result["counts"]["quotes_present_in_input"] == 1


def test_false_supported_answers_and_invented_support_are_counted_separately():
    cases = [case(1, "contradicted"), case(2, "unknown"), case(3, "supported")]
    predictions = [{"id": f"c{i}", "claims": [claim("supported")], "summary": "supported"} for i in [1, 2, 3]]
    result = score_results(cases, predictions)
    assert result["counts"]["supported_claims"] == 3
    assert result["counts"]["correct_supported_claims"] == 1
    assert result["counts"]["false_supported_claims"] == 1
    assert result["counts"]["unsupported_supported_claims"] == 2
    assert result["support_precision"] == 1 / 3
    assert result["by_kind"]["own_account"]["supported_claims"] == 3
    assert result["by_kind"]["own_account"]["correct_supported_claims"] == 1
