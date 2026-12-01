"""RR01 public observation and policy contract; no actor or evaluator inputs."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Protocol

THRESHOLD_PAIRS = ((0, None), (1, None), (2, None), (3, None), (1, 5), (2, 5), (0, 6), (1, 6), (2, 6))
DIAGNOSTIC_PROFILE = "diagnostic_permanent_decline"
LEGAL_PROFILE = "ordinary_account_confirm"
ACTION_PROFILES = (DIAGNOSTIC_PROFILE, LEGAL_PROFILE)
MODEL_MOSCOW = timezone(timedelta(hours=3), "Europe/Moscow model UTC+03:00")


def confirmation_deadline(initial_acceptance_suspended_at):
    """Exclusive midnight boundary after the next model-Moscow calendar day."""
    local = datetime.fromtimestamp(initial_acceptance_suspended_at, MODEL_MOSCOW)
    deadline = (local + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(deadline.timestamp())


def apply_action_profile(proposed_action, action_profile, active_incident):
    if action_profile not in ACTION_PROFILES:
        raise ValueError("unregistered action profile")
    executed = proposed_action
    if action_profile == LEGAL_PROFILE:
        if proposed_action == "final_decline" or active_incident is True:
            executed = "independent_challenge"
    return {"action": executed, "executed_action": executed, "proposed_action": proposed_action,
            "action_profile": action_profile, "mandatory_incident": active_incident if action_profile == LEGAL_PROFILE else None,
            "notice_required": action_profile == LEGAL_PROFILE and executed in ("independent_challenge", "legacy_confirm"),
            "permanent_decline_not_admitted": action_profile == LEGAL_PROFILE and proposed_action == "final_decline"}


@dataclass(frozen=True)
class Instruction:
    world_id: str
    payment_id: str
    sender: str
    recipient: str
    amount_minor: int
    decision_at: int
    decision_sequence: int

    def __post_init__(self):
        if type(self.amount_minor) is not int or self.amount_minor <= 0 or type(self.decision_at) is not int:
            raise ValueError("invalid_instruction_amount_or_clock")


@dataclass(frozen=True)
class MoneyProof:
    source_kind: str
    source_id: str
    ledger_debit_ref: str
    ledger_credit_ref: str
    journal_ref: str
    ledger_debit_minor: int
    ledger_credit_minor: int
    financial_out_ref: str | None = None
    financial_in_ref: str | None = None


@dataclass(frozen=True)
class OwnerReportReceipt:
    report_id: str
    source_kind: str
    source_id: str
    world_id: str
    payment_id: str
    receiver_account_id: str
    evidence_reference: str
    reported_at: int
    first_observed_at: int
    ingestion_sequence: int
    basis: str = "owner_report_and_analyst_confirmation"

    def __post_init__(self):
        if self.first_observed_at < self.reported_at:
            raise ValueError("receipt_precedes_owner_report")


@dataclass(frozen=True)
class CaseRevisionReceipt:
    receipt_id: str
    source_kind: str
    source_id: str
    world_id: str
    incident_id: str
    payment_id: str
    receiver_account_id: str
    revision: int
    before_conclusion: str | None
    conclusion: str
    owner_report_id: str
    first_observed_at: int
    decision_available_at: int
    ingestion_sequence: int
    audit_reference: str
    source_recorded_at: int

    def __post_init__(self):
        if self.decision_available_at < self.first_observed_at:
            raise ValueError("decision_availability_precedes_receipt")


@dataclass(frozen=True)
class SettledRecord:
    world_id: str
    payment_id: str
    source: str
    recipient: str
    amount_minor: int
    occurred_at: int
    available_at: int
    ingestion_sequence: int
    money_proof: MoneyProof | None = None

    def __post_init__(self):
        if self.available_at < self.occurred_at:
            raise ValueError("settlement_availability_precedes_execution")
        if self.amount_minor <= 0:
            raise ValueError("invalid_settlement_amount")
        if self.money_proof is not None and (self.money_proof.ledger_debit_minor != -self.amount_minor
                or self.money_proof.ledger_credit_minor != self.amount_minor):
            raise ValueError("settlement_proof_amount_mismatch")


@dataclass(frozen=True)
class AttemptRecord:
    world_id: str
    payment_id: str
    sender: str
    available_at: int
    ingestion_sequence: int


@dataclass(frozen=True)
class IncidentArrival:
    incident_id: str
    revision: int
    world_id: str
    recipient: str
    related_payment_id: str
    basis: str
    conclusion: str
    first_observed_at: int
    decision_available_at: int
    maturity_at: int
    available_at: int
    ingestion_sequence: int
    evidence_ref: str
    supersedes_revision: int | None = None
    owner_report: OwnerReportReceipt | None = None
    case_revision: CaseRevisionReceipt | None = None


@dataclass(frozen=True)
class Coverage:
    settlements_complete: bool = True
    incidents_complete: bool = True


@dataclass(frozen=True)
class ReceiverSnapshot:
    many_incoming: bool | None = None
    fast_onward: bool | None = None
    active_incident: bool | None = None
    details: dict = field(default_factory=dict)


class ReceiverPlugin(Protocol):
    def snapshot(self, instruction: Instruction, settlements: tuple[SettledRecord, ...],
                 incidents: tuple[IncidentArrival, ...], coverage: Coverage) -> ReceiverSnapshot: ...


@dataclass(frozen=True)
class SenderObservation:
    device_context: str
    settlements: tuple[SettledRecord, ...] = ()
    attempts: tuple[AttemptRecord, ...] = ()


def available(record, instruction):
    return (record.world_id == instruction.world_id
            and getattr(record, "payment_id", getattr(record, "related_payment_id", None)) != instruction.payment_id
            and (record.available_at, record.ingestion_sequence)
            < (instruction.decision_at, instruction.decision_sequence))


def sender_snapshot(instruction, observation):
    if observation.device_context not in ("new", "known", "unknown"):
        raise ValueError("unknown device context encoding")
    past = [r for r in observation.settlements if available(r, instruction) and r.source == instruction.sender]
    recipient_new = not any(r.recipient == instruction.recipient for r in past)
    amounts = [r.amount_minor for r in past if instruction.decision_at - 30 * 86400 <= r.occurred_at <= instruction.decision_at]
    unusual = instruction.amount_minor >= 4 * median(amounts) if len(amounts) >= 5 else None
    velocity = sum(1 for r in observation.attempts if available(r, instruction)
                   and r.sender == instruction.sender and r.available_at >= instruction.decision_at - 3600) >= 3
    context_score = {"new": 2, "unknown": 1, "known": 0}[observation.device_context]
    return {"score": context_score + int(recipient_new) + int(unusual is True) + int(velocity),
            "recipient_new": recipient_new, "unusual_amount": unusual, "velocity": velocity,
            "device_context": observation.device_context, "amount_history_count": len(amounts)}


def policy_action(score, thresholds):
    challenge, decline = thresholds
    if decline is not None and score >= decline:
        return "final_decline"
    if score >= challenge:
        return "independent_challenge"
    return "allow"


def public_decision(instruction, observation, arm, thresholds, *, incidents=(),
                    coverage=Coverage(), receiver_plugin=None, action_profile=DIAGNOSTIC_PROFILE):
    sender = sender_snapshot(instruction, observation)
    receiver = ReceiverSnapshot()
    if arm in ("sender_receiver", "sender_receiver_incident") or action_profile == LEGAL_PROFILE:
        if receiver_plugin is None:
            raise ValueError("receiver plugin required")
        receiver = receiver_plugin.snapshot(
            instruction, tuple(r for r in observation.settlements if available(r, instruction)),
            tuple(r for r in incidents if available(r, instruction)), coverage)
    score = sender["score"]
    if arm in ("sender_receiver", "sender_receiver_incident"):
        score += int(receiver.many_incoming is True) + int(receiver.fast_onward is True)
    if arm == "sender_receiver_incident":
        score += 6 * int(receiver.active_incident is True)
    action = "independent_challenge" if arm == "challenge_all" else policy_action(score, thresholds)
    return {**apply_action_profile(action, action_profile, receiver.active_incident),
            "score": score, "sender": sender, "receiver": receiver}
