"""Literal controls for the public structural RR01-C1 plugin interface."""

from dataclasses import make_dataclass, replace

import pytest

from scripts.phase4.rr_receiver import ReceiverInformationPlugin

Instruction = make_dataclass(
    "Instruction",
    ["world_id", "payment_id", "sender", "recipient", "amount_minor", "decision_at", "decision_sequence"],
    frozen=True,
)
MoneyProof = make_dataclass(
    "MoneyProof",
    [
        "source_kind",
        "source_id",
        "ledger_debit_ref",
        "ledger_credit_ref",
        "journal_ref",
        "ledger_debit_minor",
        "ledger_credit_minor",
        "financial_out_ref",
        "financial_in_ref",
    ],
    frozen=True,
)
SettledRecord = make_dataclass(
    "SettledRecord",
    [
        "world_id",
        "payment_id",
        "source",
        "recipient",
        "amount_minor",
        "occurred_at",
        "available_at",
        "ingestion_sequence",
        "money_proof",
    ],
    frozen=True,
)
IncidentArrival = make_dataclass(
    "IncidentArrival",
    [
        "incident_id",
        "revision",
        "world_id",
        "recipient",
        "related_payment_id",
        "basis",
        "conclusion",
        "first_observed_at",
        "decision_available_at",
        "maturity_at",
        "available_at",
        "ingestion_sequence",
        "evidence_ref",
        "supersedes_revision",
        "owner_report",
        "case_revision",
    ],
    frozen=True,
)
Coverage = make_dataclass("Coverage", ["settlements_complete", "incidents_complete"], frozen=True)
OwnerReport = make_dataclass(
    "OwnerReportReceipt",
    [
        "report_id",
        "source_kind",
        "source_id",
        "world_id",
        "payment_id",
        "receiver_account_id",
        "evidence_reference",
        "reported_at",
        "first_observed_at",
        "ingestion_sequence",
        "basis",
    ],
    frozen=True,
)
CaseRevision = make_dataclass(
    "CaseRevisionReceipt",
    [
        "receipt_id",
        "source_kind",
        "source_id",
        "world_id",
        "incident_id",
        "payment_id",
        "receiver_account_id",
        "revision",
        "before_conclusion",
        "conclusion",
        "owner_report_id",
        "first_observed_at",
        "decision_available_at",
        "ingestion_sequence",
        "audit_reference",
        "source_recorded_at",
    ],
    frozen=True,
)
NOW = 1_791_892_800
TARGET = Instruction("world", "target", "sender", "payee", 1000, NOW, 100)
COMPLETE = Coverage(True, True)


def record(index, *, source=None, recipient="payee", amount=100):
    namespace = "conditional_memory:world"
    proof = MoneyProof(
        "conditional_memory",
        namespace,
        f"{namespace}:ledger:{index * 2}",
        f"{namespace}:ledger:{index * 2 + 1}",
        f"{namespace}:journal:{index}",
        -amount,
        amount,
        None,
        None,
    )
    return SettledRecord(
        "world",
        f"payment-{index}",
        source or f"sender-{index}",
        recipient,
        amount,
        NOW - 14400,
        NOW - 10800,
        index,
        proof,
    )


def arrival(**updates):
    namespace = "conditional_source:world"
    report = OwnerReport(
        "report",
        "conditional_source",
        namespace,
        "world",
        "payment-1",
        "payee",
        "saved-owner-report-and-audit",
        NOW - 7200,
        NOW - 5400,
        19,
        "owner_report_and_analyst_confirmation",
    )
    case = CaseRevision(
        "case-1",
        "conditional_source",
        namespace,
        "world",
        "incident",
        "payment-1",
        "payee",
        1,
        None,
        "fraud",
        "report",
        NOW - 3600,
        NOW - 3600,
        20,
        namespace + ":audit:1",
        NOW - 3600,
    )
    return IncidentArrival(
        **(
            dict(
                incident_id="incident",
                revision=1,
                world_id="world",
                recipient="payee",
                related_payment_id="payment-1",
                basis="owner_report_and_analyst_confirmation",
                conclusion="fraud",
                first_observed_at=NOW - 3600,
                decision_available_at=NOW - 3600,
                maturity_at=NOW - 1800,
                available_at=NOW - 3600,
                ingestion_sequence=20,
                evidence_ref="saved-owner-report-and-audit",
                supersedes_revision=None,
                owner_report=report,
                case_revision=case,
            )
            | updates
        )
    )


