"""Pure validation selection for the Issue 9 research comparison."""

import math
from fractions import Fraction

from safeflow.evaluation import classification_metrics
from safeflow.research_selection import choose_grouped_operating_point

MAX_FPR = Fraction(5, 1000)
MIN_PRECISION = Fraction(1, 2)


def _metrics(labels, scores, groups, flags):
    decisions = [{"score": score, "flagged": flag} for score, flag in zip(scores, flags, strict=True)]
    by_group = {}
    for group in dict.fromkeys(groups):
        indices = [i for i, name in enumerate(groups) if name == group]
        by_group[group] = classification_metrics([labels[i] for i in indices], [decisions[i] for i in indices])
    return {"metrics": classification_metrics(labels, decisions), "by_group": by_group}


def _key(choice, ordinal):
    recalls, fprs = [], []
    for metrics in choice["by_group"].values():
        (tn, fp), (fn, tp) = metrics["confusion_matrix"]
        recalls.append(Fraction(tp, tp + fn))
        fprs.append(Fraction(fp, fp + tn))
    return min(recalls), -max(fprs), choice["threshold"], -ordinal


def _validate_record(record):
    labels = list(record["labels"])
    scores = list(record["scores"])
    groups = list(record["groups"])
    flags = list(record["rule_flags"])
    if not labels or len({len(labels), len(scores), len(groups), len(flags)}) != 1:
        raise ValueError("aligned nonempty validation rows required")
    if len(set(groups)) != 6:
        raise ValueError("exactly six validation groups required")
    if any(type(label) not in (bool, int) or label not in (0, 1) for label in labels):
        raise ValueError("binary labels required")
    if any(type(flag) not in (bool, int) or flag not in (0, 1) for flag in flags):
        raise ValueError("binary rule flags required")
    if any(not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1 for score in scores):
        raise ValueError("finite scores within [0, 1] required")
    for group in set(groups):
        if {labels[i] for i, name in enumerate(groups) if name == group} != {0, 1}:
            raise ValueError("both classes required in each validation group")
    return labels, scores, groups, [bool(flag) for flag in flags]


def _hybrid_point(labels, scores, groups, rule_flags):
    """Sweep only ML scores; preexisting rule decisions never change."""
    indices = {group: [i for i, name in enumerate(groups) if name == group] for group in dict.fromkeys(groups)}
    positives = {group: sum(labels[i] for i in rows) for group, rows in indices.items()}
    negatives = {group: len(rows) - positives[group] for group, rows in indices.items()}
    counts = {group: [0, 0] for group in indices}  # TP, FP
    for label, group, flag in zip(labels, groups, rule_flags, strict=True):
        if flag:
            counts[group][int(not label)] += 1
    rule_metrics = _metrics(labels, scores, groups, rule_flags)
    rules_exceed = False
    for group, (tp, fp) in counts.items():
        if Fraction(fp, negatives[group]) > MAX_FPR or (tp + fp > 0 and Fraction(tp, tp + fp) < MIN_PRECISION):
            rules_exceed = True
    if rules_exceed:
        return {"feasible": False, "threshold": None, "reason": "rules_alone_exceed_limits", **rule_metrics}
    order = sorted((i for i, flag in enumerate(rule_flags) if not flag), key=lambda i: scores[i], reverse=True)
    best_key = None
    best_threshold = None
    cursor = 0
    # The threshold above all scores represents rules alone, but never satisfies
    # the positive-alert requirement when any group has no rule alerts.
    thresholds = [math.nextafter(max(scores), math.inf)]
    while cursor < len(order):
        current = scores[order[cursor]]
        thresholds.append(current)
        while cursor < len(order) and scores[order[cursor]] == current:
            row = order[cursor]
            counts[groups[row]][int(not labels[row])] += 1
            cursor += 1
    # A second pass is required to evaluate each threshold at its own counts.
    counts = {group: [0, 0] for group in indices}
    for label, group, flag in zip(labels, groups, rule_flags, strict=True):
        if flag:
            counts[group][int(not label)] += 1
    order_cursor = 0
    for threshold in thresholds:
        while order_cursor < len(order) and scores[order[order_cursor]] >= threshold:
            row = order[order_cursor]
            counts[groups[row]][int(not labels[row])] += 1
            order_cursor += 1
        recalls, fprs = [], []
        for group, (tp, fp) in counts.items():
            fpr = Fraction(fp, negatives[group])
            if tp + fp == 0 or fpr > MAX_FPR or Fraction(tp, tp + fp) < MIN_PRECISION:
                break
            recalls.append(Fraction(tp, positives[group]))
            fprs.append(fpr)
        else:
            key = (min(recalls), -max(fprs), threshold)
            if best_key is None or key > best_key:
                best_key, best_threshold = key, threshold
    if best_key is None:
        return {"feasible": False, "threshold": None, "reason": "no_feasible_hybrid_threshold", **rule_metrics}
    flags = [rule or score >= best_threshold for rule, score in zip(rule_flags, scores, strict=True)]
    incremental = sum(flag and not rule for flag, rule in zip(flags, rule_flags, strict=True))
    return {
        "feasible": True,
        "threshold": best_threshold,
        "incremental_ml_alerts": incremental,
        "degenerate_rules_only": incremental == 0,
        **_metrics(labels, scores, groups, flags),
    }


