"""Reproducible synthetic world, behavior, truth and observation layers."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256
from random import Random
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from safeflow.contracts import Money, ObservedEvent, Truth, validate_timestamp_input
from safeflow.replay import validate_replay


class GeneratorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    n: int = Field(default=3000, strict=True, ge=1, le=1_000_000)
    seed: int = Field(default=42, strict=True, ge=0, le=2**63 - 1)
    fraud_ratio: str = "0.05"
    duration_days: int = Field(default=30, strict=True, ge=1, le=3650)
    clients: int = Field(default=30, strict=True, ge=2, le=10000)
    initial_balance_minor: int = Field(default=10_000_000_000, strict=True, ge=1, le=10**15)
    label_noise_ratio: str = "0"
    label_missing_ratio: str = "0"
    signal_noise_ratio: str = "0"
    signal_missing_ratio: str = "0"
    start_at: datetime = datetime(2026, 1, 1, tzinfo=UTC)
    timezone_offset_minutes: int = Field(default=180, strict=True, ge=-720, le=840)

    @field_validator(
        "fraud_ratio", "label_noise_ratio", "label_missing_ratio", "signal_noise_ratio", "signal_missing_ratio"
    )
    @classmethod
    def ratio(cls, value):
        try:
            ratio = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("ratio must be a decimal string") from exc
        if not ratio.is_finite() or not 0 <= ratio <= 1:
            raise ValueError("ratio must be finite and between 0 and 1")
        return value

    @field_validator("start_at", mode="before")
    @classmethod
    def timestamp_input(cls, value):
        return validate_timestamp_input(value)

    @field_validator("start_at")
    @classmethod
    def aware_start(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("start_at requires timezone")
        return value.astimezone(UTC)


@dataclass
class Dataset:
    events: list[ObservedEvent]
    truth: list[Truth]
    world: dict
    clean_events: list[ObservedEvent]
    observation_changes: list[dict] = field(default_factory=list)
    mechanism_traces: list[dict] = field(default_factory=list)


def _rng(seed: int, name: str) -> Random:
    return Random(int.from_bytes(sha256(f"{seed}:{name}".encode()).digest(), "big"))


def _uuid(rng: Random) -> UUID:
    return UUID(int=rng.getrandbits(128), version=4)


def _count(n: int, ratio: str) -> int:
    return int((n * Decimal(ratio)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def generate(config: GeneratorConfig, *, fraud_scenario: str = "mixed", ato_fraction: str | None = None) -> Dataset:
    """Generate clean behavior first; corruptions never feed back into the world."""
    if fraud_scenario not in ("mixed", "ato", "social_engineering"):
        raise ValueError("unknown fraud_scenario")
    if ato_fraction is not None:
        try:
            mixture = Decimal(ato_fraction)
        except (InvalidOperation, TypeError) as exc:
            raise ValueError("invalid ato_fraction") from exc
        if not mixture.is_finite() or not 0 <= mixture <= 1 or fraud_scenario != "mixed":
            raise ValueError("ato_fraction requires mixed and a finite fraction in [0, 1]")
    world_rng, behavior, ids = (_rng(config.seed, name) for name in ("world", "behavior", "ids"))
    stream_id = _uuid(ids)
    clients, accounts = [], []
    for index in range(config.clients):
        client_id = str(_uuid(world_rng))
        clients.append(
            {
                "client_id": client_id,
                "profile": ("routine", "active", "high_value")[index % 3],
                "typical_amount_minor": (20_000, 70_000, 200_000)[index % 3],
                "known_devices": [str(_uuid(world_rng))],
            }
        )
        for _ in range(2):
            accounts.append(
                {
                    "account_id": str(_uuid(world_rng)),
                    "client_id": client_id,
                    "currency": "RUB",
                    "initial_balance_minor": config.initial_balance_minor,
                }
            )
    # Initial familiar recipients are explicitly part of the synthetic fixture.
    initial_recipients = {
        account["account_id"]: [accounts[(i + 2) % len(accounts)]["account_id"]] for i, account in enumerate(accounts)
    }
    world = {
        "world_version": "world.v2",
        "stream_id": str(stream_id),
        "clients": clients,
        "accounts": accounts,
        "known_recipients": initial_recipients,
        "start_at": config.start_at.isoformat(),
        "duration_days": config.duration_days,
        "timezone_offset_minutes": config.timezone_offset_minutes,
        "signal_semantics": {
            "recipient_new": "target absent from source's initial/prior attempt recipients",
            "device_changed": "device absent from client's initial/prior observed devices",
        },
        "funding_semantics": "explicit initial balances; no subsequent funding",
        "funding_limitation": "synthetic generously funded control; not a realistic financial scale",
        "lookalike_reporting": "intent cohort intersected with actual clean trait; large means >=3x profile typical amount; burst means a prior block attempt within 8s",
        "replay_semantics": "sequential_all_allow",
    }
    # Fraud counts are rows, while blocks are causal episodes with a fixed actor.
    fraud_count = _count(config.n, config.fraud_ratio)
    blocks = []
    remaining = fraud_count if ato_fraction is None else 0
    scenario_index = 0
    while remaining:
        # Leave room for both mechanisms whenever there are at least two rows.
        size = min(behavior.randint(2, 5), remaining)
        if scenario_index == 0 and remaining > 1:
            size = min(size, remaining - 1)
        scenario = ("ato", "social_engineering")[scenario_index % 2] if fraud_scenario == "mixed" else fraud_scenario
        blocks.append((size, scenario, _uuid(ids), None))
        remaining -= size
        scenario_index += 1
    if ato_fraction is not None:
        ato_count = _count(fraud_count, ato_fraction)
        for scenario, remaining in (("ato", ato_count), ("social_engineering", fraud_count - ato_count)):
            while remaining:
                size = min(behavior.randint(2, 5), remaining)
                blocks.append((size, scenario, _uuid(ids), None))
                remaining -= size
    kinds = ("routine", "changed_phone", "new_recipient", "large_transfer", "burst")
    remaining = config.n - fraud_count
    kind_index = 0
    while remaining:
        size = min(behavior.randint(2, 5), remaining)
        blocks.append((size, "legitimate", None, kinds[kind_index % len(kinds)]))
        remaining -= size
        kind_index += 1
    behavior.shuffle(blocks)
    devices = {c["client_id"]: set(c["known_devices"]) for c in clients}
    recipients = {key: set(value) for key, value in initial_recipients.items()}
    events, truth, traces = [], [], []
    # Spread blocks over the requested horizon; within-block attempts form bursts.
    horizon = config.duration_days * 86400
    for block_index, (size, scenario, episode, kind) in enumerate(blocks):
        actor = behavior.randrange(config.clients)
        source_index = actor * 2 + behavior.randrange(2)
        source = accounts[source_index]
        client = clients[actor]
        peer_index = (actor + behavior.randrange(1, config.clients)) % config.clients
        target_index = peer_index * 2 + behavior.randrange(2)
        if scenario == "legitimate" and behavior.random() < 0.18:
            target_index = actor * 2 + (1 - source_index % 2)
        target = accounts[target_index]
        changed_chance = 0.65 if scenario == "ato" else 0.08
        if kind == "changed_phone":
            changed_chance = 0.85
        device = (
            str(_uuid(ids))
            if behavior.random() < changed_chance
            else behavior.choice(sorted(devices[client["client_id"]]))
        )
        block_seconds = block_index * horizon / len(blocks)
        for position in range(size):
            event_id = _uuid(ids)
            amount_base = (20_000, 70_000, 200_000)[actor % 3]
            multiplier = behavior.uniform(0.2, 8 if scenario != "legitimate" or kind == "large_transfer" else 5)
            amount = max(1, int(amount_base * multiplier))
            gap = min(8, horizon / len(blocks) / (size + 1))
            timestamp = config.start_at + timedelta(seconds=min(horizon - 0.000001, block_seconds + position * gap))
            local_hour = (timestamp + timedelta(minutes=config.timezone_offset_minutes)).hour
            new = target["account_id"] not in recipients[source["account_id"]]
            changed = device not in devices[client["client_id"]]
            # A block's intent is not evidence that every constituent operation
            # exhibits the trait: devices/recipients become familiar after use.
            reported_kind = kind
            if (
                (kind == "changed_phone" and not changed)
                or (kind == "new_recipient" and not new)
                or (kind == "large_transfer" and amount < 3 * amount_base)
                or (kind == "burst" and position == 0)
            ):
                reported_kind = "routine"
            if reported_kind == "routine" and (local_hour < 6 or local_hour >= 22):
                reported_kind = "night"
            event = ObservedEvent(
                stream_id=stream_id,
                event_id=event_id,
                event_seq=len(events) + 1,
                occurred_at=timestamp,
                source_account_id=source["account_id"],
                target_account_id=target["account_id"],
                money=Money(amount_minor=str(amount)),
                transfer_kind="own" if source["client_id"] == target["client_id"] else "peer",
                device_changed=changed,
                recipient_new=new,
            )
            events.append(event)
            truth.append(
                Truth(
                    event_id=event_id,
                    is_fraud=scenario != "legitimate",
                    scenario=scenario,
                    episode_id=episode,
                    observed_label=scenario != "legitimate",
                    legitimate_kind=reported_kind,
                )
            )
            traces.append(
                {
                    "event_id": str(event_id),
                    "client_id": client["client_id"],
                    "device_id": device,
                    "behavior_intent": kind,
                    "device_known_before": not changed,
                    "recipient_known_before": not new,
                    "mechanism": {
                        "ato": "account_access_by_attacker",
                        "social_engineering": "owner_induced_transfer",
                        "legitimate": "owner_intended_transfer",
                    }[scenario],
                    "episode_id": str(episode) if episode else None,
                }
            )
            devices[client["client_id"]].add(device)
            recipients[source["account_id"]].add(target["account_id"])
    validate_replay(events, world)
    clean_events = list(events)
    changes = []
    # Each corruption has a stable independent permutation. Missing wins over
    # flipping when both select the same cell, and the trace records both steps.
    for layer, fields, noise_ratio, missing_ratio in (
        ("labels", ("observed_label",), config.label_noise_ratio, config.label_missing_ratio),
        ("signals", ("device_changed", "recipient_new"), config.signal_noise_ratio, config.signal_missing_ratio),
    ):
        rows = truth if layer == "labels" else events
        cells = [(index, name) for index in range(config.n) for name in fields]
        for action, ratio in (("flip", noise_ratio), ("missing", missing_ratio)):
            selected = _rng(config.seed, f"{layer}:{action}").sample(cells, _count(len(cells), ratio))
            for index, name in selected:
                before = getattr(rows[index], name)
                after = not before if action == "flip" else None
                rows[index] = rows[index].model_copy(update={name: after})
                changes.append(
                    {
                        "event_id": str(rows[index].event_id),
                        "layer": layer,
                        "field": name,
                        "action": action,
                        "before": before,
                        "after": after,
                    }
                )
    return Dataset(
        events=events,
        truth=truth,
        world=world,
        clean_events=clean_events,
        mechanism_traces=traces,
        observation_changes=changes,
    )
