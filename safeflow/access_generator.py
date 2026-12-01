"""Versioned synthetic access workflows, separate from the unchanged v2 control."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid5

from pydantic import ConfigDict, Field, field_validator, model_validator

from safeflow.contracts import Boundary, Money, ObservedEvent, Truth, validate_timestamp_input
from safeflow.generator import GeneratorConfig, _count, _rng, _uuid
from safeflow.replay import validate_replay
from safeflow.telemetry import PrepaymentObservation

Route = Literal["existing_session", "fresh_login", "new_device", "recovery"]


class AccessGeneratorConfig(GeneratorConfig):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    generator_version: Literal["generator.v3"] = "generator.v3"
    duration_days: int = Field(default=30, strict=True, ge=2, le=3650)
    warmup_seconds: int = Field(default=86400, strict=True, ge=1)
    route_mode: Literal["illustrative", "overlap"] = "illustrative"
    availability: Literal["complete", "none", "delayed"] = "complete"
    recording_delay_seconds: int = Field(default=3600, strict=True, ge=0)
    lawful_routes: tuple[Route, ...] = ("existing_session", "fresh_login", "new_device", "recovery")
    ato_routes: tuple[Route, ...] = ("existing_session", "fresh_login", "new_device", "recovery")
    app_routes: tuple[Route, ...] = ("existing_session", "fresh_login")
    overlap_routes: tuple[Route, ...] = ("existing_session", "fresh_login", "new_device", "recovery")
    login_lead_seconds: int = Field(default=300, strict=True, ge=1)
    device_lead_seconds: int = Field(default=600, strict=True, ge=1)
    recovery_lead_seconds: int = Field(default=900, strict=True, ge=1)
    beneficiary_lead_seconds: int = Field(default=120, strict=True, ge=1)
    payment_gap_seconds: int = Field(default=8, strict=True, ge=1)
    payments_per_case: Literal[3] = 3

    @model_validator(mode="after")
    def coherent_workflow(self):
        if not all((self.lawful_routes, self.ato_routes, self.app_routes, self.overlap_routes)):
            raise ValueError("route rosters cannot be empty")
        if (
            not self.recovery_lead_seconds
            > self.device_lead_seconds
            > self.login_lead_seconds
            > self.beneficiary_lead_seconds
        ):
            raise ValueError("require recovery, device, login, beneficiary, payment in that temporal order")
        if not self.recovery_lead_seconds < self.warmup_seconds < self.duration_days * 86400:
            raise ValueError("warmup must fit all preparation actions inside the horizon")
        return self


class TimedPlanItem(Boundary):
    occurred_at: datetime

    @field_validator("occurred_at", mode="before")
    @classmethod
    def explicit_timestamp(cls, value):
        return validate_timestamp_input(value)

    @field_validator("occurred_at")
    @classmethod
    def utc_timestamp(cls, value: datetime):
        return value.astimezone(UTC)


class PlannedPayment(TimedPlanItem):
    event_id: UUID
    money: Money


class PlannedAccessAction(TimedPlanItem):
    observation_id: UUID
    kind: Literal["login", "account_recovery", "device_registration", "beneficiary_registration"]
    subject_id: UUID | None = None


class PublicAccessPlan(Boundary):
    """Executable mechanics only; identifiers never become numerical model inputs."""

    case_id: UUID
    source_account_id: UUID
    target_account_id: UUID
    device_id: UUID
    route: Route
    payments: tuple[PlannedPayment, ...] = Field(min_length=1)
    actions: tuple[PlannedAccessAction, ...] = ()

    @model_validator(mode="after")
    def coherent_actions(self):
        if self.source_account_id == self.target_account_id:
            raise ValueError("source and target must differ")
        first = min(payment.occurred_at for payment in self.payments)
        for action in self.actions:
            if action.occurred_at >= first:
                raise ValueError("preparation must strictly precede the first payment")
            if action.kind == "device_registration" and action.subject_id != self.device_id:
                raise ValueError("device registration requires the planned device subject")
            if action.kind == "beneficiary_registration" and action.subject_id != self.target_account_id:
                raise ValueError("beneficiary registration requires the planned target subject")
        if len({action.observation_id for action in self.actions}) != len(self.actions):
            raise ValueError("duplicate action observation_id")
        return self


class EpisodePlan(Boundary):
    """Private synthetic intention, created before any truth rows."""

    public: PublicAccessPlan
    actor_control: Literal["owner", "attacker"]
    owner_intent: Literal["genuine", "manipulated"]


@dataclass
class AccessExecution:
    events: list[ObservedEvent]
    observations: list[PrepaymentObservation]
    event_case_ids: dict[str, str]
    mechanism_traces: list[dict]


@dataclass
class AccessDataset:
    events: list[ObservedEvent]
    truth: list[Truth]
    world: dict
    clean_events: list[ObservedEvent]
    observations: list[PrepaymentObservation]
    clean_observations: list[PrepaymentObservation]
    case_plans: list[EpisodePlan]
    event_case_ids: dict[str, str]
    mechanism_traces: list[dict]
    observation_changes: list[dict] = field(default_factory=list)


def _initial_world(config):
    rng, ids = _rng(config.seed, "access:world"), _rng(config.seed, "access:ids")
    clients, accounts = [], []
    for index in range(config.clients):
        client_id = str(_uuid(rng))
        clients.append(
            {
                "client_id": client_id,
                "known_devices": [str(_uuid(rng))],
                "profile": ("routine", "active", "high_value")[index % 3],
                "typical_amount_minor": (20000, 70000, 200000)[index % 3],
            }
        )
        for _ in range(2):
            accounts.append(
                {
                    "account_id": str(_uuid(rng)),
                    "client_id": client_id,
                    "currency": "RUB",
                    "initial_balance_minor": config.initial_balance_minor,
                }
            )
    initial_observations = [
        PrepaymentObservation(
            observation_id=uuid5(UUID(a["account_id"]), "initial-login"),
            source_account_id=a["account_id"],
            kind="login",
            origin="authentication",
            occurred_at=config.start_at,
            recorded_at=config.start_at,
        ).model_dump(mode="json")
        for a in accounts
    ]
    return {
        "world_version": "world.v2",
        "generator_version": "generator.v3",
        "stream_id": str(_uuid(ids)),
        "clients": clients,
        "accounts": accounts,
        "start_at": config.start_at.isoformat(),
        "duration_days": config.duration_days,
        "timezone_offset_minutes": config.timezone_offset_minutes,
        "known_recipients": {
            a["account_id"]: [accounts[(i + 2) % len(accounts)]["account_id"]] for i, a in enumerate(accounts)
        },
        "assumptions": "Illustrative synthetic route rosters and timings; not empirical fraud frequencies.",
        "replay_semantics": "sequential_all_allow",
        "signal_semantics": "Novelty uses initial and prior payment-attempt recipients/devices, not registration.",
        "initial_observations": initial_observations,
        "session_semantics": "Explicit initial owner sessions at warmup start; no expiry or failed-login model.",
        "case_size_semantics": "Three attempts per public case plus 2..4 singleton residual cases, independent of labels.",
        "amount_semantics": "Shared discrete uniform [typical/5, typical*8] minor units for every intention; includes lawful large transfers.",
        "target_semantics": "Peer-only scenario: choose another client, then an account, identically for all intentions.",
    }


def _episode_plans(config, world):
    latent, mechanics, ids = (_rng(config.seed, name) for name in ("access:intent", "access:mechanics", "access:plans"))
    # Reserve enough singleton cases to represent every exact row-level quota.
    # Both case sizes and their temporal positions are independent of intentions.
    singles = config.n if config.n < 3 else 2 + (config.n - 2) % config.payments_per_case
    sizes = [1] * singles + [config.payments_per_case] * ((config.n - singles) // config.payments_per_case)
    mechanics.shuffle(sizes)
    fraud_count = _count(config.n, config.fraud_ratio)
    triples = [index for index, size in enumerate(sizes) if size == config.payments_per_case]
    single_indices = [index for index, size in enumerate(sizes) if size == 1]
    triple_count = min(len(triples), fraud_count // config.payments_per_case)
    fraudulent = set(latent.sample(triples, triple_count)) | set(
        latent.sample(single_indices, fraud_count - triple_count * config.payments_per_case)
    )
    attack_cases = sorted(fraudulent)
    latent.shuffle(attack_cases)
    ato_cases = set(attack_cases[::2])
    blocks = [
        (
            size,
            "attacker" if index in ato_cases else "owner",
            "manipulated" if index in fraudulent and index not in ato_cases else "genuine",
        )
        for index, size in enumerate(sizes)
    ]
    horizon = config.duration_days * 86400 - config.warmup_seconds
    plans = []
    route_counters = {"lawful": 0, "ato": 0, "app": 0}
    for index, (size, controller, intent) in enumerate(blocks):
        source_index = mechanics.randrange(len(world["accounts"]))
        target_client = (source_index // 2 + mechanics.randrange(1, config.clients)) % config.clients
        target_index = target_client * 2 + mechanics.randrange(2)
        source, target = world["accounts"][source_index], world["accounts"][target_index]
        typical = world["clients"][source_index // 2]["typical_amount_minor"]
        first = config.start_at + timedelta(seconds=config.warmup_seconds + index * horizon / len(blocks))
        gap = min(config.payment_gap_seconds, horizon / len(blocks) / (size + 1))
        payments = tuple(
            PlannedPayment(
                event_id=_uuid(ids),
                occurred_at=first + timedelta(seconds=position * gap),
                money=Money(amount_minor=str(mechanics.randint(typical // 5, typical * 8))),
            )
            for position in range(size)
        )
        case_id, new_device = _uuid(ids), _uuid(ids)
        category = "ato" if controller == "attacker" else "app" if intent == "manipulated" else "lawful"
        if config.route_mode == "overlap":
            route = config.overlap_routes[index % len(config.overlap_routes)]
        else:
            roster = getattr(config, f"{category}_routes")
            route = roster[route_counters[category] % len(roster)]
            route_counters[category] += 1
        device = (
            new_device
            if route in ("new_device", "recovery")
            else UUID(world["clients"][source_index // 2]["known_devices"][0])
        )
        action_specs = [("beneficiary_registration", config.beneficiary_lead_seconds, UUID(target["account_id"]))]
        if route != "existing_session":
            action_specs.append(("login", config.login_lead_seconds, None))
        if route in ("new_device", "recovery"):
            action_specs.append(("device_registration", config.device_lead_seconds, device))
        if route == "recovery":
            action_specs.append(("account_recovery", config.recovery_lead_seconds, None))
        actions = tuple(
            PlannedAccessAction(
                observation_id=uuid5(case_id, kind),
                kind=kind,
                occurred_at=first - timedelta(seconds=lead),
                subject_id=subject,
            )
            for kind, lead, subject in action_specs
        )
        public = PublicAccessPlan(
            case_id=case_id,
            source_account_id=source["account_id"],
            target_account_id=target["account_id"],
            device_id=device,
            route=route,
            payments=payments,
            actions=actions,
        )
        plans.append(EpisodePlan(public=public, actor_control=controller, owner_intent=intent))
    return plans


def execute_access_plans(world: dict, plans: list[PublicAccessPlan]) -> AccessExecution:
    """Execute mechanics without receiving the private actor, intention, or truth."""
    plans = [PublicAccessPlan.model_validate(plan) for plan in plans]
    if len({plan.case_id for plan in plans}) != len(plans):
        raise ValueError("duplicate case_id")
    validate_replay([], world)
    accounts = {a["account_id"]: a for a in world["accounts"]}
    payment_ids = [payment.event_id for plan in plans for payment in plan.payments]
    if len(set(payment_ids)) != len(payment_ids):
        raise ValueError("duplicate payment event_id")
    if any(
        str(plan.source_account_id) not in accounts or str(plan.target_account_id) not in accounts for plan in plans
    ):
        raise ValueError("plan references unknown account")
    devices = {c["client_id"]: set(c["known_devices"]) for c in world["clients"]}
    recipients = {key: set(values) for key, values in world["known_recipients"].items()}
    registered_devices = {key: set(values) for key, values in devices.items()}
    registered_recipients = {key: set(values) for key, values in recipients.items()}
    observations = [PrepaymentObservation.model_validate(row) for row in world["initial_observations"]]
    observation_ids = [row.observation_id for row in observations] + [
        action.observation_id for plan in plans for action in plan.actions
    ]
    if len(set(observation_ids)) != len(observation_ids):
        raise ValueError("duplicate action or initial observation_id")
    events, cases, traces = [], {}, []
    pending = [
        (payment.occurred_at, 1, i, j, plan, payment)
        for i, plan in enumerate(plans)
        for j, payment in enumerate(plan.payments)
    ]
    pending.extend(
        (action.occurred_at, 0, i, j, plan, action)
        for i, plan in enumerate(plans)
        for j, action in enumerate(plan.actions)
    )
    pending.sort(key=lambda value: value[:4])
    for _, action_type, _, _, plan, item in pending:
        source, target = str(plan.source_account_id), str(plan.target_account_id)
        client = accounts[source]["client_id"]
        if action_type == 0:
            action = item
            if action.kind == "device_registration":
                if str(action.subject_id) in registered_devices[client]:
                    continue
                registered_devices[client].add(str(action.subject_id))
            if action.kind == "beneficiary_registration":
                if str(action.subject_id) in registered_recipients[source]:
                    continue
                registered_recipients[source].add(str(action.subject_id))
            origin = {
                "login": "authentication",
                "account_recovery": "authentication",
                "device_registration": "device_registry",
                "beneficiary_registration": "beneficiary_registry",
            }[action.kind]
            observations.append(
                PrepaymentObservation(
                    observation_id=action.observation_id,
                    source_account_id=source,
                    kind=action.kind,
                    origin=origin,
                    occurred_at=action.occurred_at,
                    recorded_at=action.occurred_at,
                    subject_id=action.subject_id,
                )
            )
            continue
        payment = item
        event = ObservedEvent(
            stream_id=world["stream_id"],
            event_id=payment.event_id,
            event_seq=len(events) + 1,
            occurred_at=payment.occurred_at,
            source_account_id=source,
            target_account_id=target,
            money=payment.money,
            transfer_kind="own" if client == accounts[target]["client_id"] else "peer",
            device_changed=str(plan.device_id) not in devices[client],
            recipient_new=target not in recipients[source],
        )
        events.append(event)
        cases[str(event.event_id)] = str(plan.case_id)
        traces.append({"event_id": str(event.event_id), "case_id": str(plan.case_id), "route": plan.route})
        devices[client].add(str(plan.device_id))
        recipients[source].add(target)
    validate_replay(events, world)
    observations.sort(key=lambda row: (row.occurred_at, str(row.observation_id)))
    return AccessExecution(events, observations, cases, traces)


def truth_for_plans(execution: AccessExecution, plans: list[EpisodePlan]) -> list[Truth]:
    plans = [EpisodePlan.model_validate(plan) for plan in plans]
    private = {str(plan.public.case_id): plan for plan in plans}
    if len(private) != len(plans):
        raise ValueError("duplicate private case_id")
    planned = {}
    expected_memberships = {}
    for plan in plans:
        for payment in plan.public.payments:
            eid = str(payment.event_id)
            if eid in planned:
                raise ValueError("duplicate private payment event_id")
            planned[eid] = (plan.public, payment)
            expected_memberships[eid] = str(plan.public.case_id)
    events = [ObservedEvent.model_validate(event) for event in execution.events]
    event_ids = [str(event.event_id) for event in events]
    if (
        len(set(event_ids)) != len(event_ids)
        or set(event_ids) != set(planned)
        or execution.event_case_ids != expected_memberships
    ):
        raise ValueError("execution and private plan case/event membership must align exactly")
    for event in events:
        public, payment = planned[str(event.event_id)]
        if (
            event.source_account_id != public.source_account_id
            or event.target_account_id != public.target_account_id
            or event.occurred_at != payment.occurred_at
            or event.money != payment.money
        ):
            raise ValueError("executed payment differs from the labelled public plan")
    truth = []
    for event in events:
        plan = private[execution.event_case_ids[str(event.event_id)]]
        scenario = (
            "ato"
            if plan.actor_control == "attacker"
            else "social_engineering"
            if plan.owner_intent == "manipulated"
            else "legitimate"
        )
        fraud = scenario != "legitimate"
        truth.append(
            Truth(
                event_id=event.event_id,
                is_fraud=fraud,
                scenario=scenario,
                episode_id=plan.public.case_id if fraud else None,
                observed_label=fraud,
                legitimate_kind=None if fraud else plan.public.route,
            )
        )
    return truth


def generate_access(config: AccessGeneratorConfig):
    config = AccessGeneratorConfig.model_validate(config)
    world = _initial_world(config)
    plans = _episode_plans(config, world)
    execution = execute_access_plans(world, [plan.public for plan in plans])
    truth = truth_for_plans(execution, plans)
    observations = execution.observations
    if config.availability == "none":
        observations = []
    elif config.availability == "delayed":
        observations = [
            row.model_copy(update={"recorded_at": row.occurred_at + timedelta(seconds=config.recording_delay_seconds)})
            for row in observations
        ]
    events, changes = list(execution.events), []
    for layer, rows, fields, noise, missing in (
        ("labels", truth, ("observed_label",), config.label_noise_ratio, config.label_missing_ratio),
        (
            "signals",
            events,
            ("device_changed", "recipient_new"),
            config.signal_noise_ratio,
            config.signal_missing_ratio,
        ),
    ):
        cells = [(index, name) for index in range(config.n) for name in fields]
        for action, ratio in (("flip", noise), ("missing", missing)):
            for index, name in _rng(config.seed, f"access:{layer}:{action}").sample(cells, _count(len(cells), ratio)):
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
    return AccessDataset(
        events,
        truth,
        world,
        list(execution.events),
        observations,
        list(execution.observations),
        plans,
        execution.event_case_ids,
        execution.mechanism_traces,
        changes,
    )
