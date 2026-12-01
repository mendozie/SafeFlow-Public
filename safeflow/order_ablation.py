"""Frozen, label-independent permutation of complete public access cases."""

import json
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256

from safeflow.access_generator import (
    AccessDataset,
    EpisodePlan,
    PublicAccessPlan,
    execute_access_plans,
    truth_for_plans,
)
from safeflow.evaluation import SplitError
from safeflow.generator import _rng
from scripts.phase2.access_development import case_temporal_split


def full_interval_split(dataset):
    """Freeze original payment parts, then purge whole intervals and unsafe slots.

    A 900-second preparation guard is independent of the selected public route.
    The longest same-size payment span guards every possible destination slot.
    Purged cases remain in the chronological execution and observed history.
    """
    try:
        result = case_temporal_split(
            [event.model_dump(mode="json") for event in dataset.events],
            [target.model_dump(mode="json") for target in dataset.truth],
            dataset.event_case_ids,
        )
    except SplitError as error:
        result = error.partition
    result.pop("validation_errors", None)
    plans = [plan.public for plan in dataset.case_plans]
    spans = {}
    for plan in plans:
        first = min(payment.occurred_at for payment in plan.payments)
        if any(first - action.occurred_at > timedelta(seconds=900) for action in plan.actions):
            raise ValueError("preparation exceeds frozen 900-second slot guard")
        size = len(plan.payments)
        spans[size] = max(spans.get(size, timedelta()), max(p.occurred_at for p in plan.payments) - first)
    cuts = result["cut_indices_before_purge"]
    boundaries = [dataset.events[index].occurred_at if index < len(dataset.events) else None for index in cuts[1:3]]
    lower_bounds = [datetime.fromisoformat(dataset.world["start_at"]), *boundaries]
    upper_bounds = [*boundaries, None]
    membership = {eid: part for part, ids in result["parts"].items() for eid in ids}
    rejected = set()
    for plan in plans:
        parts = {membership.get(str(payment.event_id)) for payment in plan.payments}
        if len(parts) != 1 or None in parts:
            rejected.add(str(plan.case_id))
            continue
        part_index = ("train", "validation", "test").index(next(iter(parts)))
        first = min(payment.occurred_at for payment in plan.payments)
        lower, upper = lower_bounds[part_index], upper_bounds[part_index]
        if (
            lower is None
            or first - timedelta(seconds=900) < lower
            or (upper is not None and first + spans[len(plan.payments)] >= upper)
        ):
            rejected.add(str(plan.case_id))
    result["parts"] = {
        part: [eid for eid in ids if dataset.event_case_ids[eid] not in rejected]
        for part, ids in result["parts"].items()
    }
    previous_reasons = {item["event_id"]: item["reason"] for item in result["excluded"]}
    result["excluded"] = [
        {
            "event_id": str(event.event_id),
            "reason": previous_reasons.get(str(event.event_id), "case_interval_or_slot_guard_crosses_time_boundary"),
        }
        for event in dataset.events
        if dataset.event_case_ids[str(event.event_id)] in rejected
    ]
    result["preparation_guard_seconds"] = 900
    result["boundaries"] = {
        part: {"start": lower.isoformat() if lower else None, "end": upper.isoformat() if upper else None}
        for part, lower, upper in zip(result["parts"], lower_bounds, upper_bounds, strict=True)
    }
    labels = {str(target.event_id): target.is_fraud for target in dataset.truth}
    failures = [
        f"both classes required in {part}; change configuration, no random fallback"
        for part, ids in result["parts"].items()
        if {labels[eid] for eid in ids} != {False, True}
    ]
    if failures:
        raise SplitError({**result, "validation_errors": failures})
    return result


