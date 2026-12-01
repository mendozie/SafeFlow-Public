from datetime import timedelta

import pytest

from safeflow.access_generator import AccessGeneratorConfig, execute_access_plans, generate_access, truth_for_plans
from safeflow.replay import validate_replay


def test_access_world_has_exact_attempt_and_fraud_counts_and_all_case_memberships():
    dataset = generate_access(AccessGeneratorConfig(n=101, seed=771, fraud_ratio="0.05"))
    assert len(dataset.events) == len(dataset.truth) == 101
    assert sum(row.is_fraud for row in dataset.truth) == 5
    assert set(dataset.event_case_ids) == {str(event.event_id) for event in dataset.events}
    assert all(str(plan.public.case_id) in dataset.event_case_ids.values() for plan in dataset.case_plans)
    assert validate_replay(dataset.events, dataset.world)["events_checked"] == 101


def test_recovery_workflow_executes_timed_actions_without_erasing_first_attempt_novelty():
    dataset = generate_access(
        AccessGeneratorConfig(n=101, seed=771, overlap_routes=("recovery",), route_mode="overlap")
    )
    assert {row.kind for row in dataset.observations} == {
        "login",
        "account_recovery",
        "device_registration",
        "beneficiary_registration",
    }
    first_attempt = {}
    for event in dataset.events:
        first_attempt.setdefault(dataset.event_case_ids[str(event.event_id)], event)
    for plan in dataset.case_plans:
        assert plan.public.route == "recovery"
        assert first_attempt[str(plan.public.case_id)].device_changed is True
        first = first_attempt[str(plan.public.case_id)]
        device_logs = [row for row in dataset.observations if row.subject_id == plan.public.device_id]
        assert len(device_logs) == 1
        assert (first.occurred_at - device_logs[0].occurred_at).total_seconds() == 600
    assert all(row.occurred_at == row.recorded_at for row in dataset.observations)


def test_availability_changes_only_observed_journal_not_latent_actions_or_payments():
    common = dict(n=101, seed=772)
    complete = generate_access(AccessGeneratorConfig(**common))
    absent = generate_access(AccessGeneratorConfig(**common, availability="none"))
    delayed = generate_access(AccessGeneratorConfig(**common, availability="delayed", recording_delay_seconds=3600))
    assert absent.observations == []
    for other in (absent, delayed):
        assert other.events == complete.events
        assert other.truth == complete.truth
        assert other.case_plans == complete.case_plans
        assert other.clean_observations == complete.clean_observations
        assert other.world == complete.world
        assert other.event_case_ids == complete.event_case_ids
    assert len(delayed.observations) == len(complete.observations)
    for left, right in zip(complete.observations, delayed.observations, strict=True):
        assert left.observation_id == right.observation_id
        assert left.occurred_at == right.occurred_at
        assert right.recorded_at - left.recorded_at == timedelta(seconds=3600)


def test_counterfactual_hidden_intentions_do_not_change_executor_observations():
    dataset = generate_access(AccessGeneratorConfig(n=31, seed=773, fraud_ratio="0", route_mode="overlap"))
    counterfeit = [plan.model_copy(update={"actor_control": "attacker"}) for plan in dataset.case_plans]
    execution = execute_access_plans(dataset.world, [plan.public for plan in counterfeit])
    assert execution.events == dataset.events
    assert execution.observations == dataset.observations
    assert all(target.is_fraud for target in truth_for_plans(execution, counterfeit))
    assert not any(target.is_fraud for target in dataset.truth)


def test_action_execution_sorts_all_cases_before_beneficiary_registry_updates():
    dataset = generate_access(AccessGeneratorConfig(n=31, seed=774, overlap_routes=("recovery",), route_mode="overlap"))
    original = next(
        plan.public
        for plan in dataset.case_plans
        if any(
            event.source_account_id == plan.public.source_account_id and event.recipient_new for event in dataset.events
        )
    )
    from uuid import UUID, uuid5

    future_id = UUID(int=123)
    later = original.model_copy(
        update={
            "case_id": future_id,
            "payments": tuple(
                payment.model_copy(
                    update={
                        "event_id": uuid5(future_id, str(payment.event_id)),
                        "occurred_at": payment.occurred_at + timedelta(seconds=100),
                    }
                )
                for payment in original.payments
            ),
            "actions": tuple(
                action.model_copy(
                    update={
                        "observation_id": uuid5(future_id, action.kind),
                        "occurred_at": action.occurred_at + timedelta(seconds=100),
                    }
                )
                for action in original.actions
            ),
        }
    )
    execution = execute_access_plans(dataset.world, [later, original])
    registrations = [
        row
        for row in execution.observations
        if row.kind == "beneficiary_registration" and row.source_account_id == original.source_account_id
    ]
    assert len(registrations) == 1
    assert registrations[0].observation_id == next(
        action.observation_id for action in original.actions if action.kind == "beneficiary_registration"
    )
    assert execution.events[0].event_id == original.payments[0].event_id


