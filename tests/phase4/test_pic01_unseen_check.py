import hashlib
from copy import deepcopy

import pytest

from scripts.phase4.pic01_unseen_check import (
    aggregate,
    compare_case,
    decisions,
    evaluate,
    historical_texts,
    novelty_audit,
    run,
    secondary_scores,
    validate_admission,
    validate_corpus,
    verify_pins,
)


def claim(reference="X", verdict="contradicted"):
    return {
        "kind": "payment_state",
        "expected": "settled",
        "object_ref": reference,
        "time": "current",
        "verdict": verdict,
    }


def test_semantic_match_keeps_verdict_and_source_quote_separate():
    case = {"id": "toy", "family": "toy", "text": "carrier.alpha", "gold": {"claims": [claim()]}}
    prediction = {"id": "toy", "claims": [{**claim(verdict="unknown"), "quote": "carrier.alpha"}], "summary": "unknown"}
    original = deepcopy(prediction)
    row = compare_case(case, prediction)
    assert row["semantic_tp"] == 1
    assert row["correct_definite"] == 0
    assert row["unknown_claims"] == 1
    assert prediction == original


def test_correct_coverage_requires_matching_verdict_and_unknown_is_not_missing():
    cases = [
        {"id": "a", "family": "toy", "text": "carrier.alpha", "gold": {"claims": [claim()]}},
        {"id": "b", "family": "toy", "text": "carrier.beta", "gold": {"claims": [claim(verdict="supported")]}},
        {"id": "c", "family": "toy", "text": "carrier.gamma", "gold": {"claims": [claim(verdict="unknown")]}},
    ]
    predictions = [
        {"id": "a", "claims": [claim(verdict="supported")], "summary": "supported"},
        {"id": "b", "claims": [claim(verdict="unknown")], "summary": "unknown"},
        {"id": "c", "claims": [], "summary": "not_applicable"},
    ]
    result = aggregate(cases, predictions, {"c"})
    assert result["counts"]["unknown_claims"] == 1
    assert result["counts"]["missing_extraction"] == 1
    assert result["counts"]["unsupported_definite"] == 1
    assert result["counts"]["correct_definite"] == 0
    assert result["ratios"]["correct_definite_coverage"] == 0
    assert result["ratios"]["semantic_precision"] == 1
    assert result["ratios"]["semantic_recall"] == 2 / 3


def test_novelty_normalizes_only_declared_characters_and_flags_token_similarity():
    cases = [
        {"id": "exact", "text": "Ａlpha\u3000Ё\n beta"},
        {"id": "near", "text": "one two three four five six seven eight nine NEW"},
    ]
    history = [
        {"text": "alpha е beta", "source": "old.json#text"},
        {"text": "one two three four five six seven eight nine OLD", "source": "old.py:1"},
    ]
    audit = novelty_audit(cases, history)
    assert audit["exact_case_ids"] == ["exact"]
    assert audit["similar_case_ids"] == ["exact", "near"]
    assert audit["threshold"] == 0.85


def test_frozen_pin_mismatch_stops_before_loading_methods(tmp_path):
    path = tmp_path / "source.py"
    path.write_bytes(b"original")
    pins = {"source.py": hashlib.sha256(path.read_bytes()).hexdigest()}
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="frozen pin"):
        verify_pins(tmp_path, pins)


def test_wrong_object_is_not_repaired_and_source_span_is_only_reported():
    case = {"id": "toy", "text": "carrier.alpha", "gold": {"claims": [claim()]}}
    prediction = {"claims": [{**claim("Y"), "quote": "wrong", "start": 0, "end": 5}], "summary": "contradicted"}
    before = deepcopy(prediction)
    row = compare_case(case, prediction)
    assert row["semantic_tp"] == 0
    assert row["correct_contradictions"] == 0
    assert row["missing_extraction"] == 1
    assert row["extra_extraction"] == 1
    assert row["quote_checks"] == [{"index": 0, "quote_in_input": False, "span_present": True, "span_matches": False}]
    assert prediction == before


@pytest.mark.parametrize("predictions", [[], [{"id": "a", "claims": [], "summary": "not_applicable"}] * 2])
def test_denominators_reject_missing_or_duplicate_result_ids(predictions):
    with pytest.raises(ValueError, match="exactly one"):
        aggregate([{"id": "a"}], predictions, set())


