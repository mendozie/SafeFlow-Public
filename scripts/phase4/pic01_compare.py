"""Paired, descriptive reweighting of registered constructed primary families.

These intervals describe sensitivity to the selected families. They are not
population confidence bounds for bank traffic or false-warning risk.
"""

import math
import random


def _percentile(values, fraction):
    position = (len(values) - 1) * fraction
    lower, upper = math.floor(position), math.ceil(position)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def family_reweighting(baseline, candidate, primary_families, *, seed, repetitions):
    base = {row["id"]: row for row in baseline}
    other = {row["id"]: row for row in candidate}
    if len(base) != len(baseline) or len(other) != len(candidate) or set(base) != set(other):
        raise ValueError("records must be paired exactly once")
    families = sorted(set(primary_families))
    if len(families) != len(primary_families) or len(families) < 2 or repetitions <= 0:
        raise ValueError("at least two distinct primary families and positive repetitions required")
    grouped = {family: {"gold": 0, "base": 0, "candidate": 0} for family in families}
    for key, row in base.items():
        matched = other[key]
        if row["family"] != matched["family"] or row["gold_contradictions"] != matched["gold_contradictions"]:
            raise ValueError("paired family and gold denominators must agree")
        for result in (row, matched):
            if not 0 <= result["correct_contradictions"] <= result["gold_contradictions"]:
                raise ValueError("correct counts must lie within gold denominator")
        if row["family"] in grouped:
            value = grouped[row["family"]]
            value["gold"] += row["gold_contradictions"]
            value["base"] += row["correct_contradictions"]
            value["candidate"] += matched["correct_contradictions"]
    if any(value["gold"] == 0 for value in grouped.values()):
        raise ValueError("every primary family must have a gold contradiction; no conditional dropping")
    generator = random.Random(seed)
    draws = []
    for _ in range(repetitions):
        selected = [grouped[generator.choice(families)] for _ in families]
        draws.append(
            sum(value["candidate"] - value["base"] for value in selected) / sum(value["gold"] for value in selected)
        )
    draws.sort()
    gains = [value["candidate"] - value["base"] for value in grouped.values()]
    positive_total = sum(max(0, gain) for gain in gains)
    return {
        "interpretation": "descriptive paired reweighting of constructed primary families; not bank-population inference",
        "estimand": "difference in micro recall of unique semantic contradiction claims",
        "primary_families": len(families),
        "delta_micro_recall": sum(gains) / sum(value["gold"] for value in grouped.values()),
        "positive_families": sum(gain > 0 for gain in gains),
        "negative_families": sum(gain < 0 for gain in gains),
        "zero_families": sum(gain == 0 for gain in gains),
        "maximum_positive_gain_share": max(gains) / positive_total if positive_total else None,
        "seed": seed,
        "repetitions": repetitions,
        "undefined_replicates": 0,
        "percentile_interval_95": [_percentile(draws, 0.025), _percentile(draws, 0.975)],
        "by_family": grouped,
    }