def test_executor_rejects_duplicate_case_ids_instead_of_silently_merging_cases():
    import pytest

    dataset = generate_access(AccessGeneratorConfig(n=31, seed=775))
    left, right = [plan.public for plan in dataset.case_plans[:2]]
    right = right.model_copy(update={"case_id": left.case_id})
    with pytest.raises(ValueError, match="case"):
        execute_access_plans(dataset.world, [left, right])


@pytest.mark.parametrize("timestamp", [1767268500, "2026-01-01", "2026-01-01T12:00:00"])
def test_payment_plan_rejects_implicit_or_numeric_time_even_after_model_copy(timestamp):
    dataset = generate_access(AccessGeneratorConfig(n=1, seed=776))
    plan = dataset.case_plans[0].public
    payment = plan.payments[0].model_copy(update={"occurred_at": timestamp})
    with pytest.raises(ValueError):
        execute_access_plans(dataset.world, [plan.model_copy(update={"payments": (payment,)})])


@pytest.mark.parametrize(
    "damage", ["empty", "duplicate_action", "unknown_account", "future_action", "missing_device_subject"]
)
def test_executor_rejects_invalid_public_workflow_before_execution(damage):
    from uuid import UUID

    dataset = generate_access(AccessGeneratorConfig(n=4, seed=777, route_mode="overlap", overlap_routes=("recovery",)))
    plan = dataset.case_plans[0].public
    if damage == "empty":
        plan = plan.model_copy(update={"payments": ()})
    elif damage == "duplicate_action":
        plan = plan.model_copy(update={"actions": (*plan.actions, plan.actions[0])})
    elif damage == "unknown_account":
        plan = plan.model_copy(update={"source_account_id": UUID(int=99)})
    elif damage == "future_action":
        action = plan.actions[0].model_copy(update={"occurred_at": plan.payments[0].occurred_at})
        plan = plan.model_copy(update={"actions": (action, *plan.actions[1:])})
    else:
        plan = plan.model_copy(
            update={
                "actions": tuple(
                    action.model_copy(update={"subject_id": None}) if action.kind == "device_registration" else action
                    for action in plan.actions
                )
            }
        )
    with pytest.raises(ValueError):
        execute_access_plans(dataset.world, [plan])


def test_overlap_entire_public_stream_is_independent_of_hidden_fraud_assignment():
    outputs = [
        generate_access(AccessGeneratorConfig(n=101, seed=778, fraud_ratio=ratio, route_mode="overlap"))
        for ratio in ("0", "0.05", "0.6", "1")
    ]
    reference = outputs[0]
    for dataset in outputs[1:]:
        assert dataset.events == reference.events
        assert dataset.observations == reference.observations
        assert [plan.public for plan in dataset.case_plans] == [plan.public for plan in reference.case_plans]
    assert [sum(target.is_fraud for target in dataset.truth) for dataset in outputs] == [0, 5, 61, 101]


def test_both_classes_pay_other_clients_and_share_declared_profile_amount_ranges():
    dataset = generate_access(AccessGeneratorConfig(n=301, seed=779))
    accounts = {row["account_id"]: row for row in dataset.world["accounts"]}
    clients = {row["client_id"]: row for row in dataset.world["clients"]}
    lawful_large = 0
    for event, truth in zip(dataset.events, dataset.truth, strict=True):
        source, target = accounts[str(event.source_account_id)], accounts[str(event.target_account_id)]
        assert source["client_id"] != target["client_id"]
        assert event.transfer_kind == "peer"
        typical = clients[source["client_id"]]["typical_amount_minor"]
        assert typical // 5 <= event.money.minor <= typical * 8
        lawful_large += not truth.is_fraud and event.money.minor >= 3 * typical
    assert lawful_large > 0


def test_label_and_signal_corruptions_preserve_truth_actions_and_clean_control():
    common = dict(n=101, seed=780)
    clean = generate_access(AccessGeneratorConfig(**common))
    corrupted = generate_access(AccessGeneratorConfig(**common, label_noise_ratio="1", signal_missing_ratio="1"))
    assert all(target.observed_label is not target.is_fraud for target in corrupted.truth)
    assert all(event.recipient_new is event.device_changed is None for event in corrupted.events)
    assert corrupted.clean_events == clean.events
    assert corrupted.case_plans == clean.case_plans
    assert corrupted.observations == clean.observations
    assert [(t.is_fraud, t.scenario, t.episode_id) for t in corrupted.truth] == [
        (t.is_fraud, t.scenario, t.episode_id) for t in clean.truth
    ]
    assert len(corrupted.observation_changes) == 303