def select_validation(records, candidate_order):
    """Select per-condition model and hybrid using validation rows only.

    Each record carries candidate_id, condition, labels, scores, groups and
    rule_flags in the same row order. The order contains candidate suffixes.
    No test/final rows are accepted by this interface.
    """
    if not candidate_order or len(set(candidate_order)) != len(candidate_order):
        raise ValueError("unique fixed candidate order required")
    result = {}
    for record in records:
        condition = record["condition"]
        candidate_id = record["candidate_id"]
        suffix = candidate_id.removeprefix(f"{condition}-")
        if suffix not in candidate_order or suffix == candidate_id:
            raise ValueError("candidate absent from fixed order")
        labels, scores, groups, flags = _validate_record(record)
        cell = result.setdefault(condition, {"candidates": {}, "selected_candidate_id": None, "hybrid": None})
        if candidate_id in cell["candidates"]:
            raise ValueError("duplicate candidate")
        frozen = cell.setdefault("_reference", (labels, groups, flags))
        if frozen != (labels, groups, flags):
            raise ValueError("candidate validation rows or rule flags differ")
        choice = choose_grouped_operating_point(labels, scores, groups, max_fpr=0.005, min_precision=0.5)
        cell["candidates"][candidate_id] = choice
        cell.setdefault("_scores", {})[candidate_id] = scores
    for condition, cell in result.items():
        labels, groups, flags = cell.pop("_reference")
        cell["rules"] = _metrics(labels, [float(flag) for flag in flags], groups, flags)
        scores_by_id = cell.pop("_scores")
        winner_key = None
        for candidate_id, choice in cell["candidates"].items():
            if not choice["feasible"]:
                continue
            suffix = candidate_id.removeprefix(f"{condition}-")
            key = _key(choice, candidate_order.index(suffix))
            if winner_key is None or key > winner_key:
                winner_key, cell["selected_candidate_id"] = key, candidate_id
        if cell["selected_candidate_id"] is not None:
            scores = scores_by_id[cell["selected_candidate_id"]]
            cell["hybrid"] = _hybrid_point(labels, scores, groups, flags)
    return result


def apply_frozen_selection(choice, scores, rule_flags=None):
    """Apply a previously frozen threshold to new scores."""
    scores = list(scores)
    if any(not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1 for score in scores):
        raise ValueError("finite scores within [0, 1] required")
    flags = [False] * len(scores) if rule_flags is None else list(rule_flags)
    if len(flags) != len(scores) or any(type(flag) not in (bool, int) or flag not in (0, 1) for flag in flags):
        raise ValueError("aligned binary rule flags required")
    if not choice["feasible"]:
        return [False] * len(scores)
    threshold = choice["threshold"]
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise ValueError("finite frozen threshold required")
    return [bool(rule or score >= threshold) for rule, score in zip(flags, scores, strict=True)]