def finite_suite_decision(baseline, candidate, reweighting, guard_families, criteria):
    """Apply registered observed-suite guards, without claiming population NI."""
    base, other = baseline["counts"], candidate["counts"]
    if (
        base["gold_contradictions"] != other["gold_contradictions"]
        or base["noncontradictory"] != other["noncontradictory"]
    ):
        raise ValueError("both methods must retain the same gold denominators")
    guard_rows = [row for row in candidate["case_records"] if row["family"] in guard_families]
    base_guards = [row for row in baseline["case_records"] if row["family"] in guard_families]
    checks = []

    def minimum(name, observed, limit):
        checks.append(
            {"name": name, "observed": observed, "minimum": limit, "pass": observed is not None and observed >= limit}
        )

    def maximum(name, observed, limit):
        checks.append(
            {"name": name, "observed": observed, "maximum": limit, "pass": observed is not None and observed <= limit}
        )

    delta = (other["correct_contradictions"] - base["correct_contradictions"]) / other["gold_contradictions"]
    minimum("delta_contradiction_recall", delta, criteria["minimum_delta_recall"])
    minimum("positive_primary_families", reweighting["positive_families"], criteria["minimum_positive_families"])
    maximum(
        "single_family_positive_gain_share", reweighting["maximum_positive_gain_share"], criteria["maximum_gain_share"]
    )
    lower = reweighting["percentile_interval_95"][0]
    checks.append(
        {"name": "positive_descriptive_reweighting_lower", "observed": lower, "strict_minimum": 0, "pass": lower > 0}
    )
    maximum("observed_false_warning_rate", candidate["false_warning_rate"], criteria["maximum_false_warning_rate"])
    maximum(
        "observed_false_warning_delta",
        (other["false_warning"] - base["false_warning"]) / other["noncontradictory"],
        criteria["maximum_false_warning_delta"],
    )
    minimum("observed_contradiction_precision", candidate["contradiction_precision"], criteria["minimum_precision"])
    minimum("observed_support_precision", candidate["support_precision"], criteria["minimum_support_precision"])
    minimum("fact_coverage", candidate["fact_coverage"], criteria["minimum_fact_coverage"])
    minimum(
        "eligible_case_decision_coverage",
        candidate["eligible_decision_coverage"],
        criteria["minimum_eligible_coverage"],
    )
    minimum(
        "eligible_claim_decision_coverage",
        candidate["eligible_claim_decision_coverage"],
        criteria["minimum_eligible_coverage"],
    )
    minimum("semantic_claim_recall", candidate["semantic_claim_recall"], criteria["minimum_semantic_recall"])
    minimum("semantic_claim_precision", candidate["semantic_claim_precision"], criteria["minimum_semantic_precision"])
    for kind in ("own_account", "payment_state", "cancel_action"):
        counts = candidate["by_kind"].get(kind, {})
        gold = counts.get("gold_contradictions", 0)
        eligible = counts.get("gold_eligible_claims", 0)
        minimum(
            kind + "_contradiction_recall",
            counts.get("correct_contradictions", 0) / gold if gold else None,
            criteria["minimum_kind_recall"],
        )
        minimum(
            kind + "_eligible_claim_coverage",
            counts.get("eligible_definite_claims", 0) / eligible if eligible else None,
            criteria["minimum_kind_eligible_coverage"],
        )
        warnings = counts.get("predicted_contradictions", 0)
        supports = counts.get("supported_claims", 0)
        minimum(
            kind + "_contradiction_precision",
            counts.get("correct_contradictions", 0) / warnings if warnings else None,
            criteria["minimum_kind_precision"],
        )
        minimum(
            kind + "_support_precision",
            counts.get("correct_supported_claims", 0) / supports if supports else None,
            criteria["minimum_kind_support_precision"],
        )
    minimum("quote_present_in_input", candidate["quote_present_in_input_rate"], 1)
    maximum("technical_errors", other["error"], 0)
    maximum("baseline_technical_errors", base["error"], 0)
    maximum("false_supported_gold_contradictions", other["false_supported_claims"], 0)
    maximum("baseline_false_supported_gold_contradictions", base["false_supported_claims"], 0)
    maximum(
        "hard_guard_wrong_definite_claims",
        sum(row["unsupported_warning_claims"] + row["unsupported_supported_claims"] for row in guard_rows),
        0,
    )
    maximum("hard_guard_errors", sum(row["error"] for row in guard_rows), 0)
    maximum(
        "baseline_hard_guard_wrong_definite_claims",
        sum(row["unsupported_warning_claims"] + row["unsupported_supported_claims"] for row in base_guards),
        0,
    )
    maximum("baseline_hard_guard_errors", sum(row["error"] for row in base_guards), 0)
    return {
        "scope": "observed finite constructed suite; descriptive family robustness; no population NI or bank efficacy claim",
        "verdict": "PASS_FINITE_SUITE" if all(check["pass"] for check in checks) else "FAIL_FINITE_SUITE",
        "checks": checks,
        "baseline_counts": base,
        "candidate_counts": other,
    }
