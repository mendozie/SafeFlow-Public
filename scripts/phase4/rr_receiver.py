"""RR01-C1 receiver plugin for the common runner, without another world/ledger.

The common producer's IncidentArrival declares an evidence-backed source
receipt. Its owner-report/analyst evidence remains in the saved source timeline;
the plugin never invents it from evaluator truth. Source authenticity is a
producer qualification obligation, distinct from the projection checks here.
"""

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timedelta, timezone

from scripts.phase4.receiver_information import (
    CaseRevisionReceipt,
    IncidentSourceSnapshot,
    OwnerReportReceipt,
    SettlementReceipt,
    project_incident_risk,
    project_receiver_risk,
)
from scripts.phase4.receiver_observation_v1 import ObservationCutoff, ReceiverSourceSnapshot, SettledTransferObservation

INSTRUCTION_FIELDS = "world_id payment_id sender recipient amount_minor decision_at decision_sequence".split()
SETTLEMENT_FIELDS = (
    "world_id payment_id source recipient amount_minor occurred_at available_at ingestion_sequence money_proof".split()
)
MONEY_FIELDS = (
    "source_kind source_id ledger_debit_ref ledger_credit_ref journal_ref ledger_debit_minor ledger_credit_minor "
    "financial_out_ref financial_in_ref"
).split()
COVERAGE_FIELDS = "settlements_complete incidents_complete".split()
INCIDENT_FIELDS = (
    "incident_id revision world_id recipient related_payment_id basis conclusion first_observed_at "
    "decision_available_at maturity_at available_at ingestion_sequence evidence_ref supersedes_revision owner_report case_revision"
).split()
REPORT_FIELDS = (
    "report_id source_kind source_id world_id payment_id receiver_account_id evidence_reference "
    "reported_at first_observed_at ingestion_sequence basis"
).split()
CASE_FIELDS = (
    "receipt_id source_kind source_id world_id incident_id payment_id receiver_account_id revision "
    "before_conclusion conclusion owner_report_id first_observed_at decision_available_at ingestion_sequence "
    "audit_reference source_recorded_at"
).split()


def _record(value, expected):
    if not (
        is_dataclass(value)
        and not isinstance(value, type)
        and type(value).__dataclass_params__.frozen
        and {item.name for item in fields(value)} == set(expected)
    ):
        raise ValueError("exact_frozen_public_contract_required")


def _epoch(value):
    if type(value) is not int:
        raise ValueError("integer_utc_seconds_required")
    return datetime.fromtimestamp(value, timezone.utc)


def _kind(value):
    return "postgresql" if value == "actual_postgresql" else value


def _reference(value, source_kind):
    if source_kind == "actual_postgresql" and type(value) is str and value.isascii() and value.isdecimal():
        return int(value)
    return value


def _settlement(row):
    _record(row, SETTLEMENT_FIELDS)
    _record(row.money_proof, MONEY_FIELDS)
    proof = row.money_proof
    if not (
        type(proof.ledger_debit_minor) is int
        and type(proof.ledger_credit_minor) is int
        and proof.ledger_debit_minor == -row.amount_minor
        and proof.ledger_credit_minor == row.amount_minor
    ):
        raise ValueError("settlement_money_proof_amount_mismatch")
    observation = SettledTransferObservation(
        row.payment_id,
        row.payment_id,
        row.source,
        row.recipient,
        row.amount_minor,
        _epoch(row.occurred_at),
        _epoch(row.available_at),
        row.ingestion_sequence,
        proof.source_id,
        row.world_id,
    )
    return SettlementReceipt(
        row.world_id,
        observation,
        _reference(proof.ledger_debit_ref, proof.source_kind),
        _reference(proof.ledger_credit_ref, proof.source_kind),
        _reference(proof.journal_ref, proof.source_kind),
        _reference(proof.financial_out_ref, proof.source_kind),
        _reference(proof.financial_in_ref, proof.source_kind),
        _kind(proof.source_kind),
        proof.ledger_debit_minor,
        proof.ledger_credit_minor,
    )


def _conclusion(value):
    # Preserve the source enum in details while normalizing the public contract.
    return "legitimate" if value == "retracted" else value


def _report(row):
    _record(row, REPORT_FIELDS)
    return OwnerReportReceipt(
        row.report_id,
        row.source_id,
        row.world_id,
        row.payment_id,
        row.receiver_account_id,
        row.evidence_reference,
        _epoch(row.reported_at),
        _epoch(row.first_observed_at),
        row.ingestion_sequence,
        row.basis,
        _kind(row.source_kind),
    )


def _case(row):
    _record(row, CASE_FIELDS)
    return CaseRevisionReceipt(
        row.receipt_id,
        row.source_id,
        row.world_id,
        row.incident_id,
        row.payment_id,
        row.receiver_account_id,
        row.revision,
        _conclusion(row.before_conclusion),
        _conclusion(row.conclusion),
        row.owner_report_id,
        _epoch(row.first_observed_at),
        _epoch(row.decision_available_at),
        row.ingestion_sequence,
        _reference(row.audit_reference, row.source_kind),
        _epoch(row.source_recorded_at),
        _kind(row.source_kind),
    )