def snapshot(settlements=(), incidents=(), coverage=COMPLETE, target=TARGET):
    return ReceiverInformationPlugin().snapshot(target, tuple(settlements), tuple(incidents), coverage)


def test_common_receiver_projection_uses_settled_counterparties_and_literal_ratio():
    rows = [record(i) for i in range(1, 11)] + [record(11, source="payee", recipient="destination", amount=900)]
    result = snapshot(rows)
    assert (result.many_incoming, result.fast_onward, result.active_incident) == (True, True, False)


def test_common_incident_requires_explicit_owner_case_and_settlement_source_bundle():
    result = snapshot([record(1)], [arrival()])
    assert result.active_incident is True


def test_conditional_money_proof_rejects_boolean_delta_disguised_as_one_minor_unit():
    row = record(1, amount=1)
    with pytest.raises(ValueError, match="money_proof"):
        snapshot([replace(row, money_proof=replace(row.money_proof, ledger_credit_minor=True))])


def test_missing_explicit_report_is_rejected_instead_of_fabricated_from_evidence_ref():
    with pytest.raises(ValueError, match="explicit_owner_report_and_case"):
        snapshot([record(1)], [arrival(owner_report=None)])


def test_qualified_case_without_the_past_money_source_does_not_add_incident_risk():
    assert snapshot([], [arrival()]).active_incident is False


def test_current_future_late_and_other_world_settlements_are_excluded():
    rows = [
        replace(record(1), payment_id=TARGET.payment_id),
        replace(record(2), available_at=NOW, ingestion_sequence=100),
        replace(record(3), world_id="other-world"),
        replace(record(4), available_at=NOW + 1),
        replace(record(5), available_at=NOW, ingestion_sequence=99),
    ]
    result = snapshot(rows)
    assert result.details["incoming_minor_24h"] == 100
    assert result.details["distinct_incoming_24h"] == 1


def test_future_execution_with_early_availability_is_invalid_source_evidence():
    with pytest.raises(ValueError, match="availability_precedes_execution"):
        snapshot([replace(record(1), occurred_at=NOW + 1, available_at=NOW - 1)])


def test_unknown_receiver_feeds_remain_nullable():
    result = snapshot([], [], Coverage(False, False))
    assert (result.many_incoming, result.fast_onward, result.active_incident) == (None, None, None)


def test_current_target_and_future_incident_source_bundle_are_not_read():
    assert snapshot([record(1)], [arrival(related_payment_id=TARGET.payment_id)]).active_incident is False
    future = arrival(available_at=NOW + 1, owner_report=None, case_revision=None)
    assert snapshot([record(1)], [future]).active_incident is False


def correction(**updates):
    first = arrival()
    case = replace(
        first.case_revision,
        receipt_id="case-2",
        revision=2,
        before_conclusion="fraud",
        conclusion="legitimate",
        first_observed_at=NOW - 900,
        decision_available_at=NOW - 900,
        ingestion_sequence=21,
        audit_reference="conditional_source:world:audit:2",
    )
    return replace(
        first,
        revision=2,
        conclusion="retracted",
        first_observed_at=NOW - 900,
        decision_available_at=NOW - 900,
        maturity_at=NOW - 900,
        available_at=NOW - 900,
        ingestion_sequence=21,
        supersedes_revision=1,
        case_revision=case,
        **updates,
    )


def test_core_retracted_enum_maps_explicitly_to_immediate_legitimate_revision():
    result = snapshot([record(1)], [arrival(), correction()])
    assert result.active_incident is False
    assert result.details["incident_clocks"][1]["raw_conclusion"] == "retracted"
    assert result.details["incident_clocks"][1]["normalized_conclusion"] == "legitimate"


