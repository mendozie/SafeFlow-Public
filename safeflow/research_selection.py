"""Validation operating points and frozen point-estimate research acceptance."""

import heapq
import math
from fractions import Fraction
from numbers import Real

from safeflow.evaluation import classification_metrics


def apply_operating_point(choice: dict, scores) -> list[dict]:
    """Apply a frozen validation choice while retaining scores for ranking."""
    return [{"score": score, "flagged": bool(choice["feasible"] and score >= choice["threshold"])} for score in scores]


def _unit_value(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be a finite number within [0, 1], not a boolean")
    return Fraction(str(value))


def _inputs(labels, scores):
    labels, scores = list(labels), list(scores)
    if not labels or len(labels) != len(scores):
        raise ValueError("aligned nonempty labels and scores required")
    if any(type(label) not in (bool, int) or label not in (0, 1) for label in labels) or set(labels) != {0, 1}:
        raise ValueError("binary labels containing both classes required")
    for score in scores:
        _unit_value(score, "score")
    return labels, scores


def choose_operating_point(
    labels: list[bool | int], scores: list[float], max_fpr: float = 0.005, min_precision: float = 0.5
) -> dict:
    """Choose on validation only; feasibility does not imply the recall goal is met.

    Feasible positive-output candidates satisfy exact count ratios against the
    supplied decimal controls. Rank by TP, then fewer FP, then higher threshold.
    No feasible positive output returns a finite sentinel and False. Apply the
    result through apply_operating_point: the sentinel alone is not a policy.
    """
    labels, scores = _inputs(labels, scores)
    pairs = sorted(zip(scores, labels, strict=True), reverse=True)
    negatives = len(labels) - sum(labels)
    fpr_budget, precision_floor = _unit_value(max_fpr, "max_fpr"), _unit_value(min_precision, "min_precision")
    threshold = math.nextafter(max(scores), math.inf)
    best_key = None
    tp = fp = index = 0
    while index < len(pairs):
        current = pairs[index][0]
        while index < len(pairs) and pairs[index][0] == current:
            tp += int(pairs[index][1])
            fp += int(not pairs[index][1])
            index += 1
        key = (tp, -fp, current)
        if Fraction(fp, negatives) <= fpr_budget and Fraction(tp, tp + fp) >= precision_floor:
            if best_key is None or key > best_key:
                best_key, threshold = key, current
    decisions = apply_operating_point({"threshold": threshold, "feasible": best_key is not None}, scores)
    return {
        "threshold": threshold,
        "feasible": best_key is not None,
        "metrics": classification_metrics(labels, decisions),
    }


def choose_grouped_operating_point(labels, scores, groups, max_fpr=0.005, min_precision=0.5):
    """Choose one threshold by worst-group recall, FPR, then higher threshold.

    Each group must contain both classes and have positive output satisfying
    exact FPR and precision controls. Tied scores enter together. Cumulative
    counts and lazy extrema heaps keep selection O(n log n), including when
    the number of groups grows. Ranking metrics retain the original scores.
    """
    labels, scores = _inputs(labels, scores)
    groups = list(groups)
    if len(groups) != len(labels):
        raise ValueError("aligned groups, labels and scores required")
    fpr_budget = _unit_value(max_fpr, "max_fpr")
    precision_floor = _unit_value(min_precision, "min_precision")
    indices = {}
    for index, group in enumerate(groups):
        try:
            indices.setdefault(group, []).append(index)
        except TypeError as exc:
            raise ValueError("hashable group identifiers required") from exc
    group_ids = {group: index for index, group in enumerate(indices)}
    positives = [sum(labels[i] for i in rows) for rows in indices.values()]
    negatives = [len(rows) - positive for rows, positive in zip(indices.values(), positives, strict=True)]
    if not all(positives) or not all(negatives):
        raise ValueError("each group must contain both binary classes")
    counts = [[0, 0] for _ in indices]
    versions = [0] * len(indices)
    invalid = set(range(len(indices)))
    recalls = [(Fraction(0), group, 0) for group in range(len(indices))]
    fprs = list(recalls)
    heapq.heapify(recalls)
    heapq.heapify(fprs)
    ordered = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
    threshold, best_key = math.nextafter(max(scores), math.inf), None
    cursor = 0
    while cursor < len(ordered):
        current = scores[ordered[cursor]]
        changed = set()
        while cursor < len(ordered) and scores[ordered[cursor]] == current:
            row = ordered[cursor]
            group = group_ids[groups[row]]
            counts[group][int(not labels[row])] += 1  # TP, FP
            changed.add(group)
            cursor += 1
        for group in changed:
            tp, fp = counts[group]
            fpr = Fraction(fp, negatives[group])
            valid = fpr <= fpr_budget and Fraction(tp, tp + fp) >= precision_floor
            invalid.discard(group) if valid else invalid.add(group)
            versions[group] += 1
            heapq.heappush(recalls, (Fraction(tp, positives[group]), group, versions[group]))
            heapq.heappush(fprs, (-fpr, group, versions[group]))
        for heap in (recalls, fprs):
            while heap[0][2] != versions[heap[0][1]]:
                heapq.heappop(heap)
        key = (recalls[0][0], fprs[0][0], current)
        if not invalid and (best_key is None or key > best_key):
            best_key, threshold = key, current
    choice = {"threshold": threshold, "feasible": best_key is not None}
    decisions = apply_operating_point(choice, scores)
    by_group = {
        group: classification_metrics([labels[i] for i in rows], [decisions[i] for i in rows])
        for group, rows in indices.items()
    }
    return {
        **choice,
        "metrics": classification_metrics(labels, decisions),
        "by_group": by_group,
        "min_recall": float(best_key[0]) if best_key is not None else 0.0,
        "max_fpr": float(-best_key[1]) if best_key is not None else 0.0,
    }


def evaluate_acceptance(
    targets: list[bool | int],
    decisions: list[dict],
    min_recall: float = 0.6,
    max_fpr: float = 0.005,
    min_precision: float = 0.5,
) -> dict:
    """Assess frozen decisions by point estimates without tuning or changing them.

    All criteria must pass in this world; no-positive outputs cannot pass even
    with zero recall/precision floors. Confidence intervals are a separate task.
    """
    decisions = list(decisions)
    if any(
        not isinstance(decision, dict)
        or "score" not in decision
        or type(decision.get("flagged")) not in (bool, int)
        or decision["flagged"] not in (0, 1)
        for decision in decisions
    ):
        raise ValueError("each frozen decision requires a numeric score and binary flagged value")
    targets, _ = _inputs(targets, [decision["score"] for decision in decisions])
    recall_floor = _unit_value(min_recall, "min_recall")
    fpr_budget = _unit_value(max_fpr, "max_fpr")
    precision_floor = _unit_value(min_precision, "min_precision")
    metrics = classification_metrics(targets, decisions)
    tn, fp = metrics["confusion_matrix"][0]
    fn, tp = metrics["confusion_matrix"][1]
    criteria = {
        "recall": Fraction(tp, tp + fn) >= recall_floor,
        "false_positive_rate": Fraction(fp, fp + tn) <= fpr_budget,
        "precision": tp + fp > 0 and Fraction(tp, tp + fp) >= precision_floor,
        "positive_predictions": tp + fp > 0,
    }
    return {**metrics, "passed": all(criteria.values()), "criteria": criteria}