def _incident_projection(instruction, incidents, settlements, coverage, cutoff):
    reports, cases, clocks = [], [], []
    for arrival in incidents:
        _record(arrival, INCIDENT_FIELDS)
        if (
            arrival.world_id != instruction.world_id
            or arrival.related_payment_id == instruction.payment_id
            or (arrival.available_at, arrival.ingestion_sequence)
            >= (instruction.decision_at, instruction.decision_sequence)
        ):
            continue
        if arrival.case_revision is None or arrival.owner_report is None:
            raise ValueError("explicit_owner_report_and_case_receipts_required")
        report, case = _report(arrival.owner_report), _case(arrival.case_revision)
        if not (
            case.world_id == report.world_id == arrival.world_id
            and case.payment_id == report.payment_id == arrival.related_payment_id
            and case.receiver_account_id == report.receiver_account_id == arrival.recipient
            and case.incident_id == arrival.incident_id
            and case.revision == arrival.revision
            and case.owner_report_id == report.report_id
            and case.source_id == report.source_id
            and case.source_kind == report.source_kind
            and arrival.basis == report.basis
            and case.conclusion == _conclusion(arrival.conclusion)
            and arrival.supersedes_revision == (None if case.revision == 1 else case.revision - 1)
            and case.first_observed_at == _epoch(arrival.first_observed_at)
            and case.decision_available_at == _epoch(arrival.decision_available_at)
            and case.ingestion_sequence == arrival.ingestion_sequence
            and type(arrival.evidence_ref) is str
            and bool(arrival.evidence_ref.strip())
            and arrival.evidence_ref == report.evidence_reference
        ):
            raise ValueError("incident_source_bundle_identity_or_revision_mismatch")
        positive = case.conclusion == "fraud"
        expected_availability = case.decision_available_at if positive else case.first_observed_at
        expected_maturity = case.decision_available_at + timedelta(minutes=30) if positive else case.first_observed_at
        if _epoch(arrival.available_at) != expected_availability or _epoch(arrival.maturity_at) != expected_maturity:
            raise ValueError("incident_receipt_availability_must_be_separate_from_maturity")
        reports.append(report)
        cases.append(case)
        clocks.append(
            {
                "incident_id": arrival.incident_id,
                "revision": arrival.revision,
                "raw_conclusion": arrival.conclusion,
                "normalized_conclusion": case.conclusion,
                "source_kind": case.source_kind,
                "raw_source_kind": arrival.case_revision.source_kind,
                "evidence_ref": arrival.evidence_ref,
                "first_observed_at": arrival.first_observed_at,
                "decision_available_at": arrival.decision_available_at,
                "maturity_at": arrival.maturity_at,
                "available_at": arrival.available_at,
                "ingestion_sequence": arrival.ingestion_sequence,
            }
        )
    source_ids = {row.source_id for row in cases}
    if len(source_ids) > 1:
        raise ValueError("mixed_incident_source_namespaces")
    source_id = next(iter(source_ids), "empty-incident-source:" + instruction.world_id)
    result = project_incident_risk(
        cases,
        reports,
        settlements,
        receiver_account_id=instruction.recipient,
        candidate_instruction_id=instruction.payment_id,
        cutoff=cutoff,
        source=IncidentSourceSnapshot(
            source_id, instruction.world_id, instruction.recipient, cutoff, coverage.incidents_complete
        ),
    )
    return result, clocks


@dataclass(frozen=True)
class ReceiverSnapshot:
    many_incoming: bool | None = None
    fast_onward: bool | None = None
    active_incident: bool | None = None
    details: dict = field(default_factory=dict)


class ReceiverInformationPlugin:
    def snapshot(self, instruction, settlements, incidents, coverage):
        """Implement the structural RR01-C1 ReceiverPlugin contract."""
        _record(instruction, INSTRUCTION_FIELDS)
        _record(coverage, COVERAGE_FIELDS)
        if type(coverage.settlements_complete) is not bool or type(coverage.incidents_complete) is not bool:
            raise ValueError("explicit_boolean_coverage_required")
        cutoff = ObservationCutoff(_epoch(instruction.decision_at), instruction.decision_sequence)
        receipts = []
        for row in settlements:
            _record(row, SETTLEMENT_FIELDS)
            # Validate the causal clock even for excluded records. A receipt
            # before execution is corrupt source evidence, not an early edge.
            if _epoch(row.available_at) < _epoch(row.occurred_at):
                raise ValueError("settlement_availability_precedes_execution")
            if (
                row.world_id != instruction.world_id
                or row.payment_id == instruction.payment_id
                or (row.available_at, row.ingestion_sequence)
                >= (instruction.decision_at, instruction.decision_sequence)
            ):
                continue
            receipts.append(_settlement(row))
        source_ids = {row.settlement.source_id for row in receipts}
        if len(source_ids) > 1:
            raise ValueError("mixed_settlement_source_namespaces")
        source_id = next(iter(source_ids), "empty-public-source:" + instruction.world_id)
        snapshot = ReceiverSourceSnapshot(
            source_id,
            instruction.world_id,
            instruction.recipient,
            cutoff,
            cutoff.at - timedelta(days=30),
            coverage.settlements_complete,
            "bank_account",
            coverage.settlements_complete,
            instruction.world_id,
        )
        risk = project_receiver_risk(
            [row.settlement for row in receipts],
            receiver_account_id=instruction.recipient,
            candidate_instruction_id=instruction.payment_id,
            cutoff=cutoff,
            source=snapshot,
        )
        incident, clocks = _incident_projection(instruction, incidents, receipts, coverage, cutoff)
        return ReceiverSnapshot(
            risk.many_distinct_incoming,
            risk.fast_onward,
            incident.active_mature_qualified,
            {
                "source_kinds": sorted({row.source_kind for row in receipts}),
                "distinct_incoming_24h": risk.distinct_incoming,
                "incoming_minor_24h": risk.incoming_minor,
                "outgoing_minor_24h": risk.outgoing_minor,
                "R_points": risk.points,
                "settlements_complete": coverage.settlements_complete,
                "incidents_complete": coverage.incidents_complete,
                "I_points": incident.points,
                "active_incident_count": incident.active_count,
                "incomplete_incident_histories": incident.incomplete_incidents,
                "incident_clocks": clocks,
            },
        )
