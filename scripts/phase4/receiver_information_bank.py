"""Read-only canonical bank proofs with separately declared receipt clocks."""

from scripts.phase4.receiver_information import CaseRevisionReceipt, OwnerReportReceipt, SettlementReceipt
from scripts.phase4.receiver_observation_v1 import SettledTransferObservation


def capture_settlement(
    payment_id,
    *,
    world_id,
    available_at,
    ingestion_sequence,
    financial_cutoff_pk,
    source_id="bank-settlements",
):
    """Read immutable cash proof before a saved strict financial ingestion PK."""
    from bank.financial_models import FinancialEvent
    from bank.models import Journal, Ledger, Payment

    if type(financial_cutoff_pk) is not int or financial_cutoff_pk < 1:
        raise ValueError("positive_saved_financial_cutoff_required")
    payment = Payment.objects.select_related("source", "target").get(pk=payment_id)
    if not (
        str(payment.world_id) == world_id and payment.source.world_id == payment.world_id == payment.target.world_id
    ):
        raise ValueError("settlement_bank_world_mismatch")
    journals = list(Journal.objects.filter(payment=payment, kind="settled"))
    ledger = list(Ledger.objects.filter(payment=payment))
    if len(journals) != 1 or len(ledger) != 2:
        raise ValueError("actual_settled_money_proof_required")
    lines = {line.account_id: line for line in ledger}
    if not (
        payment.source_id in lines
        and payment.target_id in lines
        and lines[payment.source_id].delta == -payment.amount
        and lines[payment.target_id].delta == payment.amount
        and payment.created_at <= journals[0].at
    ):
        raise ValueError("exact_balanced_settlement_proof_required")
    financial = list(
        FinancialEvent.objects.filter(
            world_id=payment.world_id,
            instruction_id=str(payment.pk),
            kind__in=("cash_outflow", "cash_inflow"),
        )
    )
    cash = {row.kind: row for row in financial}
    if len(financial) != 2 or set(cash) != {"cash_outflow", "cash_inflow"}:
        raise ValueError("complete_cash_settlement_source_required")
    for kind, account_id in (("cash_outflow", payment.source_id), ("cash_inflow", payment.target_id)):
        row = cash[kind]
        if row.pk >= financial_cutoff_pk:
            raise ValueError("settlement_not_visible_at_saved_ingestion_cutoff")
        if row.account_id != str(account_id) or row.amount_minor != payment.amount or row.at != journals[0].at:
            raise ValueError("cash_settlement_reference_mismatch")
    if cash["cash_inflow"].payload.get("inflow_type") not in ("other", "own_topup"):
        raise ValueError("cash_settlement_inflow_basis_required")
    observation = SettledTransferObservation(
        event_id=f"bank-settlement:{payment.pk}",
        instruction_id=str(payment.pk),
        sender_account_id=str(payment.source_id),
        receiver_account_id=str(payment.target_id),
        amount_minor=payment.amount,
        occurred_at=journals[0].at,
        observed_at=available_at,
        ingestion_sequence=ingestion_sequence,
        source_id=source_id,
        observing_bank_id=world_id,
    )
    return SettlementReceipt(
        world_id,
        observation,
        lines[payment.source_id].pk,
        lines[payment.target_id].pk,
        journals[0].pk,
        cash["cash_outflow"].pk,
        cash["cash_inflow"].pk,
    )


def capture_owner_report(
    settlement,
    *,
    actor_id,
    report_id,
    evidence_reference,
    reported_at,
    first_observed_at,
    ingestion_sequence,
    source_id="bank-incidents",
):
    """Receive an explicit owner-authored event; no source event is inferred.

    This receipt is stored by the caller in the research source timeline. The
    function does not write a Case, bank AuditEntry, or evaluator label.
    """
    from bank.models import Payment

    if type(settlement) is not SettlementReceipt:
        raise ValueError("canonical_settlement_receipt_required")
    event = settlement.settlement
    payment = Payment.objects.select_related("source").get(pk=event.instruction_id)
    if payment.source.owner_id != actor_id or str(payment.world_id) != settlement.world_id:
        raise ValueError("related_payment_owner_report_required")
    if reported_at < event.occurred_at:
        raise ValueError("owner_report_precedes_actual_settlement")
    return OwnerReportReceipt(
        report_id,
        source_id,
        settlement.world_id,
        event.instruction_id,
        event.receiver_account_id,
        evidence_reference,
        reported_at,
        first_observed_at,
        ingestion_sequence,
    )


def capture_case_revision(
    audit_reference,
    *,
    world_id,
    first_observed_at,
    decision_available_at,
    ingestion_sequence,
    owner_report=None,
    source_id="bank-incidents",
):
    """Read the immutable after/revision, never the current Case or note."""
    from bank.models import AuditEntry

    audit = AuditEntry.objects.select_related("payment").get(pk=audit_reference)
    if audit.kind != "case_updated" or audit.payment_id is None or str(audit.world_id) != world_id:
        raise ValueError("immutable_case_update_in_same_world_required")
    payment = audit.payment
    if payment.world_id != audit.world_id:
        raise ValueError("case_audit_payment_world_mismatch")
    payload = audit.payload
    if type(payload) is not dict or set(payload) != {"before", "after", "revision"}:
        raise ValueError("explicit_immutable_case_revision_required")
    before, after = payload["before"], payload["after"]
    if not (
        type(after) is dict
        and set(after) == {"conclusion", "note"}
        and (before is None or type(before) is dict and set(before) == {"conclusion", "note"})
    ):
        raise ValueError("structured_case_conclusion_required")
    if owner_report is not None and not (
        type(owner_report) is OwnerReportReceipt
        and owner_report.payment_id == str(payment.pk)
        and owner_report.world_id == world_id
        and owner_report.source_id == source_id
        and owner_report.receiver_account_id == str(payment.target_id)
    ):
        raise ValueError("case_report_evidence_identity_mismatch")
    return CaseRevisionReceipt(
        receipt_id=f"case-audit:{audit.pk}",
        source_id=source_id,
        world_id=world_id,
        incident_id=f"case:{payment.pk}",
        payment_id=str(payment.pk),
        receiver_account_id=str(payment.target_id),
        revision=payload["revision"],
        before_conclusion=before["conclusion"] if before else None,
        conclusion=after["conclusion"],
        owner_report_id=owner_report.report_id if owner_report else None,
        first_observed_at=first_observed_at,
        decision_available_at=decision_available_at,
        ingestion_sequence=ingestion_sequence,
        audit_reference=audit.pk,
        source_recorded_at=audit.at,
    )
