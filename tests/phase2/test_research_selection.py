import pytest

from safeflow.research_selection import (
    apply_operating_point,
    choose_grouped_operating_point,
    choose_operating_point,
    evaluate_acceptance,
)


def test_pooled_feasibility_cannot_hide_an_infeasible_validation_group():
    # Pooled FPR is 1/200, but the small group's FPR is 1/1 at any
    # threshold giving it a positive prediction.
    labels = [False] * 199 + [True] + [False, True]
    scores = [0.1] * 199 + [0.9] + [0.8, 0.7]
    groups = ["large"] * 200 + ["small"] * 2
    assert choose_operating_point(labels, scores)["feasible"] is True
    result = choose_grouped_operating_point(labels, scores, groups)
    assert result["feasible"] is False
    assert result["metrics"]["flagged_rows"] == 0
    assert set(result["by_group"]) == {"large", "small"}


def test_infeasible_validation_never_flags_higher_future_scores():
    choice = choose_operating_point([False, True], [0.2, 0.2], max_fpr=0.0)
    assert choice["feasible"] is False
    assert apply_operating_point(choice, [0.1, 0.9, 1.0]) == [
        {"score": 0.1, "flagged": False},
        {"score": 0.9, "flagged": False},
        {"score": 1.0, "flagged": False},
    ]


def test_grouped_choice_maximizes_worst_recall_before_worst_fpr():
    result = choose_grouped_operating_point(
        [True, True, False, False, True, True, False, False],
        [0.9, 0.6, 0.7, 0.1, 0.8, 0.5, 0.4, 0.1],
        ["a"] * 4 + ["b"] * 4,
        max_fpr=0.5,
    )
    assert result["feasible"] is True
    assert result["threshold"] == 0.5
    assert result["min_recall"] == 1.0
    assert result["max_fpr"] == 0.5
    assert result["by_group"]["a"]["confusion_matrix"] == [[1, 1], [0, 2]]
    assert result["by_group"]["b"]["confusion_matrix"] == [[2, 0], [0, 2]]


def test_grouped_equal_worst_recall_and_fpr_prefers_higher_threshold():
    result = choose_grouped_operating_point(
        [True, True, False, True, True, False],
        [0.9, 0.7, 0.1, 0.8, 0.1, 0.2],
        ["a"] * 3 + ["b"] * 3,
        max_fpr=0.0,
    )
    assert result["threshold"] == 0.8
    assert result["min_recall"] == 0.5


def test_grouped_tied_scores_are_indivisible_and_controls_are_exact():
    result = choose_grouped_operating_point(
        [False, False, False, True] * 2,
        [0.9, 0.1, 0.1, 0.9] * 2,
        ["a"] * 4 + ["b"] * 4,
        max_fpr=0.3333333333333333,
    )
    assert result["feasible"] is False
    assert all(not d["flagged"] for d in apply_operating_point(result, [1.0, 0.99]))
    precision = choose_grouped_operating_point(
        [False, True, True] * 2,
        [0.9] * 6,
        ["a"] * 3 + ["b"] * 3,
        max_fpr=1.0,
        min_precision=0.6666666666666667,
    )
    assert precision["feasible"] is False


@pytest.mark.parametrize("groups", [["a"], ["a", "b"], [["a"], ["a"]]])
def test_grouped_choice_requires_alignment_hashable_groups_and_both_classes(groups):
    with pytest.raises(ValueError):
        choose_grouped_operating_point([False, True], [0.1, 0.9], groups)


def test_apply_feasible_choice_includes_ties_and_preserves_ranking_scores():
    assert apply_operating_point({"threshold": 0.5, "feasible": True}, [0.4, 0.5, 0.9]) == [
        {"score": 0.4, "flagged": False},
        {"score": 0.5, "flagged": True},
        {"score": 0.9, "flagged": True},
    ]


def test_ulb_infeasible_choice_also_disables_flags_on_future_scores():
    from scripts.phase2.ulb_benchmark import metrics, select_threshold

    choice = select_threshold([False, True], [0.2, 0.2])
    result = metrics([False, True], [0.8, 0.9], choice)
    assert result["confusion_matrix"] == [[1, 0], [1, 0]]
    assert result["average_precision"] == 1.0


def test_grouped_scan_matches_exhaustive_threshold_evaluation():
    from fractions import Fraction
    from random import Random

    random = Random(42)
    labels = [False, False, True, True] * 3
    groups = ["a"] * 4 + ["b"] * 4 + ["c"] * 4
    for _ in range(50):
        scores = [random.choice([0.1, 0.3, 0.5, 0.8, 0.9]) for _ in labels]
        eligible = []
        for threshold in set(scores):
            recalls, fprs = [], []
            for group in ("a", "b", "c"):
                predicted = [
                    label for label, score, g in zip(labels, scores, groups) if g == group and score >= threshold
                ]
                tp, fp = sum(predicted), len(predicted) - sum(predicted)
                if not predicted or Fraction(fp, 2) > Fraction(1, 2) or Fraction(tp, len(predicted)) < Fraction(1, 2):
                    break
                recalls.append(Fraction(tp, 2))
                fprs.append(Fraction(fp, 2))
            else:
                eligible.append((min(recalls), -max(fprs), threshold))
        result = choose_grouped_operating_point(labels, scores, groups, max_fpr=0.5)
        assert result["feasible"] == bool(eligible)
        if eligible:
            recall, negative_fpr, threshold = max(eligible)
            assert (result["min_recall"], result["max_fpr"], result["threshold"]) == (
                float(recall),
                float(-negative_fpr),
                threshold,
            )


