"""Conditional authenticated-access population with a common proof verifier."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field, fields
from datetime import timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, field_validator, model_validator

from safeflow.access_generator import EpisodePlan, PlannedAccessAction, execute_access_plans, truth_for_plans
from safeflow.auth_contracts import AuthLog, PaymentAccessLink
from safeflow.generator import _rng, _uuid
from safeflow.recipient_generator import RecipientDataset, RecipientGeneratorConfig, generate_recipients
from safeflow.telemetry import PrepaymentObservation


class AuthGeneratorConfig(RecipientGeneratorConfig):
    generator_version: Literal["generator.v5"] = "generator.v5"
    condition: Literal["capability", "access_overlap"] = "capability"
    seed: int = Field(default=83001, strict=True, ge=0, le=2**63 - 1)
    session_ttl_seconds: int = Field(default=86400, strict=True, ge=1)
    owner_password_available_ratio: str = "0.75"
    attacker_resource_budget: int = Field(default=1, strict=True, ge=1, le=3)

    @field_validator("owner_password_available_ratio")
    @classmethod
    def password_ratio(cls, value):
        return RecipientGeneratorConfig.ratio(value)

    @model_validator(mode="after")
    def session_covers_planned_case(self):
        if self.session_ttl_seconds <= 900 + (self.payments_per_case - 1) * self.payment_gap_seconds:
            raise ValueError("session TTL must cover fixed planning lead and last case payment")
        return self


@dataclass
class AuthDataset(RecipientDataset):
    auth_logs: list[AuthLog] = field(default_factory=list)
    payment_access_links: list[PaymentAccessLink] = field(default_factory=list)
    private_capabilities: list[dict] = field(default_factory=list)
    auth_traces: list[dict] = field(default_factory=list)


class AuthExecutor:
    def __init__(self, seed, session_ttl_seconds):
        self.ids = _rng(seed, "auth:public-ids")
        self.ttl = timedelta(seconds=session_ttl_seconds)
        self.credentials = {}
        self.sessions = {}
        self.account_sessions = defaultdict(list)
        self.challenges = {}
        self.proofs = _rng(seed, "auth:private-proofs")
        self.logs = []
        self.last_at = None

    def _log(self, account_id, device_id, kind, success, at, **extra):
        if self.last_at is not None and at < self.last_at:
            raise ValueError("auth actions must be chronological")
        row = AuthLog(
            log_id=_uuid(self.ids),
            auth_seq=len(self.logs) + 1,
            source_account_id=account_id,
            device_id=device_id,
            kind=kind,
            success=success,
            occurred_at=at,
            recorded_at=at,
            **extra,
        )
        self.logs.append(row)
        self.last_at = at
        return row

    def add_account(self, account_id, credential):
        if account_id in self.credentials:
            raise ValueError("duplicate account")
        self.credentials[account_id] = credential

    def login(self, account_id, device_id, credential, at):
        success = account_id in self.credentials and self.credentials[account_id] == credential
        self._log(account_id, device_id, "login", success, at)
        return self._new_session(account_id, device_id, at, recovered=False) if success else None

    def _new_session(self, account_id, device_id, at, recovered):
        token = _uuid(self.ids)
        self.sessions[token] = {
            "account_id": account_id,
            "device_id": device_id,
            "created_at": at,
            "expires_at": at + self.ttl,
            "recovered": recovered,
            "created_seq": len(self.logs) + 1,
        }
        self.account_sessions[account_id].append(token)
        self._log(
            account_id,
            device_id,
            "session_created",
            True,
            at,
            session_id=token,
            session_expires_at=at + self.ttl,
            session_recovered=recovered,
        )
        return token

    def use_session(self, account_id, device_id, session_id, at):
        session = self.sessions.get(session_id)
        if session is None:
            raise ValueError("session is not live")
        if session["account_id"] != account_id or session["device_id"] != device_id:
            raise ValueError("session is bound to another account or device")
        if not session["created_at"] <= at < session["expires_at"]:
            raise ValueError("session is not live or expired")
        return session

    def issue_otp(self, account_id, challenge_id):
        if account_id not in self.credentials or challenge_id in self.challenges:
            raise ValueError("known account and unused challenge ID required")
        proof = str(_uuid(self.proofs))
        self.challenges[challenge_id] = {"account_id": account_id, "proof": proof, "used": False}
        return proof

    def recover(self, account_id, device_id, challenge_id, proof, new_credential, at):
        challenge = self.challenges.get(challenge_id)
        success = bool(
            challenge
            and challenge["account_id"] == account_id
            and not challenge["used"]
            and challenge["proof"] == proof
        )
        self._log(account_id, device_id, "recovery", success, at)
        if not success:
            return None
        challenge["used"] = True
        self.credentials[account_id] = new_credential
        self._log(account_id, device_id, "login", True, at)
        return self._new_session(account_id, device_id, at, recovered=True)

    def eligible_session(self, account_id, at, last_payment_at, held_tokens=None):
        tokens = self.account_sessions[account_id] if held_tokens is None else held_tokens
        eligible = [
            token
            for token in tokens
            if self.sessions[token]["created_at"] <= at and last_payment_at < self.sessions[token]["expires_at"]
        ]
        return (
            max(eligible, key=lambda token: (self.sessions[token]["created_at"], self.sessions[token]["created_seq"]))
            if eligible
            else None
        )

    def execute_bundle(self, account_id, device_id, capabilities, at, last_payment_at):
        """Same resource priority for every caller; there is no actor argument."""
        if self.last_at is not None and at < self.last_at:
            raise ValueError("auth exchanges must be chronological")
        if last_payment_at < at:
            raise ValueError("planned payment cannot precede proof exchange")
        if "session" in capabilities:
            token = UUID(capabilities["session"])
            state = self.sessions.get(token)
            if state is None:
                raise ValueError("session is not live")
            self.use_session(account_id, state["device_id"], token, at)
            self.use_session(account_id, state["device_id"], token, last_payment_at)
            self.last_at = at
            return token, state["device_id"], "session"
        for guess in capabilities.get("wrong_guesses", []):
            unexpected = self.login(account_id, device_id, guess, at)
            if unexpected is not None:
                raise ValueError("declared wrong guess unexpectedly valid; incomplete generation")
        token = None
        if "credential" in capabilities:
            token = self.login(account_id, device_id, capabilities["credential"], at)
            method = "credential"
        if token is None and "otp" in capabilities:
            otp = capabilities["otp"]
            token = self.recover(
                account_id, device_id, UUID(otp["challenge_id"]), otp["proof"], otp["new_credential"], at
            )
            method = "recovery"
        if "credential" not in capabilities and "otp" not in capabilities:
            raise ValueError("no viable finite access resource")
        if token is None:
            raise ValueError("declared access proof failed; no retry or resampling")
        self.use_session(account_id, device_id, token, last_payment_at)
        return token, device_id, method


def auth_from_recipients(config, recipients):
    """Overlay actual access on frozen recipients; usable for private-actor counterfactuals."""
    config = AuthGeneratorConfig.model_validate(config)
    world = deepcopy(recipients.world)
    server = AuthExecutor(config.seed, config.session_ttl_seconds)
    secret_rng = _rng(config.seed, "auth:initial-secrets")
    ownership = _rng(config.seed, "auth:resource-possession")
    guesses = _rng(config.seed, "auth:bounded-guesses")
    accounts = {a["account_id"]: a for a in world["accounts"]}
    clients = {c["client_id"]: c for c in world["clients"]}
    registered = {cid: set(client["known_devices"]) for cid, client in clients.items()}
    owner_sessions, owner_credentials = defaultdict(list), {}
    for account in world["accounts"][: config.clients * 2]:
        account_id = UUID(account["account_id"])
        device = UUID(clients[account["client_id"]]["known_devices"][0])
        server.add_account(account_id, "credential:" + str(_uuid(secret_rng)))
        owner_credentials[account_id] = server.credentials[account_id]
        server._log(account_id, None, "coverage", True, config.start_at)
        owner_sessions[account_id].append(
            server.login(account_id, device, server.credentials[account_id], config.start_at)
        )
    initial_logs = list(server.logs)
    private_capabilities, auth_traces, plans, case_sessions = [], [], [], {}
    originals = sorted(recipients.case_plans, key=lambda p: min(x.occurred_at for x in p.public.payments))
    for original in originals:
        public = original.public
        first = min(p.occurred_at for p in public.payments)
        last = max(p.occurred_at for p in public.payments)
        planning = first - timedelta(seconds=900)
        account = public.source_account_id
        live = server.eligible_session(account, planning, last, owner_sessions[account])
        challenge = uuid5(public.case_id, "auth-challenge")
        otp = {
            "challenge_id": str(challenge),
            "proof": server.issue_otp(account, challenge),
            "new_credential": "credential:" + str(_uuid(secret_rng)),
        }
        effective_attacker = config.condition == "capability" and original.actor_control == "attacker"
        available = {
            "credential": server.credentials[account] if effective_attacker else owner_credentials[account],
            "otp": otp,
        }
        if live is not None:
            available["session"] = str(live)
        owner_has_password = ownership.random() < float(Decimal(config.owner_password_available_ratio))
        if effective_attacker:
            types = ownership.sample(list(available), min(config.attacker_resource_budget, len(available)))
        else:
            types = [kind for kind in available if kind != "credential" or owner_has_password]
        capability = {kind: available[kind] for kind in types}
        draw = guesses.random()
        guess_count = 0 if draw < 0.7 else 1 if draw < 0.9 else 2
        capability["wrong_guesses"] = ["guess:" + str(_uuid(guesses)) for _ in range(guess_count)]
        before = len(server.logs)
        token, device, method = server.execute_bundle(account, public.device_id, capability, planning, last)
        if not effective_attacker:
            if method != "session":
                owner_sessions[account].append(token)
            if method == "recovery":
                owner_credentials[account] = capability["otp"]["new_credential"]
        new_logs = server.logs[before:]
        private_capabilities.append(
            {
                "case_id": str(public.case_id),
                "acquired_at": planning.isoformat(),
                "resource_types": types,
                "resources": deepcopy(capability),
                "holder": "attacker" if effective_attacker else "owner",
                "population": "conditioned on at least one viable finite access resource",
            }
        )
        auth_traces.append(
            {
                "case_id": str(public.case_id),
                "event_ids": [str(p.event_id) for p in public.payments],
                "access_method": method,
                "source_account_id": str(account),
                "device_id": str(device),
                "session_id": str(token),
                "planning_at": planning.isoformat(),
            }
        )
        case_sessions[str(public.case_id)] = (token, device, planning)
        actions = []
        for row in new_logs:
            if row.success and row.kind in ("login", "recovery"):
                kind = "login" if row.kind == "login" else "account_recovery"
                actions.append(
                    PlannedAccessAction(
                        observation_id=uuid5(row.log_id, "prepayment"), kind=kind, occurred_at=row.occurred_at
                    )
                )
        client_id = accounts[str(account)]["client_id"]
        is_new_device = str(device) not in registered[client_id]
        if method != "session" and is_new_device:
            actions.append(
                PlannedAccessAction(
                    observation_id=uuid5(public.case_id, "auth-device-registration"),
                    kind="device_registration",
                    occurred_at=planning,
                    subject_id=device,
                )
            )
            registered[client_id].add(str(device))
        actions.append(
            PlannedAccessAction(
                observation_id=uuid5(public.case_id, "beneficiary_registration"),
                kind="beneficiary_registration",
                occurred_at=first - timedelta(seconds=config.beneficiary_lead_seconds),
                subject_id=public.target_account_id,
            )
        )
        route = (
            "existing_session"
            if method == "session"
            else "recovery"
            if method == "recovery"
            else "new_device"
            if is_new_device
            else "fresh_login"
        )
        changed = public.model_copy(update={"device_id": device, "route": route, "actions": tuple(actions)})
        plans.append(
            EpisodePlan(public=changed, actor_control=original.actor_control, owner_intent=original.owner_intent)
        )
    world["initial_observations"] = [
        PrepaymentObservation(
            observation_id=uuid5(row.log_id, "prepayment"),
            source_account_id=row.source_account_id,
            kind="login",
            origin="authentication",
            occurred_at=row.occurred_at,
            recorded_at=row.recorded_at,
        ).model_dump(mode="json")
        for row in initial_logs
        if row.kind == "login" and row.success
    ]
    world.update(
        generator_version="generator.v5",
        session_semantics="Actual 24-hour default TTL; account/device-bound; recovery rotates credentials but does not revoke issued sessions.",
        auth_population="Conditioned viable finite access resources; failed-only attacks excluded; no retries or outcome resampling.",
        auth_timing="Atomic proof exchange at first payment minus 900 seconds; global auth_seq resolves ties.",
    )
    execution = execute_access_plans(world, [p.public for p in plans])
    truth = truth_for_plans(execution, plans)
    links = []
    for event in execution.events:
        token, device, authenticated_at = case_sessions[execution.event_case_ids[str(event.event_id)]]
        server.use_session(event.source_account_id, device, token, event.occurred_at)
        links.append(
            PaymentAccessLink(
                event_id=event.event_id,
                source_account_id=event.source_account_id,
                device_id=device,
                session_id=token,
                authenticated_at=authenticated_at,
            )
        )
    values = {item.name: deepcopy(getattr(recipients, item.name)) for item in fields(RecipientDataset)}
    values.update(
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
    return AuthDataset(
        **values,
        auth_logs=server.logs,
        payment_access_links=links,
        private_capabilities=private_capabilities,
        auth_traces=auth_traces,
    )


def generate_auth(config):
    config = AuthGeneratorConfig.model_validate(config)
    base = {name: getattr(config, name) for name in RecipientGeneratorConfig.model_fields}
    base.update(generator_version="generator.v4", condition="mechanistic")
    return auth_from_recipients(config, generate_recipients(RecipientGeneratorConfig(**base)))
