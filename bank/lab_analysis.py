"""Read-only analysis of completed replay snapshots.

Saved observations, private truth and detector assessments stay separate. None
of these functions calls bank services, writes a model, or changes a world.
"""

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from bank.services import Conflict
from safeflow.contracts import ObservedEvent
from safeflow.features import FEATURE_VERSION, feature_rows
from safeflow.rules import RULES_VERSION, RuleConfig, evaluate_rules

AMOUNT_EDGES = (0, 100_000, 500_000, 1_000_000)


def canonical_sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def saved_rows(run):
    if run.state != "succeeded" or run.position != run.total or run.total <= 0:
        raise Conflict("completed_run_required")
    if not isinstance(run.events, list) or len(run.events) != run.total:
        raise Conflict("incomplete_events")
    digest = hashlib.sha256(json.dumps(run.events, sort_keys=True).encode()).hexdigest()
    if run.manifest.get("events_sha256") != digest:
        raise Conflict("event_hash_mismatch")
    try:
        truth = run.replaytruth.rows
    except Exception as exc:
        raise Conflict("missing_truth") from exc
    results = list(run.replayresult_set.order_by("position"))
    if len(truth) != run.total or len(results) != run.total:
        raise Conflict("incomplete_assessments")
    if run.manifest.get("truth_sha256") is not None and run.manifest["truth_sha256"] != canonical_sha256(truth):
        raise Conflict("truth_hash_mismatch")
    if run.manifest.get("assessments_sha256") is not None and run.manifest["assessments_sha256"] != canonical_sha256(
        [result.assessment for result in results]
    ):
        raise Conflict("assessment_hash_mismatch")
    if any(
        result.position != i
        or str(result.event_id) != event.get("event_id")
        or event.get("event_id") != label.get("event_id")
        for i, (event, label, result) in enumerate(zip(run.events, truth, results, strict=True))
    ):
        raise Conflict("misaligned_saved_rows")
    return [
        {
            "position": i,
            "event": event,
            "truth": label,
            "assessment": result.assessment,
            "payment_id": str(result.payment_id) if result.payment_id else None,
        }
        for i, (event, label, result) in enumerate(zip(run.events, truth, results, strict=True))
    ]


