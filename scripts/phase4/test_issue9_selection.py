"""Validation-only choices for the preregistered Issue 9 comparison."""

import pytest

from scripts.phase4.issue9_selection import apply_frozen_selection, select_validation

ORDER = ("fullauth-hgb", "fullauth-rf")


def record(name, scores, rule_flags=None):
    # Six prevalence x seed groups, each with one positive and one negative.
    return {
        "candidate_id": f"capability-{name}",
        "condition": "capability",
        "labels": [1, 0] * 6,
        "scores": scores,
        "groups": [f"group-{i}" for i in range(6) for _ in range(2)],
        "rule_flags": [False] * 12 if rule_flags is None else rule_flags,
    }


def test_equal_candidates_use_preregistered_order_not_input_order():
    records = [record("fullauth-rf", [0.9, 0.1] * 6), record("fullauth-hgb", [0.9, 0.1] * 6)]
    selection = select_validation(records, ORDER)
    cell = selection["capability"]
    assert cell["selected_candidate_id"] == "capability-fullauth-hgb"
    assert cell["candidates"]["capability-fullauth-hgb"]["threshold"] == 0.9
    assert cell["candidates"]["capability-fullauth-hgb"]["feasible"] is True


def test_no_positive_alert_in_one_group_is_infeasible():
    scores = [0.9, 0.1] * 5 + [0.1, 0.9]
    cell = select_validation([record("fullauth-hgb", scores)], ORDER)["capability"]
    assert cell["selected_candidate_id"] is None
    assert cell["candidates"]["capability-fullauth-hgb"]["feasible"] is False
    assert cell["hybrid"] is None


def test_non_finite_score_is_rejected():
    with pytest.raises(ValueError, match="finite"):
        select_validation([record("fullauth-hgb", [float("nan"), 0.1] * 6)], ORDER)


def test_frozen_application_does_not_reselect_on_final_scores():
    choice = {"threshold": 0.8, "feasible": True}
    assert apply_frozen_selection(choice, [0.79, 0.81]) == [False, True]


def test_hybrid_uses_or_and_separate_validation_threshold():
    # Rules catch the positive in group 0; ML adds alerts in all other groups.
    flags = [True, False] + [False, False] * 5
    scores = [0.9, 0.1] * 6
    cell = select_validation([record("fullauth-hgb", scores, flags)], ORDER)["capability"]
    hybrid = cell["hybrid"]
    assert hybrid["feasible"] is True
    assert hybrid["threshold"] == 0.9
    assert hybrid["incremental_ml_alerts"] == 5
    assert apply_frozen_selection(hybrid, [0.1, 0.9], [True, False]) == [True, True]


def test_rule_false_positive_above_limit_blocks_hybrid_even_if_ml_could_help_precision():
    flags = [False, True] + [False, False] * 5
    cell = select_validation([record("fullauth-hgb", [0.9, 0.1] * 6, flags)], ORDER)["capability"]
    assert cell["hybrid"]["feasible"] is False
    assert cell["hybrid"]["reason"] == "rules_alone_exceed_limits"
    assert cell["rules"]["by_group"]["group-0"]["false_positive_rate"] == 1.0


def test_rules_only_hybrid_is_marked_degenerate():
    flags = [True, False] * 6
    cell = select_validation([record("fullauth-hgb", [0.9, 0.1] * 6, flags)], ORDER)["capability"]
    assert cell["hybrid"]["feasible"] is True
    assert cell["hybrid"]["incremental_ml_alerts"] == 0
    assert cell["hybrid"]["degenerate_rules_only"] is True


def test_validation_rows_must_match_across_candidate_scores():
    first = record("fullauth-hgb", [0.9, 0.1] * 6)
    second = record("fullauth-rf", [0.9, 0.1] * 6)
    second["groups"][:4] = ["group-1", "group-1", "group-0", "group-0"]
    with pytest.raises(ValueError, match="validation rows"):
        select_validation([first, second], ORDER)
