from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from safeflow.generator import GeneratorConfig, generate
from safeflow.replay import validate_replay


@pytest.mark.parametrize(
    "field,value",
    [
        ("fraud_ratio", "NaN"),
        ("fraud_ratio", "1.01"),
        ("label_noise_ratio", "-0.1"),
        ("signal_missing_ratio", "Infinity"),
        ("n", 0),
        ("clients", 1),
        ("duration_days", 0),
    ],
)
def test_configuration_rejects_impossible_or_nonfinite_inputs(field, value):
    with pytest.raises(ValueError):
        GeneratorConfig(**{field: value})


def test_exact_deterministic_truth_rows_and_real_multioperation_episodes():
    dataset = generate(GeneratorConfig(n=101, fraud_ratio="0.05"))
    repeated = generate(GeneratorConfig(n=101, fraud_ratio="0.05"))
    assert dataset == repeated
    assert len(dataset.events) == len(dataset.truth) == 101
    fraud = [row for row in dataset.truth if row.is_fraud]
    assert len(fraud) == 5
    assert {row.scenario for row in fraud} == {"ato", "social_engineering"}
    assert len({row.episode_id for row in fraud}) < len(fraud)
    assert len({event.event_id for event in dataset.events}) == 101
    assert [event.event_seq for event in dataset.events] == list(range(1, 102))


def test_replay_transfers_exact_integer_money_and_conserves_total():
    dataset = generate(GeneratorConfig(n=2, fraud_ratio="0"))
    event = dataset.events[0]
    initial = {account["account_id"]: account["initial_balance_minor"] for account in dataset.world["accounts"]}
    result = validate_replay([event], dataset.world)
    assert (
        result["final_balances"][str(event.source_account_id)]
        == initial[str(event.source_account_id)] - event.money.minor
    )
    assert (
        result["final_balances"][str(event.target_account_id)]
        == initial[str(event.target_account_id)] + event.money.minor
    )
    assert result["initial_total_minor"] == result["final_total_minor"] == 600_000_000_000
    assert result["semantics"] == "sequential_all_allow"


@pytest.mark.parametrize("damage", ["overdraft", "duplicate", "order", "owner", "currency", "missing", "balance_type"])
def test_replay_rejects_invalid_financial_streams(damage):
    dataset = generate(GeneratorConfig(n=10, fraud_ratio="0"))
    world, events = deepcopy(dataset.world), list(dataset.events)
    first = events[0]
    if damage == "overdraft":
        for account in world["accounts"]:
            account["initial_balance_minor"] = 0
    elif damage == "duplicate":
        events.append(first)
    elif damage == "order":
        events = events[::-1]
    elif damage == "owner":
        events[0] = first.model_copy(update={"transfer_kind": "own" if first.transfer_kind == "peer" else "peer"})
    elif damage == "currency":
        world["accounts"][0]["currency"] = "USD"
    elif damage == "missing":
        world["accounts"] = [a for a in world["accounts"] if a["account_id"] != str(first.source_account_id)]
    else:
        world["accounts"][0]["initial_balance_minor"] = 0.5
    with pytest.raises(ValueError):
        validate_replay(events, world)


def test_corruption_is_separate_from_truth_world_and_clean_behavior():
    clean = generate(GeneratorConfig(n=200))
    noisy = generate(GeneratorConfig(n=200, label_noise_ratio="1", signal_noise_ratio="1"))
    missing = generate(GeneratorConfig(n=200, label_missing_ratio="1", signal_missing_ratio="1"))
    assert clean.world == noisy.world == missing.world
    assert clean.clean_events == noisy.clean_events == missing.clean_events
    assert clean.mechanism_traces == noisy.mechanism_traces == missing.mechanism_traces
    for original, flipped, absent in zip(clean.truth, noisy.truth, missing.truth, strict=True):
        assert original.is_fraud == flipped.is_fraud == absent.is_fraud
        assert flipped.observed_label is not original.is_fraud
        assert absent.observed_label is None
    for original, flipped, absent in zip(clean.events, noisy.events, missing.events, strict=True):
        assert flipped.device_changed is not original.device_changed
        assert flipped.recipient_new is not original.recipient_new
        assert absent.device_changed is absent.recipient_new is None
    assert len(noisy.observation_changes) == 600