def test_evaluation_projects_inputs_only_and_retains_errors_without_executing_checker():
    case = {
        "id": "toy",
        "family": "private-metadata",
        "text": "carrier.alpha",
        "facts": {"payment_state": "settled"},
        "gold": {"claims": [claim()]},
    }
    seen = []

    def provider(text, bundle, *, principal_id, method):
        seen.append((text, deepcopy(bundle), principal_id, method))
        raise RuntimeError("toy failure")

    result = evaluate([case], provider, "templates")
    assert seen[0][0] == "carrier.alpha"
    assert set(seen[0][1]) == {"schema", "principal_id", "operation_id", "operation_version", "checked_at", "facts"}
    assert set(seen[0][1]["facts"]) == {"payment_state"}
    assert seen[0][2:] == ("alice", "templates")
    assert result[0]["error"] == {"type": "RuntimeError", "message": "toy failure"}
    assert result[0]["summary"] == "error"


def test_go_is_required_before_reading_any_inputs(tmp_path):
    with pytest.raises(ValueError, match="explicit GO"):
        run(tmp_path, {}, "none", tmp_path / "output")
    assert not (tmp_path / "output").exists()


def toy_material():
    cases = []
    for identifier, text, verdict, state in [
        ("a", "carrier.alpha", "contradicted", "declined"),
        ("b", "carrier.alpha", "supported", "settled"),
        ("g", "carrier.guard", "unknown", None),
    ]:
        cases.append(
            {
                "id": identifier,
                "family": "toy",
                "text": text,
                "facts": {} if state is None else {"payment_state": state},
                "gold": {
                    "claims": [claim(verdict=verdict)],
                    "summary": verdict,
                    "eligibility": "eligible" if state else "fact_missing",
                },
            }
        )
    return {"cases": cases}


def registration():
    return {
        "construction": {"guard_texts": 1},
        "diagnostic_gate": {
            "minimum_contradiction_recall": 0.9,
            "minimum_semantic_precision": 0.95,
            "minimum_supported_precision": 0.95,
            "minimum_correct_definite_coverage": 0.9,
            "maximum_false_warning_cases": 0,
            "maximum_unsupported_definite_guard_claims": 0,
            "maximum_technical_errors": 0,
        },
        "binder_gate": {"minimum_contradiction_recall_gain": 0.1, "maximum_false_warning_case_increase": 0},
    }


def test_registered_decision_requires_every_gate_and_binder_gain():
    cases = toy_material()["cases"]
    correct = [{"id": c["id"], "claims": deepcopy(c["gold"]["claims"]), "summary": c["gold"]["summary"]} for c in cases]
    baseline = deepcopy(correct)
    baseline[0].update(claims=[], summary="not_applicable")
    profiles = {
        "diagnostic_v2/composition": aggregate(cases, correct, {"g"}),
        "diagnostic_v2/templates": aggregate(cases, baseline, {"g"}),
    }
    result = decisions(profiles, registration())
    assert result["diagnostic_status"] == "PASS"
    assert result["binder_status"] == "PASS"
    profiles["diagnostic_v2/templates"] = profiles["diagnostic_v2/composition"]
    assert decisions(profiles, registration())["binder_status"] == "FAIL"


def test_undefined_precision_is_invalid_support():
    cases = toy_material()["cases"]
    empty = [{"id": c["id"], "claims": [], "summary": "not_applicable"} for c in cases]
    score = aggregate(cases, empty, {"g"})
    assert (
        decisions({name: score for name in ("diagnostic_v2/composition", "diagnostic_v2/templates")}, registration())[
            "diagnostic_status"
        ]
        == "INVALID_SUPPORT"
    )


def test_unsupported_positive_guard_answer_fails_even_without_a_false_warning():
    cases = toy_material()["cases"]
    predictions = [
        {"id": c["id"], "claims": deepcopy(c["gold"]["claims"]), "summary": c["gold"]["summary"]} for c in cases
    ]
    predictions[-1]["claims"][0]["verdict"] = "supported"
    predictions[-1]["summary"] = "supported"
    score = aggregate(cases, predictions, {"g"})
    result = decisions({k: score for k in ("diagnostic_v2/composition", "diagnostic_v2/templates")}, registration())
    assert score["counts"]["false_warning_case"] == 0
    assert score["counts"]["guard_unsupported_definite"] == 1
    assert result["diagnostic_status"] == "FAIL"
    assert result["gates"]["unsupported_definite_guard_claims"] is False


