"""Deterministic bounded train-only pairs for a future low-FPR ranking probe.

This module does not choose a schedule or fit a model. The caller supplies
observed train labels, frozen train scores, public event identities, five
aligned world copies, positive row weights, and explicit pair counts. Returned
pair indices refer to rows AFTER applying ``order`` to the caller's matrix.
Private truth, case membership, and validation rows are not inputs.
"""

import hashlib
import json
import math
import random
from collections import defaultdict

import numpy as np


def _identity_values(values, count, name):
    items = tuple(values)
    if len(items) != count or any(not isinstance(item, str) or not item for item in items):
        raise ValueError(f"{name} require one nonempty string per train row")
    return items


def _draw(seed, world, dataset, event_id, population, count):
    identity = json.dumps([seed, world, dataset, event_id], separators=(",", ":"))
    number = int.from_bytes(hashlib.sha256(identity.encode()).digest()[:8], "big")
    return random.Random(number).sample(population, count)


def build_tail_pairs(
    *,
    labels,
    scores,
    worlds,
    datasets,
    event_ids,
    parts,
    sample_weights,
    hard_fraction,
    hard_per_positive,
    uniform_per_positive,
    seed,
    expected_worlds=5,
):
    """Return order, contiguous group IDs, explicit pairs, weights and audit."""
    labels = np.asarray(labels)
    if labels.ndim != 1 or not len(labels) or not np.isin(labels, (0, 1)).all():
        raise ValueError("tail pairs require nonempty observed binary train labels")
    n_rows = len(labels)
    scores = np.asarray(scores, dtype=np.float64)
    weights = np.asarray(sample_weights, dtype=np.float64)
    if (
        scores.shape != (n_rows,)
        or not np.isfinite(scores).all()
        or weights.shape != (n_rows,)
        or not np.isfinite(weights).all()
        or (weights <= 0).any()
    ):
        raise ValueError("tail pairs require aligned finite scores and positive row weights")
    worlds = _identity_values(worlds, n_rows, "world IDs")
    datasets = _identity_values(datasets, n_rows, "dataset IDs")
    event_ids = _identity_values(event_ids, n_rows, "public event IDs")
    parts = _identity_values(parts, n_rows, "split parts")
    if any(part != "train" for part in parts):
        raise ValueError("tail pair inputs must contain train rows only")
    if type(expected_worlds) is not int or expected_worlds < 2 or len(set(worlds)) != expected_worlds:
        raise ValueError("tail pairs require the declared distinct train worlds")
    if (
        type(hard_per_positive) is not int
        or hard_per_positive < 0
        or type(uniform_per_positive) is not int
        or uniform_per_positive < 0
        or hard_per_positive + uniform_per_positive == 0
        or type(hard_fraction) not in (int, float)
        or not math.isfinite(hard_fraction)
        or not 0 <= hard_fraction <= 1
        or (hard_fraction == 0) != (hard_per_positive == 0)
        or type(seed) is not int
    ):
        raise ValueError("tail pair counts, hard fraction and seed require fixed valid values")

    original = defaultdict(list)
    seen = set()
    for index, (world, dataset, event_id) in enumerate(zip(worlds, datasets, event_ids, strict=True)):
        key = (world, dataset, event_id)
        if key in seen:
            raise ValueError("duplicate public event identity within train world and dataset")
        seen.add(key)
        original[(dataset, event_id)].append(index)
    for indices in original.values():
        if (
            len(indices) != expected_worlds
            or len({worlds[index] for index in indices}) != expected_worlds
            or len({labels[index] for index in indices}) != 1
            or abs(sum(weights[index] for index in indices) - 1.0) > 1e-9
        ):
            raise ValueError("original event labels or weight mass differ across train worlds")

    order = np.asarray(
        sorted(range(n_rows), key=lambda index: (worlds[index], datasets[index], event_ids[index])), dtype=np.int64
    )
    group_rows = defaultdict(list)
    for sorted_index, source_index in enumerate(order):
        group_rows[(worlds[source_index], datasets[source_index])].append(sorted_index)
    group_ids = np.empty(n_rows, dtype=np.int64)
    pairs = []
    pair_weights = []
    hard_counts = {}
    count_per_positive = hard_per_positive + uniform_per_positive
    for group_number, ((world, dataset), indices) in enumerate(sorted(group_rows.items())):
        group_ids[indices] = group_number
        positives = [index for index in indices if labels[order[index]] == 1]
        negatives = [index for index in indices if labels[order[index]] == 0]
        if not positives or not negatives:
            raise ValueError("each train world and dataset requires both observed classes")
        ranked_negatives = sorted(negatives, key=lambda index: (-scores[order[index]], event_ids[order[index]]))
        hard_count = math.ceil(hard_fraction * len(negatives))
        hard = ranked_negatives[:hard_count]
        uniform = sorted(ranked_negatives[hard_count:], key=lambda index: event_ids[order[index]])
        if len(hard) < hard_per_positive or len(uniform) < uniform_per_positive:
            raise ValueError("insufficient distinct hard or uniform negatives for fixed pair schedule")
        hard_counts[json.dumps([world, dataset], separators=(",", ":"))] = len(hard)
        for positive in positives:
            identity = event_ids[order[positive]]
            selected_hard = _draw(seed, world, dataset, f"hard:{identity}", hard, hard_per_positive)
            selected_uniform = _draw(seed, world, dataset, f"uniform:{identity}", uniform, uniform_per_positive)
            for negative in (*selected_hard, *selected_uniform):
                pairs.append((positive, negative))
                pair_weights.append(weights[order[positive]] / count_per_positive)

    return {
        "order": order,
        "group_ids": group_ids,
        "pairs": np.asarray(pairs, dtype=np.int32).reshape(-1, 2),
        "pairs_weight": np.asarray(pair_weights, dtype=np.float64),
        "audit": {
            "rows": n_rows,
            "original_events": len(original),
            "worlds": expected_worlds,
            "groups": len(group_rows),
            "observed_positive_versions": int((labels == 1).sum()),
            "pairs": len(pairs),
            "hard_pairs": int((labels == 1).sum()) * hard_per_positive,
            "uniform_pairs": int((labels == 1).sum()) * uniform_per_positive,
            "hard_pool_by_group": hard_counts,
            "positive_pair_weight_sum": float(sum(pair_weights)),
        },
    }