def test_latest_unmature_positive_revision_supersedes_older_incident_state():
    last = correction()
    case = replace(
        last.case_revision,
        receipt_id="case-3",
        revision=3,
        before_conclusion="legitimate",
        conclusion="fraud",
        first_observed_at=NOW - 600,
        decision_available_at=NOW - 600,
        ingestion_sequence=22,
        audit_reference="conditional_source:world:audit:3",
    )
    positive = replace(
        last,
        revision=3,
        conclusion="fraud",
        first_observed_at=NOW - 600,
        decision_available_at=NOW - 600,
        maturity_at=NOW + 1200,
        available_at=NOW - 600,
        ingestion_sequence=22,
        supersedes_revision=2,
        case_revision=case,
    )
    assert snapshot([record(1)], [arrival(), last, positive]).active_incident is False


def test_envelope_clocks_and_revision_must_match_the_explicit_source_bundle():
    for invalid in (
        arrival(maturity_at=NOW - 1),
        arrival(available_at=NOW - 1800),
        arrival(ingestion_sequence=50),
        arrival(supersedes_revision=0),
        arrival(recipient="other"),
    ):
        with pytest.raises(ValueError, match="source_bundle|separate_from_maturity"):
            snapshot([record(1)], [invalid])


def test_revision_gap_is_unknown_and_never_recovers_an_old_active_incident():
    gap_case = replace(
        arrival().case_revision,
        receipt_id="case-3",
        revision=3,
        before_conclusion="legitimate",
        ingestion_sequence=22,
        audit_reference="conditional_source:world:audit:3",
    )
    gap = arrival(revision=3, supersedes_revision=2, ingestion_sequence=22, case_revision=gap_case)
    result = snapshot([record(1)], [arrival(), gap])
    assert result.active_incident is None


def test_conditional_proof_cannot_masquerade_as_a_postgresql_row_number():
    row = record(1)
    with pytest.raises(ValueError, match="conditional_money_reference"):
        snapshot([replace(row, money_proof=replace(row.money_proof, ledger_debit_ref=1))])


def test_private_extra_fields_and_untyped_dicts_do_not_enter_the_plugin():
    ExtraInstruction = make_dataclass(
        "ExtraInstruction", [(f, object) for f in TARGET.__dataclass_fields__] + [("evaluator_truth", str)], frozen=True
    )
    with pytest.raises(ValueError, match="exact_frozen_public"):
        snapshot(target=ExtraInstruction(*TARGET.__dict__.values(), "APP"))
    with pytest.raises(ValueError, match="exact_frozen_public"):
        snapshot([{"payment_id": "truth-derived"}])


def test_actual_postgresql_common_source_maps_ids_without_calling_them_memory_receipts():
    row = record(1)
    proof = MoneyProof("actual_postgresql", "native-bank-world", "11", "12", "13", -100, 100, "14", "15")
    result = snapshot([replace(row, money_proof=proof)])
    assert result.details["source_kinds"] == ["postgresql"]
    assert result.details["incoming_minor_24h"] == 100


def test_native_common_money_proof_also_requires_exact_balanced_amounts():
    proof = MoneyProof("actual_postgresql", "native-bank-world", "11", "12", "13", -99, 100, "14", "15")
    with pytest.raises(ValueError, match="money_proof_amount"):
        snapshot([replace(record(1), money_proof=proof)])


def test_feedback_and_executed_money_preserve_their_distinct_conditional_source_kinds():
    prior = arrival()
    report = replace(prior.owner_report, source_kind="conditional_source", source_id="conditional_source:world")
    case = replace(prior.case_revision, source_kind="conditional_source", source_id="conditional_source:world",
                   audit_reference="conditional_source:world:audit:1")
    result = snapshot([record(1)], [replace(prior, owner_report=report, case_revision=case)])
    assert result.active_incident is True
    assert result.details["source_kinds"] == ["conditional_memory"]
    assert result.details["incident_clocks"][0]["source_kind"] == "conditional_source"


def test_envelope_cannot_refer_to_evidence_unrelated_to_its_explicit_attachment():
    with pytest.raises(ValueError, match="source_bundle"):
        snapshot([record(1)], [arrival(evidence_ref="unrelated-evidence")])
