from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from safeflow.access_generator import _episode_plans, _initial_world
from safeflow.recipient_generator import (
    RecipientGeneratorConfig,
    RecipientPool,
    generate_recipients,
    plan_recipient_cases,
)
from safeflow.replay import validate_replay


def test_pool_retires_full_account_and_replacement_spends_finite_reserve():
    config = RecipientGeneratorConfig(n=30, clients=3, active_slots=1, capacity_cases=1, reserve_accounts=3)
    world = _initial_world(config)
    pool = RecipientPool(config, world)
    operator = next(iter(pool.operators))
    first, trace = pool.allocate(operator, config.start_at + timedelta(days=1))
    second, renewed = pool.allocate(operator, config.start_at + timedelta(days=1, minutes=1))
    assert first != second
    assert trace["activation"] is True
    assert trace["used_cases_after"] == 1
    assert trace["remaining_reserve"] == 2
    assert renewed["remaining_reserve"] == 1
    assert renewed["retirement"]["reason"] == "capacity"
    assert renewed["retirement"]["account_id"] == first


def test_ttl_renews_at_expiry_and_reports_unknown_new_recipient_history():
    config = RecipientGeneratorConfig(n=30, clients=3, active_slots=1, capacity_cases=100, reserve_accounts=3)
    pool = RecipientPool(config, _initial_world(config))
    operator = next(iter(pool.operators))
    first, trace = pool.allocate(operator, config.start_at + timedelta(days=1))
    second, renewed = pool.allocate(operator, datetime.fromisoformat(trace["expires_at"]))
    assert second != first
    assert renewed["retirement"]["reason"] == "ttl"
    assert renewed["used_cases_before"] == 0


def test_reserve_is_finite_and_no_role_or_lifecycle_state_enters_public_registry():
    config = RecipientGeneratorConfig(n=30, clients=3, active_slots=1, capacity_cases=1, reserve_accounts=1)
    world = _initial_world(config)
    pool = RecipientPool(config, world)
    operator = next(iter(pool.operators))
    pool.allocate(operator, config.start_at + timedelta(days=1))
    with pytest.raises(ValueError, match="reserve exhausted.*incomplete"):
        pool.allocate(operator, config.start_at + timedelta(days=2))
    assert len(world["accounts"]) == 6 + 15
    assert all(set(a) == {"account_id", "client_id", "currency", "initial_balance_minor"} for a in world["accounts"])
    assert all(set(c) == {"client_id", "known_devices", "profile", "typical_amount_minor"} for c in world["clients"])


def test_recipient_world_exact_quota_repeatability_receive_only_pools_and_lawful_analogues():
    config = RecipientGeneratorConfig(n=600, clients=6, fraud_ratio="0.20", reserve_accounts=16)
    dataset = generate_recipients(config)
    assert len(dataset.events) == 600
    assert sum(t.is_fraud for t in dataset.truth) == 120
    assert dataset == generate_recipients(config)
    assert dataset.world["generator_version"] == "generator.v4"
    assert {r["analogous_kind"] for r in dataset.recipient_traces} == {
        "peer",
        "merchant",
        "aggregator",
        "fundraiser",
        "attacker",
    }
    original_sources = {a["account_id"] for a in _initial_world(config)["accounts"]}
    assert {str(e.source_account_id) for e in dataset.events} <= original_sources
    assert validate_replay(dataset.events, dataset.world)["events_checked"] == 600
    assert any(e.recipient_new is False for e, t in zip(dataset.events, dataset.truth, strict=True) if not t.is_fraud)


def test_matched_overlap_public_stream_ignores_private_intention_permutations():
    config = RecipientGeneratorConfig(n=120, clients=6, fraud_ratio="0.20", condition="matched_overlap")
    world = _initial_world(config)
    plans = _episode_plans(config, world)
    before = deepcopy((world, plans))
    changed = [
        p.model_copy(
            update={
                "actor_control": "owner" if p.actor_control == "attacker" else "attacker",
                "owner_intent": "genuine",
            }
        )
        for p in plans
    ]
    first = plan_recipient_cases(config, world, plans)
    second = plan_recipient_cases(config, world, changed)
    assert first.events == second.events
    assert first.observations == second.observations
    assert [p.public for p in first.case_plans] == [p.public for p in second.case_plans]
    assert first.private_infrastructure == second.private_infrastructure
    assert first.recipient_traces == second.recipient_traces
    assert first.truth != second.truth
    assert (world, plans) == before


def test_source_routes_timing_and_amounts_are_rate_independent_without_old_cyclic_rosters():
    common = dict(n=600, clients=6, seed=82001)
    first = generate_recipients(RecipientGeneratorConfig(**common, fraud_ratio="0.01"))
    second = generate_recipients(RecipientGeneratorConfig(**common, fraud_ratio="0.20"))
    assert first.world == second.world
    for a, b in zip(first.case_plans, second.case_plans, strict=True):
        assert a.public.case_id == b.public.case_id
        assert a.public.source_account_id == b.public.source_account_id
        assert a.public.route == b.public.route
        assert a.public.device_id == b.public.device_id
        assert a.public.payments == b.public.payments
        assert [(x.kind, x.occurred_at) for x in a.public.actions] == [
            (x.kind, x.occurred_at) for x in b.public.actions
        ]
    controls = [
        generate_recipients(RecipientGeneratorConfig(**common, fraud_ratio=rate, condition="matched_overlap"))
        for rate in ("0.01", "0.20")
    ]
    assert controls[0].events == controls[1].events
    assert controls[0].observations == controls[1].observations