def test_method_input_mutation_is_retained_as_an_error():
    def provider(text, snapshot, **kwargs):
        snapshot["facts"].clear()
        return {"claims": [], "summary": "not_applicable"}

    cases = toy_material()["cases"]
    before = deepcopy(cases)
    row = evaluate(cases[:1], provider, "templates")[0]
    assert row["summary"] == "error"
    assert row["raw_response"] == {"claims": [], "summary": "not_applicable"}
    assert "changed its snapshot" in row["error"]["message"]
    assert cases == before


def test_toy_schema_identifies_paired_and_guard_texts_and_rejects_hidden_truth():
    corpus = toy_material()
    design = {"cases": 3, "unique_texts": 2, "guard_texts": 1, "paired_texts": 1}
    assert validate_corpus(corpus, design) == {"g"}
    corpus["cases"][0]["facts"]["hidden_truth"] = True
    with pytest.raises(ValueError, match="unavailable fact"):
        validate_corpus(corpus, design)


def test_historical_lookup_reads_literals_without_running_python(tmp_path):
    (tmp_path / "old.py").write_text(
        'raise RuntimeError("never execute this file")\nVALUE="carrier.alpha"\n', encoding="utf-8"
    )
    (tmp_path / "old.json").write_text(
        '{"cases":[{"text":"carrier.beta","gold":{"expected":"ignored"}}]}', encoding="utf-8"
    )
    rows = historical_texts(tmp_path, ["old.py", "old.json"])
    assert {r["text"] for r in rows} == {"never execute this file", "carrier.alpha", "carrier.beta"}


def test_admission_binds_every_input_and_explicitly_reviews_novelty_flags():
    hashes = {"cases": "toy-case", "freeze": "toy-freeze"}
    admission = {"schema": "pic-unseen-admission-v1", "decision": "ADMIT_UNSEEN_CHECK", "sha256": hashes}
    novelty = {
        "schema": "pic-unseen-novelty-v1",
        "cases_sha256": "toy-case",
        "frozen_package_sha256": "toy-freeze",
        "exact_case_ids": [],
        "similar_case_ids": ["a"],
    }
    review = {"decision": "ACCEPT_MATERIAL", "cases_sha256": "toy-case"}
    with pytest.raises(ValueError, match="need review"):
        validate_admission(admission, hashes, novelty, review)
    admission["similarity_review"] = "ACCEPT_ALL_RECORDED_FLAGS"
    validate_admission(admission, hashes, novelty, review)
    novelty["exact_case_ids"] = ["a"]
    with pytest.raises(ValueError, match="duplicates"):
        validate_admission(admission, hashes, novelty, review)


def test_legacy_metrics_accept_missing_eligibility_without_changing_cases():
    from scripts.phase4.pic01_metrics import score_results

    corpus = toy_material()
    cases = corpus["cases"]
    for case in cases:
        del case["gold"]["eligibility"]
    for identifier, changes in [
        ("time", {"object_ref": "ambiguous", "time": "unresolved"}),
        ("ambiguous", {"object_ref": "ambiguous"}),
        ("foreign", {"object_ref": "Y"}),
        ("empty", None),
    ]:
        claims = [] if changes is None else [{**claim(verdict="unknown"), **changes}]
        cases.append(
            {
                "id": identifier,
                "family": "toy",
                "text": "carrier." + identifier,
                "facts": {},
                "gold": {"claims": claims, "summary": "unknown" if claims else "not_applicable"},
            }
        )
    original = deepcopy(cases)
    predictions = [
        {"id": c["id"], "claims": deepcopy(c["gold"]["claims"]), "summary": c["gold"]["summary"]} for c in cases
    ]

    def legacy(projected, outputs):
        result = score_results(projected, outputs)
        assert all(
            new is not old and new["gold"] is not old["gold"] and new["gold"]["claims"] is old["gold"]["claims"]
            for new, old in zip(projected, cases, strict=True)
        )
        return result

    result = secondary_scores(cases, predictions, legacy)
    assert {name: values["cases"] for name, values in result["by_eligibility"].items()} == {
        "eligible": 2,
        "fact_missing": 1,
        "time_unresolved": 1,
        "meaning_ambiguous": 1,
        "object_unavailable": 1,
        "not_applicable": 1,
    }
    assert validate_corpus(corpus, {"cases": 7, "unique_texts": 6, "guard_texts": 5, "paired_texts": 1}) == {
        "g",
        "time",
        "ambiguous",
        "foreign",
        "empty",
    }
    assert cases == original
    assert all("eligibility" not in c["gold"] for c in cases)