def ablate_order(dataset, seed):
    """Move each eligible complete case once to a same-size original time slot.

    Eligibility and permutation depend on public mechanics, never private
    actor/intent labels or route categories. No outcome-dependent retries occur.
    Private intentions are attached only after public chronological execution.
    """
    if (
        dataset.events != dataset.clean_events
        or dataset.observations != dataset.clean_observations
        or dataset.observation_changes
    ):
        raise ValueError("order ablation requires complete undistorted observations")
    split = full_interval_split(dataset)
    public = [PublicAccessPlan.model_validate(plan.public) for plan in dataset.case_plans]
    membership = {eid: part for part, ids in split["parts"].items() for eid in ids}
    groups = defaultdict(list)
    for index, plan in enumerate(public):
        part = membership.get(str(plan.payments[0].event_id))
        if part is not None:
            groups[part, len(plan.payments)].append(index)
    rng = _rng(seed, "order-ablation-v1")
    destinations = {index: index for index in range(len(public))}
    for key in sorted(groups):
        indices = sorted(groups[key], key=lambda index: min(p.occurred_at for p in public[index].payments))
        slots = list(indices)
        rng.shuffle(slots)
        destinations.update(zip(indices, slots, strict=True))
    moved, permutation = [], []
    for index, plan in enumerate(public):
        original_first = min(payment.occurred_at for payment in plan.payments)
        slot = public[destinations[index]]
        final_first = min(payment.occurred_at for payment in slot.payments)
        delta = final_first - original_first
        shifted = plan.model_copy(
            update={
                field: tuple(
                    item.model_copy(update={"occurred_at": item.occurred_at + delta}) for item in getattr(plan, field)
                )
                for field in ("payments", "actions")
            }
        )
        moved.append(PublicAccessPlan.model_validate(shifted))
        permutation.append(
            {
                "case_id": str(plan.case_id),
                "slot_case_id": str(slot.case_id),
                "part": membership.get(str(plan.payments[0].event_id)),
                "payment_count": len(plan.payments),
                "original_first_payment_at": original_first.isoformat(),
                "final_first_payment_at": final_first.isoformat(),
                "shift_seconds": delta.total_seconds(),
            }
        )
    world = deepcopy(dataset.world)
    execution = execute_access_plans(world, moved)
    private = {plan.public.case_id: (plan.actor_control, plan.owner_intent) for plan in dataset.case_plans}
    plans = [
        EpisodePlan(public=plan, actor_control=private[plan.case_id][0], owner_intent=private[plan.case_id][1])
        for plan in moved
    ]
    truth = truth_for_plans(execution, plans)
    shuffled = AccessDataset(
        events=execution.events,
        truth=truth,
        world=world,
        clean_events=list(execution.events),
        observations=execution.observations,
        clean_observations=list(execution.observations),
        case_plans=plans,
        event_case_ids=execution.event_case_ids,
        mechanism_traces=execution.mechanism_traces,
    )

    def fingerprint(values):
        return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    translations_match = True
    intervals_match = True
    for before, after, record in zip(public, moved, permutation, strict=True):
        delta = after.payments[0].occurred_at - before.payments[0].occurred_at
        normalized = after.model_copy(
            update={
                field: tuple(
                    item.model_copy(update={"occurred_at": item.occurred_at - delta}) for item in getattr(after, field)
                )
                for field in ("payments", "actions")
            }
        )
        translations_match &= normalized == before
        if record["part"] is not None:
            limits = split["boundaries"][record["part"]]
            stamps = [item.occurred_at for item in (*after.actions, *after.payments)]
            intervals_match &= min(stamps) >= datetime.fromisoformat(limits["start"])
            intervals_match &= limits["end"] is None or max(stamps) < datetime.fromisoformat(limits["end"])
    audit = {
        "namespace": "order-ablation-v1",
        "seed": seed,
        "shuffle_count": 1,
        "strata": "original partition and payment count",
        "permutation": permutation,
        "original_public_sha256": fingerprint([plan.model_dump(mode="json") for plan in public]),
        "shuffled_public_sha256": fingerprint([plan.model_dump(mode="json") for plan in moved]),
        "permutation_sha256": fingerprint(permutation),
        "invariants": {
            "case_event_membership": execution.event_case_ids == dataset.event_case_ids,
            "truth_by_event": {str(t.event_id): t for t in truth} == {str(t.event_id): t for t in dataset.truth},
            "single_translation_per_case": translations_match,
            "original_split_membership_preserved": intervals_match,
        },
    }
    if not all(audit["invariants"].values()):
        raise ValueError("order ablation invariants failed")
    return shuffled, split, audit
