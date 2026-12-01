from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from safeflow.access_generator import AccessGeneratorConfig, execute_access_plans, generate_access, truth_for_plans
from safeflow.order_ablation import ablate_order, full_interval_split


def test_split_excludes_complete_preparation_interval_with_fixed_slot_guard():
    dataset = generate_access(AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2))
    split = full_interval_split(dataset)
    times = [event.occurred_at for event in dataset.events]
    boundaries = [times[index] for index in split["cut_indices_before_purge"][1:3]]
    by_case = {str(plan.public.case_id): plan.public for plan in dataset.case_plans}
    for part, ids in split["parts"].items():
        lower = (
            datetime.fromisoformat(dataset.world["start_at"])
            if part == "train"
            else boundaries[0 if part == "validation" else 1]
        )
        for eid in ids:
            plan = by_case[dataset.event_case_ids[eid]]
            first = min(payment.occurred_at for payment in plan.payments)
            assert first - timedelta(seconds=900) >= lower


def test_permutation_preserves_plans_and_truth_but_reexecutes_chronologically():
    dataset = generate_access(AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2))
    before = deepcopy(dataset)
    shuffled, split, audit = ablate_order(dataset, 42)
    assert dataset == before
    assert shuffled.events != dataset.events
    assert split == full_interval_split(dataset)
    assert shuffled.event_case_ids == dataset.event_case_ids
    old_plans = {p.public.case_id: p for p in dataset.case_plans}
    for private in shuffled.case_plans:
        original = old_plans[private.public.case_id]
        delta = private.public.payments[0].occurred_at - original.public.payments[0].occurred_at
        expected = original.public.model_dump(mode="json")
        for field in ("payments", "actions"):
            for item in expected[field]:
                item["occurred_at"] = (
                    (datetime.fromisoformat(item["occurred_at"]) + delta).isoformat().replace("+00:00", "Z")
                )
        assert private.public.model_dump(mode="json") == expected
        assert private.actor_control == original.actor_control
        assert private.owner_intent == original.owner_intent
    assert [e.event_seq for e in shuffled.events] == list(range(1, 601))
    assert [e.occurred_at for e in shuffled.events] == sorted(e.occurred_at for e in shuffled.events)
    assert {t.event_id: t for t in shuffled.truth} == {t.event_id: t for t in dataset.truth}
    assert audit["namespace"] == "order-ablation-v1"
    assert len(audit["permutation"]) == len(dataset.case_plans)


def test_one_permutation_is_reproducible_and_independent_of_private_intentions():
    dataset = generate_access(AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2))
    shuffled, split, audit = ablate_order(dataset, 42)
    changed = deepcopy(dataset)
    changed.case_plans = [
        p.model_copy(
            update={
                "actor_control": "owner" if p.actor_control == "attacker" else "attacker",
                "owner_intent": "genuine",
            }
        )
        for p in changed.case_plans
    ]
    execution = execute_access_plans(changed.world, [p.public for p in changed.case_plans])
    changed.truth = truth_for_plans(execution, changed.case_plans)
    second, changed_split, changed_audit = ablate_order(changed, 42)
    assert second.events == shuffled.events
    assert second.observations == shuffled.observations
    assert changed_split == split
    assert changed_audit == audit
    repeated = ablate_order(dataset, 42)
    assert repeated == (shuffled, split, audit)


def test_slot_permutation_matches_across_rates_and_overlap_control():
    audits = []
    for rate, route in (("0.10", "illustrative"), ("0.20", "illustrative"), ("0.20", "overlap")):
        dataset = generate_access(
            AccessGeneratorConfig(n=600, seed=42, fraud_ratio=rate, route_mode=route, duration_days=2)
        )
        shuffled, split, audit = ablate_order(dataset, 42)
        audits.append(audit["permutation"])
        plans = {str(p.public.case_id): p.public for p in shuffled.case_plans}
        for part, ids in split["parts"].items():
            limits = split["boundaries"][part]
            for eid in ids:
                plan = plans[shuffled.event_case_ids[eid]]
                stamps = [item.occurred_at for item in (*plan.actions, *plan.payments)]
                assert min(stamps) >= datetime.fromisoformat(limits["start"])
                assert limits["end"] is None or max(stamps) < datetime.fromisoformat(limits["end"])
    assert audits[0] == audits[1] == audits[2]


def test_ablation_rejects_missing_or_delayed_observations():
    for availability in ("none", "delayed"):
        dataset = generate_access(AccessGeneratorConfig(n=600, seed=42, availability=availability))
        with pytest.raises(ValueError, match="complete undistorted"):
            ablate_order(dataset, 42)
