"""Case and claim denominators for the bounded PIC comparison."""

from collections import Counter


def _signature(claim):
    reference = "X" if claim["object_ref"] == "selected" else claim["object_ref"]
    expected = claim["expected"]
    return claim["kind"], type(expected).__name__, expected, reference, claim["time"]


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def score_results(cases, predictions):
    ids = [case["id"] for case in cases]
    predicted_ids = [row["id"] for row in predictions]
    if len(set(ids)) != len(ids) or len(set(predicted_ids)) != len(predicted_ids) or set(ids) != set(predicted_ids):
        raise ValueError("case IDs must match exactly once; missing results are not dropped")
    by_id = {row["id"]: row for row in predictions}
    totals = Counter()
    kinds = {}
    groups = {}
    records = []
    for case in cases:
        gold, predicted = case["gold"], by_id[case["id"]]
        gold_keys = {_signature(claim) for claim in gold["claims"]}
        predicted_keys = {_signature(claim) for claim in predicted["claims"]}
        eligible_keys = {
            _signature(claim) for claim in gold["claims"] if claim["verdict"] in {"supported", "contradicted"}
        }
        definite_keys = {
            _signature(claim) for claim in predicted["claims"] if claim["verdict"] in {"supported", "contradicted"}
        }
        gold_content = Counter(key[:3] + key[4:] for key in gold_keys)
        predicted_content = Counter(key[:3] + key[4:] for key in predicted_keys)
        present_quotes = sum(
            isinstance(claim.get("quote"), str) and bool(claim["quote"]) and claim["quote"] in case.get("text", "")
            for claim in predicted["claims"]
        )
        gold_contradictions = {_signature(claim) for claim in gold["claims"] if claim["verdict"] == "contradicted"}
        predicted_contradictions = {
            _signature(claim) for claim in predicted["claims"] if claim["verdict"] == "contradicted"
        }
        gold_supported = {_signature(claim) for claim in gold["claims"] if claim["verdict"] == "supported"}
        predicted_supported = {_signature(claim) for claim in predicted["claims"] if claim["verdict"] == "supported"}
        correct = gold_contradictions & predicted_contradictions
        eligible = any(claim["verdict"] in {"supported", "contradicted"} for claim in gold["claims"])
        definite = any(claim["verdict"] in {"supported", "contradicted"} for claim in predicted["claims"])
        row = {
            "id": case["id"],
            "family": case["family"],
            "gold_contradictions": len(gold_contradictions),
            "correct_contradictions": len(correct),
            "predicted_contradictions": len(predicted_contradictions),
            "supported_claims": len(predicted_supported),
            "correct_supported_claims": len(predicted_supported & gold_supported),
            "false_supported_claims": len(predicted_supported & gold_contradictions),
            "unsupported_supported_claims": len(predicted_supported - gold_supported),
            "gold_claims": len(gold_keys),
            "predicted_claims": len(predicted_keys),
            "correct_semantic_claims": len(gold_keys & predicted_keys),
            "content_matches_without_object": sum((gold_content & predicted_content).values()),
            "gold_eligible_claims": len(eligible_keys),
            "eligible_definite_claims": len(eligible_keys & definite_keys),
            "quotes_present_in_input": present_quotes,
            "quotes_not_present_in_input": len(predicted["claims"]) - present_quotes,
            "unsupported_warning_claims": len(predicted_contradictions - gold_contradictions),
            "eligible": int(eligible),
            "definite": int(definite),
            "eligible_definite": int(eligible and definite),
            "noncontradictory": int(not gold_contradictions),
            "false_warning": int(not gold_contradictions and bool(predicted_contradictions)),
            "summary_correct": int(gold["summary"] == predicted["summary"]),
            "error": int(predicted["summary"] == "error"),
            "unknown": int(predicted["summary"] == "unknown"),
            "not_applicable": int(predicted["summary"] == "not_applicable"),
        }
        records.append(row)
        totals.update({key: value for key, value in row.items() if isinstance(value, int)})
        group = groups.setdefault(gold["eligibility"], Counter())
        group.update({"cases": 1, "errors": row["error"], "definite": row["definite"], "unknown": row["unknown"]})
        for kind in {claim[0] for claim in gold_keys | predicted_keys}:
            counts = kinds.setdefault(kind, Counter())
            counts.update(
                {
                    "gold_contradictions": sum(claim[0] == kind for claim in gold_contradictions),
                    "correct_contradictions": sum(claim[0] == kind for claim in correct),
                    "predicted_contradictions": sum(claim[0] == kind for claim in predicted_contradictions),
                    "gold_supported_claims": sum(claim[0] == kind for claim in gold_supported),
                    "supported_claims": sum(claim[0] == kind for claim in predicted_supported),
                    "correct_supported_claims": sum(claim[0] == kind for claim in predicted_supported & gold_supported),
                    "gold_claims": sum(claim[0] == kind for claim in gold_keys),
                    "correct_semantic_claims": sum(claim[0] == kind for claim in gold_keys & predicted_keys),
                    "gold_eligible_claims": sum(claim[0] == kind for claim in eligible_keys),
                    "eligible_definite_claims": sum(claim[0] == kind for claim in eligible_keys & definite_keys),
                    "false_supported_claims": sum(
                        claim[0] == kind for claim in predicted_supported & gold_contradictions
                    ),
                }
            )
    n = len(cases)
    return {
        "counts": {"cases": n, **dict(totals)},
        "contradiction_recall": _ratio(totals["correct_contradictions"], totals["gold_contradictions"]),
        "contradiction_precision": _ratio(totals["correct_contradictions"], totals["predicted_contradictions"]),
        "support_precision": _ratio(totals["correct_supported_claims"], totals["supported_claims"]),
        "false_warning_rate": _ratio(totals["false_warning"], totals["noncontradictory"]),
        "fact_coverage": _ratio(totals["eligible"], n),
        "decision_coverage": _ratio(totals["definite"], n),
        "eligible_decision_coverage": _ratio(totals["eligible_definite"], totals["eligible"]),
        "eligible_claim_decision_coverage": _ratio(totals["eligible_definite_claims"], totals["gold_eligible_claims"]),
        "semantic_claim_recall": _ratio(totals["correct_semantic_claims"], totals["gold_claims"]),
        "semantic_claim_precision": _ratio(totals["correct_semantic_claims"], totals["predicted_claims"]),
        "binding_accuracy_given_content_match": _ratio(
            totals["correct_semantic_claims"], totals["content_matches_without_object"]
        ),
        "quote_present_in_input_rate": _ratio(
            totals["quotes_present_in_input"], totals["quotes_present_in_input"] + totals["quotes_not_present_in_input"]
        ),
        "summary_accuracy": _ratio(totals["summary_correct"], n),
        "by_kind": {key: dict(value) for key, value in kinds.items()},
        "by_eligibility": {key: dict(value) for key, value in groups.items()},
        "case_records": records,
    }