def test_invalid_ratios_and_unsupported_observation_layers_are_rejected():
    for values in (
        {"lawful_service_ratio": "NaN"},
        {"lawful_service_ratio": "0.8", "fundraiser_ratio": "0.3"},
        {"active_slots": 4, "reserve_accounts": 2},
        {"availability": "none"},
        {"label_noise_ratio": "0.1"},
        {"recovery_lead_seconds": 901},
        {"warmup_seconds": 899, "recovery_lead_seconds": 800},
    ):
        with pytest.raises(ValueError):
            RecipientGeneratorConfig(**values)


def test_all_role_pools_share_capacity_ttl_ranges_and_never_exceed_active_slots():
    config = RecipientGeneratorConfig(n=60, clients=3, reserve_accounts=8)
    pool = RecipientPool(config, _initial_world(config))
    for operator in pool.operators:
        targets = set()
        for i in range(8):
            target, trace = pool.allocate(operator, config.start_at + timedelta(days=1, seconds=i))
            targets.add(target)
            assert 12 <= trace["capacity_cases"] <= 36
            lifetime = datetime.fromisoformat(trace["expires_at"]) - datetime.fromisoformat(trace["activated_at"])
            assert timedelta(days=4) <= lifetime <= timedelta(days=10)
            assert trace["retirement"] is None
        assert len(targets) <= 2


def test_pool_renewals_start_cold_observed_history_without_invented_account_age():
    from safeflow.network_features import network_feature_rows

    config = RecipientGeneratorConfig(n=600, clients=6, reserve_accounts=128, capacity_cases=1, active_slots=1)
    dataset = generate_recipients(config)
    rows = network_feature_rows(dataset.events)
    by_event = {str(event.event_id): (event, row) for event, row in zip(dataset.events, rows, strict=True)}
    renewals = [
        trace for trace in dataset.recipient_traces if trace["allocation"] and trace["allocation"]["retirement"]
    ]
    assert renewals
    for trace in renewals:
        event, row = by_event[trace["event_ids"][0]]
        assert event.recipient_new is True
        assert row["recipient_incoming_count_1d"] == 0
        assert row["recipient_observed_before"] == 0
        assert row["recipient_seconds_since_previous_attempt"] == 0
    assert all(action.occurred_at >= config.start_at for p in dataset.case_plans for action in p.public.actions)


def test_access_routes_and_jitter_ignore_legacy_private_rosters():
    first = RecipientGeneratorConfig(n=120, clients=6, seed=82002)
    changed = first.model_copy(
        update={"lawful_routes": ("existing_session",), "ato_routes": ("recovery",), "app_routes": ("new_device",)}
    )
    a, b = generate_recipients(first), generate_recipients(changed)
    assert a.events == b.events
    assert a.observations == b.observations
    assert a.case_plans == b.case_plans


def test_dense_cases_reserve_targets_before_preparation_and_never_read_future_admissions():
    config = RecipientGeneratorConfig(n=30, clients=6, active_slots=1, capacity_cases=1, reserve_accounts=16)
    world = _initial_world(config)
    plans = []
    for index, plan in enumerate(_episode_plans(config, world)):
        first = config.start_at + timedelta(days=1, seconds=index * 2)
        payments = tuple(
            p.model_copy(update={"occurred_at": first + timedelta(seconds=j / 10)})
            for j, p in enumerate(plan.public.payments)
        )
        public = plan.public.model_copy(update={"payments": payments, "actions": ()})
        plans.append(plan.model_copy(update={"public": public, "actor_control": "attacker"}))
    dataset = plan_recipient_cases(config, world, plans)
    by_case = {str(p.public.case_id): p.public for p in dataset.case_plans}
    retired_before_existing_payments = 0
    for trace in dataset.recipient_traces:
        plan = by_case[trace["case_id"]]
        allocation = trace["allocation"]
        assert datetime.fromisoformat(allocation["activated_at"]) <= min(a.occurred_at for a in plan.actions)
        assert datetime.fromisoformat(allocation["planning_at"]) == min(
            p.occurred_at for p in plan.payments
        ) - timedelta(seconds=900)
        assert datetime.fromisoformat(allocation["reservation_last_payment_at"]) == max(
            p.occurred_at for p in plan.payments
        )
        retirement = allocation["retirement"]
        if retirement:
            retired_at = datetime.fromisoformat(retirement["retired_at"])
            retired_before_existing_payments += any(
                str(event.target_account_id) == retirement["account_id"] and event.occurred_at > retired_at
                for event in dataset.events
            )
    assert len(dataset.events) == 30
    assert retired_before_existing_payments > 0


def test_reservation_renews_when_old_ttl_cannot_cover_last_payment():
    config = RecipientGeneratorConfig(n=30, clients=6, active_slots=1, capacity_cases=100, reserve_accounts=3)
    pool = RecipientPool(config, _initial_world(config))
    operator = next(iter(pool.operators))
    old, trace = pool.allocate(operator, config.start_at + timedelta(days=1))
    expiry = datetime.fromisoformat(trace["expires_at"])
    planning = expiry - timedelta(minutes=10)
    new, renewed = pool.allocate(operator, planning, last_payment_at=expiry + timedelta(minutes=5))
    assert new != old
    assert renewed["retirement"]["reason"] == "ttl"
    assert datetime.fromisoformat(renewed["retirement"]["retired_at"]) == planning
    assert datetime.fromisoformat(renewed["expires_at"]) > expiry + timedelta(minutes=5)
