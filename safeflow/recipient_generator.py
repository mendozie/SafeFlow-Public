"""Versioned recipient infrastructure hypotheses with a separate private ledger."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, field_validator, model_validator

from safeflow.access_generator import (
    AccessDataset,
    AccessGeneratorConfig,
    EpisodePlan,
    PlannedAccessAction,
    PublicAccessPlan,
    _episode_plans,
    _initial_world,
    execute_access_plans,
    truth_for_plans,
)
from safeflow.generator import _rng, _uuid


class RecipientGeneratorConfig(AccessGeneratorConfig):
    generator_version: Literal["generator.v4"] = "generator.v4"
    n: int = Field(default=30000, strict=True, ge=1, le=1_000_000)
    clients: int = Field(default=300, strict=True, ge=2, le=10000)
    seed: int = Field(default=82001, strict=True, ge=0, le=2**63 - 1)
    condition: Literal["mechanistic", "matched_overlap"] = "mechanistic"
    active_slots: int = Field(default=2, strict=True, ge=1, le=16)
    reserve_accounts: int = Field(default=128, strict=True, ge=1, le=10000)
    ttl_days: int = Field(default=7, strict=True, ge=1, le=3650)
    capacity_cases: int = Field(default=24, strict=True, ge=1)
    lawful_service_ratio: str = "0.40"
    fundraiser_ratio: str = "0.10"

    @field_validator("lawful_service_ratio", "fundraiser_ratio")
    @classmethod
    def valid_recipient_ratio(cls, value):
        return AccessGeneratorConfig.ratio(value)

    @model_validator(mode="after")
    def complete_hypothesis(self):
        if Decimal(self.lawful_service_ratio) + Decimal(self.fundraiser_ratio) > 1:
            raise ValueError("service and fundraiser ratios cannot exceed one together")
        if self.active_slots > self.reserve_accounts:
            raise ValueError("active slots cannot exceed finite reserve accounts")
        if self.recovery_lead_seconds > 900:
            raise ValueError("preparation cannot precede the fixed 900-second planning clock")
        if self.warmup_seconds < 900:
            raise ValueError("warmup must include the fixed 900-second planning clock")
        if self.availability != "complete" or any(
            Decimal(getattr(self, name)) != 0
            for name in ("label_noise_ratio", "label_missing_ratio", "signal_noise_ratio", "signal_missing_ratio")
        ):
            raise ValueError("recipient hypothesis requires complete undistorted observations")
        return self


@dataclass
class RecipientDataset(AccessDataset):
    private_infrastructure: dict = field(default_factory=dict)
    recipient_traces: list[dict] = field(default_factory=list)


class RecipientPool:
    """Actor-blind lifecycle allocator; public registry and private pool state are separate.

    Reserved accounts exist in the generic registry before payment execution.
    Activation means eligibility to receive this mechanism's requests, not an
    observed bank-account opening; no account-age telemetry is fabricated.
    """

    def __init__(self, config, world):
        self.config = RecipientGeneratorConfig.model_validate(config)
        ids = _rng(config.seed, "recipient:registry")
        assignment = _rng(config.seed, "recipient:private-pools")
        self.rng = _rng(config.seed, "recipient:lifecycle")
        roles = ["attacker"] * 3 + ["merchant"] * 6 + ["aggregator"] * 3 + ["fundraiser"] * 3
        account_ids = []
        for index in range(len(roles) * config.reserve_accounts):
            if index % 2 == 0:
                client = {
                    "client_id": str(_uuid(ids)),
                    "known_devices": [str(_uuid(ids))],
                    "profile": ("routine", "active", "high_value")[(index // 2) % 3],
                    "typical_amount_minor": (20000, 70000, 200000)[(index // 2) % 3],
                }
                world["clients"].append(client)
            account = {
                "account_id": str(_uuid(ids)),
                "client_id": client["client_id"],
                "currency": "RUB",
                "initial_balance_minor": config.initial_balance_minor,
            }
            world["accounts"].append(account)
            world["known_recipients"][account["account_id"]] = [world["accounts"][0]["account_id"]]
            account_ids.append(account["account_id"])
        assignment.shuffle(account_ids)
        assignment.shuffle(roles)
        self.operators = {
            str(_uuid(assignment)): {
                "analogous_kind": role,
                "reserve_account_ids": account_ids[i * config.reserve_accounts : (i + 1) * config.reserve_accounts],
                "activation_count": 0,
                "slots": [None] * config.active_slots,
                "last_request_at": None,
            }
            for i, role in enumerate(roles)
        }
        self.activations = []

    def allocate(self, operator_id, planning_at, *, last_payment_at=None):
        """Reserve one whole case at its causal planning time.

        Closing a slot stops new reservations; previously accepted public plans
        remain executable. Reserved account registry entries are never closed.
        """
        last_payment_at = planning_at if last_payment_at is None else last_payment_at
        if last_payment_at < planning_at:
            raise ValueError("planned completion cannot precede reservation")
        operator = self.operators[operator_id]
        if operator["last_request_at"] is not None and planning_at < operator["last_request_at"]:
            raise ValueError("recipient requests must be chronological")
        slot = self.rng.randrange(self.config.active_slots)
        state, retirement = operator["slots"][slot], None
        if state is not None and (
            state["used_cases"] >= state["capacity_cases"] or last_payment_at >= state["expires_at"]
        ):
            ttl_insufficient = last_payment_at >= state["expires_at"]
            retirement = {
                "reason": "ttl" if ttl_insufficient else "capacity",
                "account_id": state["account_id"],
                "retired_at": (min(state["expires_at"], planning_at) if ttl_insufficient else planning_at).isoformat(),
            }
            state = None
        activation = state is None
        if activation:
            used = operator["activation_count"]
            if used >= self.config.reserve_accounts:
                raise ValueError(f"recipient reserve exhausted for operator {operator_id}; incomplete generation")
            ttl = self.rng.randint(max(1, self.config.ttl_days * 4 // 7), max(1, (self.config.ttl_days * 10 + 6) // 7))
            capacity = self.rng.randint(
                max(1, (self.config.capacity_cases + 1) // 2), max(1, self.config.capacity_cases * 3 // 2)
            )
            state = {
                "account_id": operator["reserve_account_ids"][used],
                "activated_at": planning_at,
                "expires_at": planning_at + timedelta(days=ttl),
                "capacity_cases": capacity,
                "used_cases": 0,
            }
            if last_payment_at >= state["expires_at"]:
                raise ValueError("new recipient TTL cannot cover planned completion; incomplete generation")
            operator["activation_count"] += 1
            operator["slots"][slot] = state
            self.activations.append(
                {
                    "operator_id": operator_id,
                    "account_id": state["account_id"],
                    "activated_at": planning_at.isoformat(),
                    "expires_at": state["expires_at"].isoformat(),
                    "capacity_cases": capacity,
                    "cost_credits": 1,
                }
            )
        before = state["used_cases"]
        state["used_cases"] += 1
        operator["last_request_at"] = planning_at
        return state["account_id"], {
            "slot": slot,
            "account_id": state["account_id"],
            "activated_at": state["activated_at"].isoformat(),
            "expires_at": state["expires_at"].isoformat(),
            "capacity_cases": state["capacity_cases"],
            "used_cases_before": before,
            "used_cases_after": state["used_cases"],
            "activation": activation,
            "retirement": retirement,
            "remaining_reserve": self.config.reserve_accounts - operator["activation_count"],
            "planning_at": planning_at.isoformat(),
            "reservation_last_payment_at": last_payment_at.isoformat(),
        }


def plan_recipient_cases(config, base_world, episode_plans):
    """Realize target mechanisms; callers may permute private intentions for audits.

    The input is the original source world and pre-target episode plan list.
    Only public timing, payments and source identities survive that plan seed.
    Inputs are preserved; hidden infrastructure never reaches public execution.
    """
    config = RecipientGeneratorConfig.model_validate(config)
    world = deepcopy(base_world)
    originals = [EpisodePlan.model_validate(plan) for plan in episode_plans]
    originals.sort(key=lambda plan: min(p.occurred_at for p in plan.public.payments))
    source_accounts = list(world["accounts"])
    clients = {client["client_id"]: client for client in world["clients"]}
    accounts = {account["account_id"]: account for account in source_accounts}
    pool = RecipientPool(config, world)
    operators = defaultdict(list)
    for operator_id, state in pool.operators.items():
        operators[state["analogous_kind"]].append(operator_id)
    preference_rng = _rng(config.seed, "recipient:preferences")
    mechanics = _rng(config.seed, "recipient:public-mechanics")
    targets = _rng(config.seed, "recipient:target-requests")
    peers, merchants = {}, {}
    merchant_choices = operators["merchant"] + (operators["attacker"] if config.condition == "matched_overlap" else [])
    for account in source_accounts:
        candidates = [a["account_id"] for a in source_accounts if a["client_id"] != account["client_id"]]
        peers[account["account_id"]] = preference_rng.sample(candidates, min(3, len(candidates)))
        merchants[account["account_id"]] = preference_rng.choice(merchant_choices)
    plans, traces = [], []
    horizon_end = config.start_at + timedelta(days=config.duration_days)
    for index, private in enumerate(originals):
        original = private.public
        first = min(p.occurred_at for p in original.payments)
        stop = (
            min(p.occurred_at for p in originals[index + 1].public.payments)
            if index + 1 < len(originals)
            else horizon_end
        )
        span = max(p.occurred_at for p in original.payments) - first
        jitter_max = max(0, int(((stop - first - span).total_seconds()) * 1_000_000) - 1)
        offset = timedelta(microseconds=mechanics.randrange(jitter_max + 1))
        first += offset
        payments = tuple(p.model_copy(update={"occurred_at": p.occurred_at + offset}) for p in original.payments)
        route = mechanics.choice(("existing_session", "fresh_login", "new_device", "recovery"))
        fresh_device = _uuid(mechanics)
        source = str(original.source_account_id)
        known_device = UUID(clients[accounts[source]["client_id"]]["known_devices"][0])
        device = fresh_device if route in ("new_device", "recovery") else known_device
        draw = targets.random()
        peer_choice = targets.choice(peers[source]) if targets.random() < 0.8 else str(original.target_account_id)
        attacker_choice = targets.choice(operators["attacker"])
        if draw < float(Decimal(config.fundraiser_ratio)):
            kind = "fundraiser"
        elif draw < float(Decimal(config.fundraiser_ratio) + Decimal(config.lawful_service_ratio)):
            kind = "merchant" if targets.random() < 0.75 else "aggregator"
        else:
            kind = "peer"
        if config.condition == "mechanistic" and (
            private.actor_control == "attacker" or private.owner_intent == "manipulated"
        ):
            kind = "attacker"
        operator, allocation = None, None
        if kind == "peer":
            target = peer_choice
        else:
            if kind == "attacker":
                operator = attacker_choice
            elif kind == "merchant":
                operator = merchants[source]
            else:
                window = 21600 if kind == "aggregator" else 43200
                pulse = int((first - config.start_at).total_seconds()) // window
                operator = operators[kind][pulse % len(operators[kind])]
            kind = pool.operators[operator]["analogous_kind"]
            target, allocation = pool.allocate(
                operator, first - timedelta(seconds=900), last_payment_at=max(p.occurred_at for p in payments)
            )
        specs = [("beneficiary_registration", config.beneficiary_lead_seconds, UUID(target))]
        if route != "existing_session":
            specs.append(("login", config.login_lead_seconds, None))
        if route in ("new_device", "recovery"):
            specs.append(("device_registration", config.device_lead_seconds, device))
        if route == "recovery":
            specs.append(("account_recovery", config.recovery_lead_seconds, None))
        actions = tuple(
            PlannedAccessAction(
                observation_id=uuid5(original.case_id, kind),
                kind=kind,
                occurred_at=first - timedelta(seconds=lead),
                subject_id=subject,
            )
            for kind, lead, subject in specs
        )
        public = PublicAccessPlan(
            case_id=original.case_id,
            source_account_id=original.source_account_id,
            target_account_id=target,
            device_id=device,
            route=route,
            payments=payments,
            actions=actions,
        )
        plans.append(EpisodePlan(public=public, actor_control=private.actor_control, owner_intent=private.owner_intent))
        traces.append(
            {
                "case_id": str(public.case_id),
                "event_ids": [str(p.event_id) for p in payments],
                "analogous_kind": kind,
                "operator_id": operator,
                "target_account_id": target,
                "allocation": allocation,
            }
        )
    world.update(
        generator_version="generator.v4",
        assumptions="Synthetic recipient-pool hypotheses; roles, costs, TTL and quotas are not empirical estimates.",
        case_size_semantics="Three attempts plus singleton residual cases; case sizes independent of intentions.",
        registry_semantics="Generic reserved accounts; pool activation is private eligibility, not observed account opening.",
        target_semantics="Recipient preferences and finite receiving pools; all payments remain public peer transfers.",
    )
    execution = execute_access_plans(world, [p.public for p in plans])
    truth = truth_for_plans(execution, plans)
    private_state = {
        "operators": {
            oid: {
                "analogous_kind": state["analogous_kind"],
                "reserve_account_ids": state["reserve_account_ids"],
                "activation_count": state["activation_count"],
                "remaining_reserve": config.reserve_accounts - state["activation_count"],
            }
            for oid, state in pool.operators.items()
        },
        "activations": pool.activations,
        "active_slots": config.active_slots,
        "reserve_accounts_per_operator": config.reserve_accounts,
        "cost_credits_per_activation": 1,
        "capacity_unit": "reserved whole cases",
        "planning_clock": "first payment minus 900 seconds, independently of access route",
        "retirement_semantics": "closes new reservations only; existing public plans remain executable",
        "condition": config.condition,
    }
    return RecipientDataset(
        events=execution.events,
        truth=truth,
        world=world,
        clean_events=list(execution.events),
        observations=execution.observations,
        clean_observations=list(execution.observations),
        case_plans=plans,
        event_case_ids=execution.event_case_ids,
        mechanism_traces=execution.mechanism_traces,
        private_infrastructure=private_state,
        recipient_traces=traces,
    )


def generate_recipients(config):
    """Generate exact private quotas, then causal recipient and access mechanics."""
    config = RecipientGeneratorConfig.model_validate(config)
    world = _initial_world(config)
    plans = _episode_plans(config, world)
    return plan_recipient_cases(config, world, plans)