def test_truth_derivation_revalidates_private_intention_instead_of_defaulting_to_legitimate():
    dataset = generate_access(AccessGeneratorConfig(n=7, seed=781))
    execution = execute_access_plans(dataset.world, [plan.public for plan in dataset.case_plans])
    malformed = [plan.model_copy(update={"actor_control": "invalid-controller"}) for plan in dataset.case_plans]
    with pytest.raises(ValueError):
        truth_for_plans(execution, malformed)


@pytest.mark.parametrize(
    "n,ratio,count", [(1, "0", 0), (1, "1", 1), (2, "0.5", 1), (3, "1", 3), (4, "0.5", 2), (5, "0.2", 1), (7, "0.5", 4)]
)
def test_tiny_worlds_preserve_exact_rounded_row_quotas(n, ratio, count):
    dataset = generate_access(AccessGeneratorConfig(n=n, seed=782, fraud_ratio=ratio))
    assert len(dataset.events) == n
    assert sum(target.is_fraud for target in dataset.truth) == count


def test_preparations_and_payments_stay_inside_horizon_and_public_plans_roundtrip():
    from safeflow.access_generator import EpisodePlan, PublicAccessPlan

    config = AccessGeneratorConfig(n=101, seed=783, duration_days=2)
    dataset = generate_access(config)
    horizon = config.start_at + timedelta(days=config.duration_days)
    assert all(config.start_at <= row.occurred_at < horizon for row in dataset.clean_observations)
    assert all(
        config.start_at + timedelta(seconds=config.warmup_seconds) <= event.occurred_at < horizon
        for event in dataset.events
    )
    restored = [EpisodePlan.model_validate_json(plan.model_dump_json()) for plan in dataset.case_plans]
    assert restored == dataset.case_plans
    assert set(PublicAccessPlan.model_fields).isdisjoint(
        {"is_fraud", "observed_label", "actor_control", "owner_intent", "scenario"}
    )
    execution = execute_access_plans(dataset.world, [plan.public for plan in restored])
    assert execution.events == dataset.events
    assert execution.observations == dataset.observations


def test_access_generation_does_not_change_v2_control_or_its_randomness():
    from safeflow.generator import GeneratorConfig, generate

    old_config = GeneratorConfig(n=101, seed=784)
    before = generate(old_config)
    generate_access(AccessGeneratorConfig(n=101, seed=784))
    after = generate(old_config)
    assert before == after


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_days": 1},
        {"warmup_seconds": 10},
        {"lawful_routes": ()},
        {"login_lead_seconds": 700},
        {"recording_delay_seconds": -1},
    ],
)
def test_invalid_workflow_configuration_is_rejected_before_any_generation(overrides):
    with pytest.raises(ValueError):
        AccessGeneratorConfig(**overrides)


def test_copied_configuration_cannot_bypass_generation_boundary_validation():
    invalid = AccessGeneratorConfig(n=1).model_copy(update={"recording_delay_seconds": -1, "availability": "delayed"})
    with pytest.raises(ValueError):
        generate_access(invalid)


@pytest.mark.parametrize("damage", ["duplicate_case", "wrong_membership", "missing_event", "mismatched_payment"])
def test_truth_derivation_rejects_ambiguous_or_misaligned_private_plans(damage):
    from dataclasses import replace

    dataset = generate_access(AccessGeneratorConfig(n=31, seed=785))
    plans = dataset.case_plans
    execution = execute_access_plans(dataset.world, [plan.public for plan in plans])
    if damage == "duplicate_case":
        plans = [*plans, plans[0].model_copy(update={"actor_control": "attacker"})]
    elif damage == "wrong_membership":
        memberships = dict(execution.event_case_ids)
        memberships[str(execution.events[0].event_id)] = str(plans[1].public.case_id)
        execution = replace(execution, event_case_ids=memberships)
    elif damage == "missing_event":
        execution = replace(execution, events=execution.events[1:])
    else:
        events = list(execution.events)
        events[0] = events[0].model_copy(update={"money": {"amount_minor": "1"}})
        execution = replace(execution, events=events)
    with pytest.raises(ValueError):
        truth_for_plans(execution, plans)