def test_selects_highest_recall_that_meets_both_precision_and_fpr():
    result = choose_operating_point(
        [False, False, False, True, True], [0.1, 0.4, 0.7, 0.6, 0.9], max_fpr=0.0, min_precision=0.5
    )
    assert result["threshold"] == 0.9
    assert result["feasible"] is True
    assert result["metrics"]["recall"] == 0.5
    assert result["metrics"]["confusion_matrix"] == [[3, 0], [1, 1]]


def test_precision_constraint_prevents_more_recall_with_too_many_alerts():
    result = choose_operating_point([True, False, False, True], [0.9, 0.8, 0.7, 0.6], max_fpr=1.0, min_precision=0.75)
    assert result["threshold"] == 0.9
    assert result["metrics"]["recall"] == 0.5
    assert result["metrics"]["precision"] == 1.0


def test_unattainable_constraints_return_finite_noflag_and_infeasible():
    import math

    result = choose_operating_point([False, True], [1.0, 1.0], max_fpr=0.0, min_precision=0.5)
    assert result["threshold"] == math.nextafter(1.0, math.inf)
    assert result["feasible"] is False
    assert result["metrics"]["flagged_rows"] == 0
    assert result["metrics"]["average_precision"] == 0.5


def test_exact_rational_fpr_and_precision_constraints_avoid_float_rounding():
    fpr = choose_operating_point([False, False, False, True], [0.9, 0.1, 0.1, 0.9], max_fpr=0.3333333333333333)
    assert fpr["feasible"] is False
    precision = choose_operating_point(
        [False, True, True], [0.9, 0.9, 0.9], max_fpr=1.0, min_precision=0.6666666666666667
    )
    assert precision["feasible"] is False


def test_equal_recall_prefers_fewer_false_positives_and_highest_threshold():
    result = choose_operating_point([True, False, False], [0.8, 0.6, 0.1], max_fpr=1.0, min_precision=0.0)
    assert result["threshold"] == 0.8
    assert result["metrics"]["false_positive_rate"] == 0.0


@pytest.mark.parametrize(
    "labels,scores,controls",
    [
        ([False, True], [0.1, True], {}),
        ([False, True], [0.1, 1.1], {}),
        ([False, 2], [0.1, 0.9], {}),
        ([False, True], [0.1, 0.9], {"max_fpr": True}),
        ([False, True], [0.1, 0.9], {"min_precision": -0.1}),
    ],
)
def test_selector_rejects_invalid_labels_scores_and_controls(labels, scores, controls):
    with pytest.raises(ValueError):
        choose_operating_point(labels, scores, **controls)


def test_acceptance_evaluates_frozen_decisions_without_retuning_or_noflag_pass():
    targets = [False, False, True, True]
    decisions = [{"score": 0.9, "flagged": False} for _ in targets]
    before = [dict(decision) for decision in decisions]
    result = evaluate_acceptance(targets, decisions)
    assert result["passed"] is False
    assert result["recall"] == 0.0
    assert result["false_positive_rate"] == 0.0
    assert result["criteria"] == {
        "recall": False,
        "false_positive_rate": True,
        "precision": False,
        "positive_predictions": False,
    }
    assert decisions == before


@pytest.mark.parametrize("flag", [2, -1, "1", None, 0.5])
def test_acceptance_requires_binary_frozen_decisions(flag):
    with pytest.raises(ValueError):
        evaluate_acceptance([False, True], [{"score": 0.1, "flagged": False}, {"score": 0.9, "flagged": flag}])


def test_acceptance_passes_exact_point_estimate_boundaries():
    targets = [False] * 200 + [True] * 5
    flags = [True] + [False] * 199 + [True] * 3 + [False] * 2
    result = evaluate_acceptance(targets, [{"score": 0.9 if flag else 0.1, "flagged": flag} for flag in flags])
    assert result["passed"] is True
    assert result["recall"] == 0.6
    assert result["false_positive_rate"] == 0.005
    assert result["precision"] == 0.75


def test_acceptance_uses_exact_recall_and_precision_not_rounded_metrics():
    decisions = [{"score": 0.9, "flagged": True}, {"score": 0.9, "flagged": True}, {"score": 0.9, "flagged": True}]
    result = evaluate_acceptance([False, True, True], decisions, max_fpr=1.0, min_precision=0.6666666666666667)
    assert result["passed"] is False
    assert result["criteria"]["precision"] is False


@pytest.mark.parametrize(
    "labels,scores",
    [
        ([], []),
        ([False], [0.1]),
        ([True], [0.9]),
        ([False, True], [0.1]),
        ([False, True], [0.1, float("nan")]),
        ([False, True], [0.1, float("inf")]),
        ([False, "true"], [0.1, 0.9]),
    ],
)
def test_selector_requires_aligned_both_classes_and_finite_scores(labels, scores):
    with pytest.raises(ValueError):
        choose_operating_point(labels, scores)


@pytest.mark.parametrize("control", ["min_recall", "max_fpr", "min_precision"])
@pytest.mark.parametrize("value", [True, -0.1, 1.1, float("nan"), "0.5"])
def test_acceptance_controls_are_strict_unit_interval_values(control, value):
    with pytest.raises(ValueError):
        evaluate_acceptance(
            [False, True], [{"score": 0.1, "flagged": False}, {"score": 0.9, "flagged": True}], **{control: value}
        )
