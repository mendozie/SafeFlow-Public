"""RR01 public receiver observations; no actor, evaluator or current Case input."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from scripts.phase4.receiver_observation_v1 import (
    ObservationCutoff,
    SettledTransferObservation,
    project_receiver_observations,
)

CONCLUSIONS = frozenset({"unreviewed", "legitimate", "fraud", "inconclusive"})
POSITIVE_MATURITY = timedelta(minutes=30)


def _id(value):
    if type(value) is not str or not value.strip():
        raise ValueError("nonempty_public_identifier_required")


def _clock(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware_receipt_clock_required")
    return value.astimezone(timezone.utc)


def _sequence(value):
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative_receipt_sequence_required")


@dataclass(frozen=True, slots=True)
class SettlementReceipt:
    """Immutable source proof; PostgreSQL and conditional-memory refs differ."""

    world_id: str
    settlement: SettledTransferObservation
    ledger_debit_ref: int | str
    ledger_credit_ref: int | str
    journal_ref: int | str
    financial_out_ref: int | str | None
    financial_in_ref: int | str | None
    source_kind: str = "postgresql"
    ledger_debit_minor: int | None = None
    ledger_credit_minor: int | None = None

    def __post_init__(self):
        _id(self.world_id)
        if type(self.settlement) is not SettledTransferObservation:
            raise ValueError("typed_immutable_settlement_required")
        if self.settlement.observing_bank_id != self.world_id:
            raise ValueError("settlement_world_mismatch")
        if self.source_kind not in ("postgresql", "conditional_memory"):
            raise ValueError("explicit_settlement_source_kind_required")
        if self.source_kind == "postgresql":
            for value in (
                self.ledger_debit_ref,
                self.ledger_credit_ref,
                self.journal_ref,
                self.financial_out_ref,
                self.financial_in_ref,
            ):
                if type(value) is not int or value < 1:
                    raise ValueError("positive_immutable_bank_reference_required")
        else:
            prefix = self.settlement.source_id + ":"
            if not self.settlement.source_id.startswith("conditional_memory:"):
                raise ValueError("conditional_source_namespace_required")
            for value in (self.ledger_debit_ref, self.ledger_credit_ref, self.journal_ref):
                if type(value) is not str or not value.startswith(prefix):
                    raise ValueError("conditional_money_reference_required")
            for value in (self.financial_out_ref, self.financial_in_ref):
                if value is not None and (type(value) is not str or not value.startswith(prefix)):
                    raise ValueError("conditional_cash_reference_required")
            if (
                type(self.ledger_debit_minor) is not int
                or type(self.ledger_credit_minor) is not int
                or (self.ledger_debit_minor, self.ledger_credit_minor)
                != (
                    -self.settlement.amount_minor,
                    self.settlement.amount_minor,
                )
            ):
                raise ValueError("conditional_balanced_money_proof_required")
        if self.ledger_debit_ref == self.ledger_credit_ref or (
            self.financial_out_ref is not None and self.financial_out_ref == self.financial_in_ref
        ):
            raise ValueError("distinct_money_proof_references_required")


@dataclass(frozen=True, slots=True)
class OwnerReportReceipt:
    """A received upstream owner report; it is not evaluator truth."""

    report_id: str
    source_id: str
    world_id: str
    payment_id: str
    receiver_account_id: str
    evidence_reference: str
    reported_at: datetime
    first_observed_at: datetime
    ingestion_sequence: int
    basis: str = "owner_report_and_analyst_confirmation"
    source_kind: str = "postgresql"

    def __post_init__(self):
        for value in (
            self.report_id,
            self.source_id,
            self.world_id,
            self.payment_id,
            self.receiver_account_id,
            self.evidence_reference,
        ):
            _id(value)
        for field in ("reported_at", "first_observed_at"):
            object.__setattr__(self, field, _clock(getattr(self, field)))
        _sequence(self.ingestion_sequence)
        if self.first_observed_at < self.reported_at:
            raise ValueError("receipt_precedes_owner_report")
        if self.basis != "owner_report_and_analyst_confirmation":
            raise ValueError("unsupported_incident_basis")
        if self.source_kind not in ("postgresql", "conditional_source"):
            raise ValueError("explicit_report_source_kind_required")
        if self.source_kind == "conditional_source" and not self.source_id.startswith("conditional_source:"):
            raise ValueError("conditional_feedback_source_namespace_required")


@dataclass(frozen=True, slots=True)
class CaseRevisionReceipt:
    """One immutable AuditEntry revision plus an explicit new receipt clock.

    source_recorded_at preserves the bank wall clock for provenance only. It
    never substitutes for receipt/decision availability in simulated time.
    """

    receipt_id: str
    source_id: str
    world_id: str
    incident_id: str
    payment_id: str
    receiver_account_id: str
    revision: int
    before_conclusion: str | None
    conclusion: str
    owner_report_id: str | None
    first_observed_at: datetime
    decision_available_at: datetime
    ingestion_sequence: int
    audit_reference: int | str
    source_recorded_at: datetime
    source_kind: str = "postgresql"

    def __post_init__(self):
        for value in (
            self.receipt_id,
            self.source_id,
            self.world_id,
            self.incident_id,
            self.payment_id,
            self.receiver_account_id,
        ):
            _id(value)
        if self.owner_report_id is not None:
            _id(self.owner_report_id)
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("positive_case_revision_required")
        if self.conclusion not in CONCLUSIONS or (
            self.before_conclusion is not None and self.before_conclusion not in CONCLUSIONS
        ):
            raise ValueError("explicit_case_conclusion_required")
        if (self.revision == 1) != (self.before_conclusion is None):
            raise ValueError("first_revision_has_no_predecessor")
        for field in ("first_observed_at", "decision_available_at", "source_recorded_at"):
            object.__setattr__(self, field, _clock(getattr(self, field)))
        if self.decision_available_at < self.first_observed_at:
            raise ValueError("decision_availability_precedes_receipt")
        _sequence(self.ingestion_sequence)
        if self.source_kind == "postgresql":
            if type(self.audit_reference) is not int or self.audit_reference < 1:
                raise ValueError("positive_case_audit_reference_required")
        elif self.source_kind == "conditional_source":
            if type(self.audit_reference) is not str or not self.audit_reference.startswith(self.source_id + ":"):
                raise ValueError("conditional_case_audit_reference_required")
            if not self.source_id.startswith("conditional_source:"):
                raise ValueError("conditional_feedback_source_namespace_required")
        else:
            raise ValueError("explicit_case_source_kind_required")


@dataclass(frozen=True, slots=True)
class IncidentSourceSnapshot:
    source_id: str
    world_id: str
    receiver_account_id: str
    as_of: ObservationCutoff
    history_complete: bool

    def __post_init__(self):
        for value in (self.source_id, self.world_id, self.receiver_account_id):
            _id(value)
        if type(self.as_of) is not ObservationCutoff or type(self.history_complete) is not bool:
            raise ValueError("typed_incident_source_snapshot_required")


@dataclass(frozen=True, slots=True)
class IncidentRisk:
    points: int
    active_mature_qualified: bool | None
    active_count: int | None
    incomplete_incidents: int


@dataclass(frozen=True, slots=True)
class ReceiverRisk:
    points: int
    many_distinct_incoming: bool | None
    fast_onward: bool | None
    distinct_incoming: int | None
    incoming_minor: int | None
    outgoing_minor: int | None


def project_receiver_risk(records, *, receiver_account_id, candidate_instruction_id, cutoff, source):
    """Project the two registered 24h predicates; incomplete totals stay unknown."""
    values = project_receiver_observations(
        records,
        receiver_account_id=receiver_account_id,
        candidate_instruction_id=candidate_instruction_id,
        cutoff=cutoff,
        source=source,
    )
    distinct = values["incoming_total_distinct_counterparties_24h"]
    incoming = values["incoming_total_minor_24h"]
    outgoing = values["outgoing_total_minor_24h"]
    many = None if distinct is None else distinct >= 10
    onward = None if incoming is None or outgoing is None else incoming > 0 and outgoing * 10 >= incoming * 9
    return ReceiverRisk(int(many is True) + int(onward is True), many, onward, distinct, incoming, outgoing)


def project_incident_risk(
    revisions,
    reports,
    settlements,
    *,
    receiver_account_id,
    candidate_instruction_id,
    cutoff,
    source,
):
    """Project qualified prior incidents using separate revision/receipt clocks."""
    _id(receiver_account_id)
    _id(candidate_instruction_id)
    if type(cutoff) is not ObservationCutoff:
        raise ValueError("typed_incident_cutoff_required")
    revisions, reports, settlements = list(revisions), list(reports), list(settlements)
    for rows, expected in (
        (revisions, CaseRevisionReceipt),
        (reports, OwnerReportReceipt),
        (settlements, SettlementReceipt),
    ):
        if any(type(row) is not expected for row in rows):
            raise ValueError("typed_public_incident_receipt_required")
    if source is None:
        if revisions or reports or settlements:
            raise ValueError("incident_source_required_for_records")
        return IncidentRisk(0, None, None, 0)
    if type(source) is not IncidentSourceSnapshot or source.receiver_account_id != receiver_account_id:
        raise ValueError("incident_source_receiver_mismatch")
    if (source.as_of.at, source.as_of.ingestion_sequence) > (cutoff.at, cutoff.ingestion_sequence):
        raise ValueError("future_incident_source_snapshot")

    def available(at, sequence):
        key = (at, sequence)
        return key < (cutoff.at, cutoff.ingestion_sequence) and key < (
            source.as_of.at,
            source.as_of.ingestion_sequence,
        )

    def unique(target, key, row):
        if key in target and target[key] != row:
            raise ValueError("conflicting_immutable_incident_receipt")
        target[key] = row

    known_reports, known_settlements, known_revisions = {}, {}, {}
    receipt_sequences = {}
    for row in reports:
        if not available(row.first_observed_at, row.ingestion_sequence) or row.payment_id == candidate_instruction_id:
            continue
        if (row.source_id, row.world_id) != (source.source_id, source.world_id):
            raise ValueError("incident_report_source_mismatch")
        if row.receiver_account_id != receiver_account_id:
            continue
        unique(known_reports, row.report_id, row)
        unique(receipt_sequences, row.ingestion_sequence, row)
    for row in settlements:
        event = row.settlement
        if (
            not available(event.observed_at, event.ingestion_sequence)
            or event.instruction_id == candidate_instruction_id
        ):
            continue
        if row.world_id != source.world_id:
            raise ValueError("incident_settlement_world_mismatch")
        if event.receiver_account_id == receiver_account_id:
            unique(known_settlements, event.instruction_id, row)
    for row in revisions:
        # Retraction/correction takes effect on receipt. A new positive decision
        # additionally needs its own decision clock, before its maturity clock.
        received = available(row.first_observed_at, row.ingestion_sequence)
        decided = row.conclusion != "fraud" or available(row.decision_available_at, row.ingestion_sequence)
        if not received or not decided or row.payment_id == candidate_instruction_id:
            continue
        if (row.source_id, row.world_id) != (source.source_id, source.world_id):
            raise ValueError("incident_revision_source_mismatch")
        if row.receiver_account_id != receiver_account_id:
            continue
        unique(known_revisions, (row.incident_id, row.revision), row)
        unique(receipt_sequences, row.ingestion_sequence, row)
    if not source.history_complete or source.as_of != cutoff:
        return IncidentRisk(0, None, None, 0)

    histories = {}
    for row in known_revisions.values():
        histories.setdefault(row.incident_id, []).append(row)
    active_count = incomplete = 0
    for rows in histories.values():
        rows.sort(key=lambda row: row.revision)
        if [row.revision for row in rows] != list(range(1, rows[-1].revision + 1)):
            incomplete += 1
            continue
        previous = None
        for row in rows:
            if row.before_conclusion != previous:
                raise ValueError("discontinuous_case_audit_conclusion")
            if (row.payment_id, row.receiver_account_id) != (rows[0].payment_id, rows[0].receiver_account_id):
                raise ValueError("case_revision_identity_changed")
            previous = row.conclusion
        latest = rows[-1]
        if latest.conclusion != "fraud" or not available(
            latest.decision_available_at + POSITIVE_MATURITY,
            latest.ingestion_sequence,
        ):
            continue
        owner_report = known_reports.get(latest.owner_report_id)
        settlement = known_settlements.get(latest.payment_id)
        if owner_report is None or settlement is None:
            continue
        event = settlement.settlement
        if owner_report.source_kind != latest.source_kind or (settlement.source_kind, latest.source_kind) not in {
            ("postgresql", "postgresql"), ("conditional_memory", "conditional_source"),
        }:
            raise ValueError("incident_evidence_source_kind_mismatch")
        if owner_report.payment_id != latest.payment_id or owner_report.reported_at < event.occurred_at:
            continue
        if (owner_report.first_observed_at, owner_report.ingestion_sequence) >= (
            latest.decision_available_at,
            latest.ingestion_sequence,
        ):
            continue
        active_count += 1
    active = True if active_count else None if incomplete else False
    return IncidentRisk(6 if active is True else 0, active, active_count if active is not None else None, incomplete)