def test_insufficient_initial_funding_is_rejected_without_repair():
    with pytest.raises(ValueError, match="insufficient balance"):
        generate(GeneratorConfig(n=100, initial_balance_minor=1))


def test_reported_night_lookalikes_are_actually_night_and_signals_derive_from_history():
    dataset = generate(GeneratorConfig())
    clients = {c["client_id"]: set(c["known_devices"]) for c in dataset.world["clients"]}
    recipients = {key: set(value) for key, value in dataset.world["known_recipients"].items()}
    kinds = set()
    for event, truth, trace in zip(dataset.clean_events, dataset.truth, dataset.mechanism_traces, strict=True):
        source, target = str(event.source_account_id), str(event.target_account_id)
        known = clients[trace["client_id"]]
        assert event.device_changed == (trace["device_id"] not in known)
        assert event.recipient_new == (target not in recipients[source])
        known.add(trace["device_id"])
        recipients[source].add(target)
        if not truth.is_fraud:
            kinds.add(truth.legitimate_kind)
            if truth.legitimate_kind == "night":
                hour = (event.occurred_at + timedelta(minutes=180)).hour
                assert hour < 6 or hour >= 22
    assert kinds >= {"changed_phone", "new_recipient", "large_transfer", "burst", "night"}


@pytest.mark.parametrize("seed", [42, 43, 44])
def test_default_scenarios_overlap_and_full_replay_is_valid(seed):
    dataset = generate(GeneratorConfig(seed=seed))
    assert validate_replay(dataset.events, dataset.world)["events_checked"] == 3000
    for signal in ("recipient_new", "device_changed"):
        for label in (False, True):
            assert {
                getattr(event, signal)
                for event, truth in zip(dataset.events, dataset.truth, strict=True)
                if truth.is_fraud == label
            } == {False, True}
    for scenario in ("ato", "social_engineering"):
        assert any(
            not event.device_changed
            for event, truth in zip(dataset.events, dataset.truth, strict=True)
            if truth.scenario == scenario
        )
    legit = [
        event.money.minor for event, truth in zip(dataset.events, dataset.truth, strict=True) if not truth.is_fraud
    ]
    fraud = [event.money.minor for event, truth in zip(dataset.events, dataset.truth, strict=True) if truth.is_fraud]
    assert min(legit) < max(fraud) and min(fraud) < max(legit)


def test_30000_event_dense_replay_keeps_final_order_and_exact_counts():
    dataset = generate(GeneratorConfig(n=30000, duration_days=1))
    assert sum(row.is_fraud for row in dataset.truth) == 1500
    assert validate_replay(dataset.events, dataset.world)["events_checked"] == 30000


def test_lookalike_reporting_names_describe_the_actual_clean_observation():
    dataset = generate(GeneratorConfig())
    previous = {}
    profiles = {"routine": 20_000, "active": 70_000, "high_value": 200_000}
    clients = {c["client_id"]: c for c in dataset.world["clients"]}
    for event, truth, trace in zip(dataset.clean_events, dataset.truth, dataset.mechanism_traces, strict=True):
        kind = truth.legitimate_kind
        if kind == "changed_phone":
            assert event.device_changed is True
        if kind == "new_recipient":
            assert event.recipient_new is True
        if kind == "large_transfer":
            assert event.money.minor >= 3 * profiles[clients[trace["client_id"]]["profile"]]
        if kind == "burst":
            assert event.source_account_id in previous
            assert (event.occurred_at - previous[event.source_account_id]).total_seconds() <= 8
        previous[event.source_account_id] = event.occurred_at


@pytest.mark.parametrize("start_at", [0, 1767225600, "1767225600", "2026-01-01", "2026-01-01T00:00:00"])
def test_generator_start_requires_explicit_timestamp_with_timezone(start_at):
    with pytest.raises(ValueError):
        GeneratorConfig(start_at=start_at)


@pytest.mark.parametrize("start_at", [datetime(2026, 1, 1, tzinfo=UTC), "2026-01-01T03:00:00+03:00"])
def test_generator_start_preserves_aware_datetime_and_normalizes_rfc3339(start_at):
    assert GeneratorConfig(start_at=start_at).start_at == datetime(2026, 1, 1, tzinfo=UTC)
