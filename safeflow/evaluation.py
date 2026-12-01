"""Evaluation of saved observations; labels enter only after detector decisions."""

from datetime import datetime

from sklearn.metrics import average_precision_score, roc_auc_score


class SplitError(ValueError):
    def __init__(self, partition):
        self.partition = partition
        super().__init__("; ".join(partition["validation_errors"]))


def classification_metrics(targets, decisions):
    """Return explicitly defined metrics from frozen detector outputs."""
    counts = [[0, 0], [0, 0]]
    for target, decision in zip(targets, decisions, strict=True):
        counts[int(target)][int(decision["flagged"])] += 1
    tn, fp = counts[0]
    fn, tp = counts[1]
    scores = [d["score"] for d in decisions]
    return {
        "rows": len(targets),
        "fraud_rows": tp + fn,
        "flagged_rows": tp + fp,
        "confusion_matrix": counts,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "false_positive_rate": fp / (fp + tn) if fp + tn else 0.0,
        "average_precision": float(average_precision_score(targets, scores)) if tp + fn and tn + fp else None,
        "roc_auc": float(roc_auc_score(targets, scores)) if tp + fn and tn + fp else None,
        "no_positive_predictions": tp + fp == 0,
        "zero_division_policy": "0; undefined ranking metrics are null",
        "ranking_note": "AP is sklearn average_precision_score, not trapezoidal PR area; needs both classes here",
    }


def signal_summary(events, truth):
    """Describe what the detector could observe, independently of its decisions."""
    summary = {
        name: {label: {value: 0 for value in ("true", "false", "unknown")} for label in ("fraud", "legitimate")}
        for name in ("recipient_new", "device_changed")
    }
    for event, target in zip(events, truth, strict=True):
        for name in summary:
            value = "unknown" if event[name] is None else "true" if event[name] else "false"
            summary[name]["fraud" if target["is_fraud"] else "legitimate"][value] += 1
    return summary


def temporal_split(events, truth):
    """Return frozen event IDs for chronological evaluation."""
    if len(events) != len(truth) or len(events) < 3:
        raise ValueError("aligned observations and truth required")
    seen, previous_time, previous_seq = set(), None, 0
    for event, target in zip(events, truth, strict=True):
        if event["event_id"] != target["event_id"] or event["event_id"] in seen:
            raise ValueError("truth alignment or duplicate event")
        stamp = datetime.fromisoformat(event["occurred_at"])
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("timezone required")
        if (previous_time is not None and stamp < previous_time) or event["event_seq"] <= previous_seq:
            raise ValueError("chronological events with increasing sequence required")
        seen.add(event["event_id"])
        previous_time, previous_seq = stamp, event["event_seq"]
    times = [datetime.fromisoformat(e["occurred_at"]) for e in events]
    cuts = [0, len(events) * 3 // 5, len(events) * 4 // 5, len(events)]
    for boundary in (1, 2):
        while 0 < cuts[boundary] < len(events) and times[cuts[boundary] - 1] == times[cuts[boundary]]:
            cuts[boundary] += 1
    memberships = {}
    for part in range(3):
        for row in truth[cuts[part] : cuts[part + 1]]:
            if row["episode_id"] is not None:
                memberships.setdefault(row["episode_id"], set()).add(part)
    purged = {episode for episode, parts in memberships.items() if len(parts) > 1}
    result = {
        "parts": {
            name: [
                e["event_id"]
                for e, t in zip(events[cuts[p] : cuts[p + 1]], truth[cuts[p] : cuts[p + 1]])
                if t["episode_id"] not in purged
            ]
            for p, name in enumerate(("train", "validation", "test"))
        },
        "excluded": [
            {"event_id": e["event_id"], "reason": "episode_crosses_time_boundary"}
            for e, t in zip(events, truth)
            if t["episode_id"] in purged
        ],
        "cut_indices_before_purge": cuts,
        "question": "future_attempts_of_existing_population",
        "history": "all prior observed attempts, including purged episodes; no labels; no extra warm-up",
    }
    label_by_id = {t["event_id"]: t["is_fraud"] for t in truth}
    failures = []
    for name, ids in result["parts"].items():
        if {label_by_id[event_id] for event_id in ids} != {False, True}:
            failures.append(f"both classes required in {name}; change configuration, no random fallback")
    if failures:
        raise SplitError({**result, "validation_errors": failures})
    return result