def snapshot_hash(rows):
    """Bind a saved lab result to observations, truth and detector outputs."""
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def configured_attempts(config):
    try:
        return int(
            (Decimal(config["n"]) * Decimal(config["fraud_ratio"])).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    except KeyError, ValueError, ArithmeticError:
        return None


def passport_data(run, rows):
    labels = [row["truth"] for row in rows]
    by_scenario = Counter(label.get("scenario") or "unknown" for label in labels)
    by_kind = Counter(label["legitimate_kind"] for label in labels if label.get("legitimate_kind"))
    unknown = {
        name: sum(row["event"].get(name) is None for row in rows) for name in ("recipient_new", "device_changed")
    }
    stamps = []
    actual_fraud = sum(label.get("is_fraud") is True for label in labels)
    unknown_labels = sum(label.get("is_fraud") is None for label in labels)
    observed_labels = {
        "available": sum(label.get("observed_label") is not None for label in labels if "observed_label" in label),
        "missing": sum(label.get("observed_label") is None for label in labels if "observed_label" in label),
        "changed_from_truth": sum(
            label.get("observed_label") is not None
            and label.get("is_fraud") is not None
            and label["observed_label"] != label["is_fraud"]
            for label in labels
            if "observed_label" in label
        ),
        "unavailable": sum("observed_label" not in label for label in labels),
    }
    problems = []
    previous_key = None
    amount_total = 0
    for row in rows:
        event, label = row["event"], row["truth"]
        event_id = event["event_id"]
        if type(event.get("event_seq")) is not int or event["event_seq"] < 1:
            problems.append({"event_id": event_id, "reason": "invalid_event_sequence"})
        try:
            stamp = datetime.fromisoformat(event["occurred_at"])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("naive")
            stamps.append(event["occurred_at"])
        except ValueError, TypeError, KeyError:
            problems.append({"event_id": event_id, "reason": "invalid_event_time"})
            stamp = None
        if stamp is not None and type(event.get("event_seq")) is int:
            key = (stamp, event["event_seq"])
            if previous_key is not None and key <= previous_key:
                problems.append({"event_id": event_id, "reason": "non_chronological_event"})
            previous_key = key
        try:
            minor = amount(row)
            if minor <= 0:
                problems.append({"event_id": event_id, "reason": "non_positive_amount"})
            else:
                amount_total += minor
        except ValueError, TypeError, KeyError:
            problems.append({"event_id": event_id, "reason": "invalid_amount"})
        if label.get("is_fraud") is True and (
            label.get("scenario") not in ("ato", "social_engineering") or not label.get("episode_id")
        ):
            problems.append({"event_id": event_id, "reason": "inconsistent_fraud_scenario"})
        if label.get("is_fraud") is False and (label.get("scenario") != "legitimate" or label.get("episode_id")):
            problems.append({"event_id": event_id, "reason": "inconsistent_legitimate_scenario"})
        declared = run.manifest.get("fraud_scenario")
        if (
            declared in ("ato", "social_engineering")
            and label.get("is_fraud") is True
            and label.get("scenario") != declared
        ):
            problems.append({"event_id": event_id, "reason": "outside_declared_fraud_scenario"})
    problem_reasons = Counter(problem["reason"] for problem in problems)
    configured_fraud = configured_attempts(run.config)
    generator_config = run.manifest.get("config", {})
    full_hashes = all(run.manifest.get(name) is not None for name in ("truth_sha256", "assessments_sha256"))
    return {
        "run_id": str(run.pk),
        "state": run.state,
        "configured": {
            "attempts": run.config.get("n"),
            "fraud_attempts": configured_fraud,
            "seed": run.config.get("seed"),
            "period_days": run.config.get("duration_days"),
            "fraud_ratio": run.config.get("fraud_ratio"),
            "ato_fraction": run.config.get("ato_fraction"),
            "mode": run.config.get("mode"),
            "artifact_id": run.config.get("artifact_id"),
            "fraud_scenario": run.config.get("fraud_scenario", run.manifest.get("fraud_scenario", "mixed")),
            "purpose": run.manifest.get("purpose", run.manifest.get("data_role")),
            "label_noise_ratio": generator_config.get("label_noise_ratio"),
            "label_missing_ratio": generator_config.get("label_missing_ratio"),
            "signal_missing_ratio": generator_config.get("signal_missing_ratio"),
        },
        "actual": {
            "attempts": len(rows),
            "fraud_attempts": actual_fraud,
            "unknown_labels": unknown_labels,
            "by_scenario": dict(by_scenario),
            "by_legitimate_kind": dict(by_kind),
            "amount_minor_total": amount_total,
            "period": {
                "from": min(stamps, key=datetime.fromisoformat, default=None),
                "to": max(stamps, key=datetime.fromisoformat, default=None),
            },
            "unknown_signals": unknown,
            "episodes": len({label.get("episode_id") for label in labels if label.get("episode_id")}),
            "observed_labels": observed_labels,
        },
        "manifest": run.manifest,
        "checks": {
            "complete": True,
            "hash_valid": full_hashes,
            "hash_scope": "events_truth_assessments" if full_hashes else "events_only",
            "hash_status": "verified" if full_hashes else "missing",
            "aligned": True,
            "structure_valid": not problems,
            "problem_count": len(problems),
            "problem_reasons": dict(problem_reasons),
        },
        "problem_events": problems[:500],
        "problem_events_truncated": len(problems) > 500,
        "configured_vs_actual": {
            "fraud_attempts": {
                "configured": configured_fraud,
                "actual": actual_fraud,
                "status": "matches" if configured_fraud == actual_fraud else "differs",
            }
        },
        "warnings": (["snapshot_hashes_missing"] if not full_hashes else [])
        + (["unknown_truth_labels"] if unknown_labels else [])
        + (["configured_actual_fraud_differs"] if configured_fraud != actual_fraud else [])
        + (["passport_validation_problems"] if problems else []),
    }


def amount(row):
    return int(row["event"]["money"]["amount_minor"])


def filter_rows(rows, filters):
    selected = []
    for row in rows:
        event, truth, assessment = row["event"], row["truth"], row["assessment"]
        stamp = datetime.fromisoformat(event["occurred_at"])
        value = amount(row)
        if filters.get("from") and stamp < datetime.fromisoformat(filters["from"]):
            continue
        if filters.get("to") and stamp > datetime.fromisoformat(filters["to"]):
            continue
        if filters.get("amount_min_minor") is not None and value < filters["amount_min_minor"]:
            continue
        if filters.get("amount_max_minor") is not None and value > filters["amount_max_minor"]:
            continue
        if filters.get("scenario") and truth.get("scenario") != filters["scenario"]:
            continue
        if filters.get("episode") and truth.get("episode_id") != filters["episode"]:
            continue
        if filters.get("decision") == "flagged" and not assessment["rules"]["flagged"]:
            continue
        if filters.get("decision") == "unflagged" and assessment["rules"]["flagged"]:
            continue
        selected.append(row)
    return selected


def counts_data(rows, flags):
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    unknown = 0
    for row, flag in zip(rows, flags, strict=True):
        label = row["truth"].get("is_fraud")
        if label is None:
            unknown += 1
        else:
            counts["tp" if label and flag else "fn" if label else "fp" if flag else "tn"] += 1
    tp, fp, fn, tn = (counts[name] for name in ("tp", "fp", "fn", "tn"))
    return {
        "counts": counts,
        "unknown_labels": unknown,
        "alerts": sum(flags),
        "rates": {
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        },
        "denominators": {"precision": tp + fp, "recall": tp + fn, "false_positive_rate": fp + tn},
    }


def amount_buckets(rows):
    buckets = [
        {"min_minor": low, "max_minor": high, "count": 0}
        for low, high in zip(AMOUNT_EDGES, (*AMOUNT_EDGES[1:], None), strict=True)
    ]
    for row in rows:
        value = amount(row)
        index = max(i for i, low in enumerate(AMOUNT_EDGES) if value >= low)
        buckets[index]["count"] += 1
    return buckets


def summary_data(run, rows):
    days = Counter(
        datetime.fromisoformat(row["event"]["occurred_at"]).astimezone(timezone.utc).date().isoformat() for row in rows
    )
    labels = [row["truth"].get("is_fraud") for row in rows]
    flags = [bool(row["assessment"]["rules"]["flagged"]) for row in rows]
    return {
        "run_id": str(run.pk),
        "generator": run.manifest.get("generator"),
        "data_role": run.manifest.get("data_role", run.manifest.get("purpose")),
        "config": run.config,
        "attempts": len(rows),
        "fraud_attempts": sum(label is True for label in labels),
        "unknown_labels": sum(label is None for label in labels),
        "amount_minor_total": sum(amount(row) for row in rows),
        "days": dict(sorted(days.items())),
        "amount_buckets": amount_buckets(rows),
        "metrics": {"rules": counts_data(rows, flags)},
    }


def _is_final_data(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"data_role", "purpose", "split", "partition", "dataset_role", "evaluation_scope"}:
                if isinstance(item, str) and item.casefold() in {"final", "final_test", "test", "holdout"}:
                    return True
            if _is_final_data(item):
                return True
    elif isinstance(value, list):
        return any(_is_final_data(item) for item in value)
    return False


def sandbox_data(run, rows, basis, rules=None, threshold=None, hidden_signals=None):
    if _is_final_data(run.manifest) or _is_final_data(run.config):
        raise ValueError("final_test_tuning_forbidden")
    if basis not in ("rules", "ml", "hybrid"):
        raise ValueError("invalid_basis")
    if hidden_signals is None:
        hidden_signals = []
    if (
        not isinstance(hidden_signals, list)
        or len(set(hidden_signals)) != len(hidden_signals)
        or any(signal not in ("recipient_new", "device_changed") for signal in hidden_signals)
    ):
        raise ValueError("invalid_hidden_signals")
    if hidden_signals and basis != "rules":
        raise ValueError("changed_observations_require_new_model_scores")
    if basis == "rules" and threshold is not None:
        raise ValueError("threshold_not_used_by_rules")
    if basis == "ml" and rules is not None:
        raise ValueError("rules_not_used_by_ml")
    current_rules = [bool(row["assessment"]["rules"]["flagged"]) for row in rows]
    current_ml = [bool(row["assessment"].get("model_flagged")) for row in rows]
    saved_rules_version = rows[0]["assessment"]["rules"].get("rules_version")
    threshold_curve = None
    if basis in ("ml", "hybrid"):
        scores = [row["assessment"].get("model_score") for row in rows]
        artifact_id = run.config.get("artifact_id")
        versions = {row["assessment"].get("features_version") for row in rows}
        if (
            threshold is None
            or not artifact_id
            or len(versions) != 1
            or None in versions
            or any(
                row["assessment"].get("model_status") != "ready" or row["assessment"].get("artifact_id") != artifact_id
                for row in rows
            )
            or any(
                type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1 for score in scores
            )
        ):
            raise ValueError("compatible_saved_scores_required")
        new_ml = [score >= threshold for score in scores]
        unique = sorted(set(scores))
        sampled = (
            {unique[i * (len(unique) - 1) // min(100, len(unique) - 1)] for i in range(min(100, len(unique) - 1) + 1)}
            if len(unique) > 1
            else set(unique)
        )
        sampled.update((0.0, threshold, 1.0))
    else:
        new_ml = current_ml
    if basis in ("rules", "hybrid"):
        if any(
            row["assessment"].get("features_version") != FEATURE_VERSION
            or row["assessment"]["rules"].get("rules_version") != RULES_VERSION
            for row in rows
        ):
            raise ValueError("incompatible_saved_rule_or_feature_version")
        config = RuleConfig(**(rules or {}))
        try:
            if hidden_signals:
                if any(row["assessment"].get("features_version") != FEATURE_VERSION for row in rows):
                    raise ValueError("incompatible_saved_feature_version")
                offset = run.manifest.get("world", {}).get("timezone_offset_minutes")
                if type(offset) is not int:
                    raise ValueError("missing_feature_timezone")
                original_events = [ObservedEvent.model_validate(row["event"]) for row in rows]
                original_features = feature_rows(original_events, timezone_offset_minutes=offset)
                if any(
                    feature != row["assessment"]["features"]
                    for row, feature in zip(rows, original_features, strict=True)
                ):
                    raise ValueError("saved_feature_parity_failed")
                masked_events = [
                    event.model_copy(update={signal: None for signal in hidden_signals}) for event in original_events
                ]
                projected_features = feature_rows(masked_events, timezone_offset_minutes=offset)
            else:
                projected_features = [row["assessment"]["features"] for row in rows]
            new_rules = [evaluate_rules(feature, config)["flagged"] for feature in projected_features]
        except (KeyError, TypeError) as exc:
            raise ValueError("compatible_saved_features_required") from exc
    else:
        config = None
        new_rules = current_rules
    if basis in ("ml", "hybrid"):
        threshold_curve = [
            {
                "threshold": point,
                **counts_data(
                    rows,
                    [score >= point or (basis == "hybrid" and new_rules[i]) for i, score in enumerate(scores)],
                ),
            }
            for point in sorted(sampled)
        ]
    before = (
        current_rules
        if basis == "rules"
        else current_ml
        if basis == "ml"
        else [a or b for a, b in zip(current_rules, current_ml, strict=True)]
    )
    after = (
        new_rules
        if basis == "rules"
        else new_ml
        if basis == "ml"
        else [a or b for a, b in zip(new_rules, new_ml, strict=True)]
    )
    changed = [
        {"event_id": row["event"]["event_id"], "position": row["position"], "before": old, "after": new}
        for row, old, new in zip(rows, before, after, strict=True)
        if old != new
    ]
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[row["truth"].get("scenario") or "unknown"].append(i)
        if row["truth"].get("legitimate_kind"):
            groups["legitimate_analogue"].append(i)
        if row["event"].get("recipient_new") is None or row["event"].get("device_changed") is None or hidden_signals:
            groups["unknown_observation"].append(i)
    return {
        "run_id": str(run.pk),
        "basis": basis,
        "original": counts_data(rows, before),
        "variant": counts_data(rows, after),
        "by_group": {
            name: {
                "original": counts_data([rows[i] for i in ids], [before[i] for i in ids]),
                "variant": counts_data([rows[i] for i in ids], [after[i] for i in ids]),
            }
            for name, ids in groups.items()
        },
        "changed": {"total": len(changed), "rows": changed[:500], "truncated": len(changed) > 500},
        "source_config": {
            "rules_version": saved_rules_version,
            "rules": rows[0]["assessment"].get("rules_config")
            if all(row["assessment"].get("rules_config") == rows[0]["assessment"].get("rules_config") for row in rows)
            else None,
            "artifact_id": run.config.get("artifact_id"),
            "saved_threshold": rows[0]["assessment"].get("threshold"),
        },
        "variant_config": {
            "rules": config.model_dump(mode="json") if config else None,
            "threshold": threshold,
            "hidden_signals": hidden_signals,
        },
        "observation_projection": {
            "source_events_sha256": run.manifest["events_sha256"],
            "masked_signals": hidden_signals,
            "recomputed_features": bool(hidden_signals),
        },
        "threshold_curve": threshold_curve,
        "warnings": ["diagnostic_only", "hypothetical_not_bank_activation"]
        if run.manifest.get("data_role") not in ("development", "validation")
        else ["hypothetical_not_bank_activation"],
    }


def queue_data(run, rows, capacity, order, cutoff):
    effective_cutoff = cutoff or max((row["event"]["occurred_at"] for row in rows), key=datetime.fromisoformat)
    arrived = [
        row
        for row in rows
        if datetime.fromisoformat(row["event"]["occurred_at"]) <= datetime.fromisoformat(effective_cutoff)
    ]
    candidates = [row for row in arrived if row["assessment"]["rules"]["flagged"]]
    if order == "score":
        artifact_id = run.config.get("artifact_id")
        if not artifact_id or any(
            type(row["assessment"].get("model_score")) not in (int, float)
            or not math.isfinite(row["assessment"]["model_score"])
            or row["assessment"].get("model_status") != "ready"
            or row["assessment"].get("artifact_id") != artifact_id
            for row in candidates
        ):
            raise ValueError("compatible_saved_scores_required")
        candidates.sort(
            key=lambda row: (
                -row["assessment"]["model_score"],
                datetime.fromisoformat(row["event"]["occurred_at"]),
                row["position"],
            )
        )
    elif order == "arrival":
        candidates.sort(key=lambda row: (datetime.fromisoformat(row["event"]["occurred_at"]), row["position"]))
    else:
        raise ValueError("invalid_order")
    chosen = candidates[:capacity]
    episode_labels = defaultdict(set)
    for row in arrived:
        if episode_id := row["truth"].get("episode_id"):
            episode_labels[episode_id].add(row["truth"].get("is_fraud"))
    known_episodes = {episode_id for episode_id, labels in episode_labels.items() if labels == {True}}
    unknown_episodes = set(episode_labels) - known_episodes
    reviewed_episode_ids = {row["truth"].get("episode_id") for row in chosen if row["truth"].get("episode_id")}
    found = set()
    found_unknown = set()
    curve = [{"capacity": 0, "reviews": 0, "fraud_episodes_found": 0, "unknown_episodes_reviewed": 0}]
    for index, row in enumerate(candidates, start=1):
        if episode_id := row["truth"].get("episode_id"):
            if episode_id in known_episodes:
                found.add(episode_id)
            elif episode_id in unknown_episodes:
                found_unknown.add(episode_id)
        if index <= 100 or index == len(candidates):
            curve.append(
                {
                    "capacity": index,
                    "reviews": index,
                    "fraud_episodes_found": len(found),
                    "unknown_episodes_reviewed": len(found_unknown),
                }
            )
    episode_ids = reviewed_episode_ids & known_episodes
    return {
        "run_id": str(run.pk),
        "unit": "alerted_operation",
        "alert_basis": "saved_rules",
        "capacity": capacity,
        "order": order,
        "cutoff": effective_cutoff,
        "arrived": len(arrived),
        "available_alerts": len(candidates),
        "reviewed": len(chosen),
        "false_reviews": sum(row["truth"].get("is_fraud") is False for row in chosen),
        "unknown_review_labels": sum(row["truth"].get("is_fraud") is None for row in chosen),
        "fraud_episodes_found": len(episode_ids),
        "fraud_episodes_arrived": len(known_episodes),
        "unknown_episodes_arrived": len(unknown_episodes),
        "unknown_episodes_reviewed": len(reviewed_episode_ids & unknown_episodes),
        "unknown_unlinked_rows": sum(
            row["truth"].get("is_fraud") is None and not row["truth"].get("episode_id") for row in arrived
        ),
        "missed_fraud_episodes": len(known_episodes - episode_ids),
        "episode_recall": len(episode_ids) / len(known_episodes) if known_episodes else None,
        "usefulness_by_capacity": curve,
        "rows": [
            {
                "event_id": row["event"]["event_id"],
                "position": row["position"],
                "occurred_at": row["event"]["occurred_at"],
                "episode_id": row["truth"].get("episode_id"),
                "is_fraud": row["truth"].get("is_fraud"),
            }
            for row in chosen[:500]
        ],
        "rows_truncated": len(chosen) > 500,
        "warnings": [
            "offline_snapshot_at_cutoff",
            "only_saved_rule_alerts_ranked",
            "synthetic_capacity; no human throughput measured",
        ]
        + (["unknown_episode_truth_excluded"] if unknown_episodes else []),
    }


def graph_data(run, rows, focus_event_id):
    """Bounded one-hop observed graph around a selected operation."""
    focus = next((row for row in rows if row["event"]["event_id"] == focus_event_id), None)
    if focus is None:
        raise ValueError("focus_event_not_in_selected_rows")
    focus_event = focus["event"]
    anchors = {focus_event.get("source_account_id"), focus_event.get("target_account_id")}
    if None in anchors:
        raise Conflict("account_ids_required_for_graph")
    local_rows = [
        row
        for row in rows
        if row["event"].get("source_account_id") in anchors or row["event"].get("target_account_id") in anchors
    ]
    all_nodes = set()
    edges = {}
    for row in local_rows:
        event = row["event"]
        source, target = event.get("source_account_id"), event.get("target_account_id")
        if not source or not target:
            raise Conflict("account_ids_required_for_graph")
        all_nodes.update((source, target))
        pair = (source, target)
        edge = edges.setdefault(
            pair,
            {
                "source": source,
                "target": target,
                "count": 0,
                "amount_minor_total": 0,
                "event_ids": [],
                "closest_position": abs(row["position"] - focus["position"]),
            },
        )
        edge["count"] += 1
        edge["amount_minor_total"] += amount(row)
        edge["closest_position"] = min(edge["closest_position"], abs(row["position"] - focus["position"]))
        if len(edge["event_ids"]) < 50:
            edge["event_ids"].append(event["event_id"])
    selected_pairs = set()
    displayed_nodes = set()
    for pair, edge in sorted(edges.items(), key=lambda item: (item[1]["closest_position"], item[0])):
        if len(selected_pairs) >= 200:
            break
        if len(displayed_nodes | set(pair)) > 100:
            continue
        selected_pairs.add(pair)
        displayed_nodes.update(pair)
    nodes = defaultdict(lambda: {"incoming": 0, "outgoing": 0})
    for row in local_rows:
        event = row["event"]
        pair = (event["source_account_id"], event["target_account_id"])
        if pair in selected_pairs:
            nodes[pair[0]]["outgoing"] += 1
            nodes[pair[1]]["incoming"] += 1
    visible = [
        {key: value for key, value in edge.items() if key != "closest_position"}
        | {"truncated": edge["count"] > len(edge["event_ids"])}
        for pair, edge in sorted(edges.items())
        if pair in selected_pairs
    ]
    return {
        "run_id": str(run.pk),
        "focus_event_id": focus_event_id,
        "selected": sum(edge["count"] for edge in visible),
        "total_local_events": len(local_rows),
        "total_nodes": len(all_nodes),
        "total_edges": len(edges),
        "omitted_nodes": len(all_nodes - displayed_nodes),
        "omitted_edges": len(edges) - len(visible),
        "nodes": [{"id": key, **value} for key, value in sorted(nodes.items())],
        "edges": visible,
        "basis": "observed_saved_events_only",
        "neighborhood": "shared_account_one_hop",
        "node_cap": 100,
        "edge_cap": 200,
    }
