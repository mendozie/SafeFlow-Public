"""Independent literal public receiver controls for RR01."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from scripts.phase4.receiver_information import (
    CaseRevisionReceipt,
    IncidentSourceSnapshot,
    OwnerReportReceipt,
    SettlementReceipt,
    project_incident_risk,
    project_receiver_risk,
)
from scripts.phase4.receiver_observation_v1 import (
    ObservationCutoff,
    ReceiverSourceSnapshot,
    SettledTransferObservation,
)

NOW = datetime(2026, 10, 13, 12, tzinfo=timezone.utc)
CUTOFF = ObservationCutoff(NOW, 100)


def transfer(index, *, sender=None, receiver="payee", amount=100):
    return SettledTransferObservation(
        event_id=f"event-{index}",
        instruction_id=f"payment-{index}",
        sender_account_id=sender or f"sender-{index}",
        receiver_account_id=receiver,
        amount_minor=amount,
        occurred_at=NOW - timedelta(hours=4),
        observed_at=NOW - timedelta(hours=3),
        ingestion_sequence=index,
        source_id="settlements",
        observing_bank_id="world",
    )


def source(**updates):
    return ReceiverSourceSnapshot(
        **(
            dict(
                source_id="settlements",
                observing_bank_id="world",
                receiver_account_id="payee",
                as_of=CUTOFF,
                coverage_from=NOW - timedelta(days=30),
                incoming_complete=True,
                onward_visibility="bank_account",
                onward_complete=True,
                receiver_bank_id="world",
            )
            | updates
        )
    )


def risk(rows, snapshot=None, *, cutoff=CUTOFF):
    return project_receiver_risk(
        rows,
        receiver_account_id="payee",
        candidate_instruction_id="current",
        cutoff=cutoff,
        source=snapshot,
    )


def test_ten_settled_counterparties_and_exact_ninety_percent_onward_add_two_points():
    rows = [transfer(i) for i in range(1, 11)] + [transfer(11, sender="payee", receiver="destination", amount=900)]
    result = risk(rows, source())
    assert (result.points, result.many_distinct_incoming, result.fast_onward) == (2, True, True)
    assert (result.distinct_incoming, result.incoming_minor, result.outgoing_minor) == (10, 1000, 900)


def report(**updates):
    return OwnerReportReceipt(
        **(
            dict(
                report_id="owner-report",
                source_id="incidents",
                world_id="world",
                payment_id="payment-1",
                receiver_account_id="payee",
                evidence_reference="received-evidence",
                reported_at=NOW - timedelta(hours=2),
                first_observed_at=NOW - timedelta(minutes=90),
                ingestion_sequence=2,
            )
            | updates
        )
    )


def revision(**updates):
    return CaseRevisionReceipt(
        **(
            dict(
                receipt_id="revision-1",
                source_id="incidents",
                world_id="world",
                incident_id="case",
                payment_id="payment-1",
                receiver_account_id="payee",
                revision=1,
                before_conclusion=None,
                conclusion="fraud",
                owner_report_id="owner-report",
                first_observed_at=NOW - timedelta(minutes=60),
                decision_available_at=NOW - timedelta(minutes=60),
                ingestion_sequence=3,
                audit_reference=1,
                source_recorded_at=NOW + timedelta(days=200),
            )
            | updates
        )
    )


def incident(rows, *, reports=None, settlements=None, cutoff=CUTOFF, snapshot=None):
    return project_incident_risk(
        rows,
        [report()] if reports is None else reports,
        [SettlementReceipt("world", transfer(1), 1, 2, 1, 2, 3)] if settlements is None else settlements,
        receiver_account_id="payee",
        candidate_instruction_id="current",
        cutoff=cutoff,
        source=snapshot or IncidentSourceSnapshot("incidents", "world", "payee", cutoff, True),
    )


def test_past_settled_payment_owner_report_and_available_mature_audit_qualify():
    result = incident([revision()])
    assert (result.points, result.active_mature_qualified, result.active_count) == (6, True, 1)


def test_receiver_unknown_is_preserved_for_missing_incomplete_and_stale_sources():
    for snapshot in (
        None,
        source(incoming_complete=False, onward_complete=False),
        source(as_of=ObservationCutoff(NOW - timedelta(seconds=1), 99)),
    ):
        result = risk([] if snapshot is None else [transfer(1)], snapshot)
        assert result.points == 0
        assert (result.many_distinct_incoming, result.fast_onward) == (None, None)


def test_receiver_known_empty_history_is_zero_and_not_unknown():
    result = risk([], source())
    assert (result.points, result.many_distinct_incoming, result.fast_onward) == (0, False, False)
    assert (result.incoming_minor, result.outgoing_minor) == (0, 0)


def test_receiver_partial_counterparty_is_unknown_in_both_affected_directions():
    rows = [replace(transfer(1), sender_account_id=None), transfer(2, sender="payee", receiver="other", amount=89)]
    result = risk(rows, source())
    assert result.many_distinct_incoming is None
    assert result.fast_onward is None
    assert result.points == 0


def test_receiver_eighty_nine_percent_onward_stays_below_the_registered_boundary():
    result = risk([transfer(1), transfer(2, sender="payee", receiver="other", amount=89)], source())
    assert (result.points, result.fast_onward, result.incoming_minor, result.outgoing_minor) == (0, False, 100, 89)


def test_receiver_strict_cutoff_candidate_late_receipt_and_window():
    rows = [
        replace(transfer(1), instruction_id="current"),
        replace(transfer(2), observed_at=NOW, ingestion_sequence=100),
        replace(transfer(3), observed_at=NOW + timedelta(seconds=1)),
        replace(transfer(4), occurred_at=NOW - timedelta(days=1, seconds=1)),
        replace(transfer(5), observed_at=NOW, ingestion_sequence=99),
    ]
    result = risk(rows, source())
    assert (result.distinct_incoming, result.incoming_minor) == (1, 100)


def test_receiver_identical_replays_are_idempotent_and_conflicts_are_rejected():
    assert risk([transfer(1), transfer(1)], source()).incoming_minor == 100
    with pytest.raises(ValueError, match="conflicting_event"):
        risk([transfer(1), replace(transfer(1), amount_minor=101)], source())


def test_positive_qualification_waits_thirty_minutes_from_decision_availability():
    result = incident([revision(decision_available_at=NOW - timedelta(minutes=20))])
    assert (result.points, result.active_mature_qualified) == (0, False)
    before = ObservationCutoff(NOW - timedelta(minutes=30), 3)
    assert incident([revision()], cutoff=before).points == 0
    assert incident([revision()], cutoff=ObservationCutoff(before.at, 4)).points == 6


def test_retraction_is_immediate_on_receipt_without_positive_maturity_delay():
    retraction = revision(
        receipt_id="revision-2",
        revision=2,
        before_conclusion="fraud",
        conclusion="legitimate",
        first_observed_at=NOW - timedelta(minutes=15),
        decision_available_at=NOW + timedelta(days=1),
        ingestion_sequence=4,
        audit_reference=2,
    )
    result = incident([revision(), retraction])
    assert (result.points, result.active_mature_qualified, result.active_count) == (0, False, 0)
    assert incident([revision(), replace(retraction, first_observed_at=NOW, ingestion_sequence=100)]).points == 6


def test_latest_pending_positive_revision_does_not_fall_back_to_older_mature_one():
    retraction = revision(
        receipt_id="revision-2",
        revision=2,
        before_conclusion="fraud",
        conclusion="legitimate",
        first_observed_at=NOW - timedelta(minutes=25),
        decision_available_at=NOW - timedelta(minutes=25),
        ingestion_sequence=4,
        audit_reference=2,
    )
    positive = revision(
        receipt_id="revision-3",
        revision=3,
        before_conclusion="legitimate",
        first_observed_at=NOW - timedelta(minutes=10),
        decision_available_at=NOW - timedelta(minutes=10),
        ingestion_sequence=5,
        audit_reference=3,
    )
    assert incident([positive, revision(), retraction]).points == 0


def test_gap_in_available_revision_history_is_unknown_and_conclusion_conflict_invalid():
    gap = revision(
        receipt_id="revision-3",
        revision=3,
        before_conclusion="legitimate",
        first_observed_at=NOW - timedelta(minutes=45),
        decision_available_at=NOW - timedelta(minutes=45),
        ingestion_sequence=4,
        audit_reference=3,
    )
    result = incident([revision(), gap])
    assert (result.points, result.active_mature_qualified, result.incomplete_incidents) == (0, None, 1)
    conflict = replace(gap, revision=2)
    with pytest.raises(ValueError, match="discontinuous_case"):
        incident([revision(), conflict])


@pytest.mark.parametrize(
    "updates", [dict(reports=[]), dict(settlements=[]), dict(reports=[report(payment_id="other")])]
)
def test_report_or_prior_settled_payment_cannot_be_replaced_by_a_case_conclusion(updates):
    assert incident([revision()], **updates).points == 0


def test_late_owner_report_or_future_settlement_is_unavailable_even_when_backdated():
    assert incident([revision()], reports=[report(first_observed_at=NOW + timedelta(days=1))]).points == 0
    late = SettlementReceipt("world", replace(transfer(1), observed_at=NOW + timedelta(days=1)), 1, 2, 1, 2, 3)
    assert incident([revision()], settlements=[late]).points == 0


def test_future_case_revision_and_current_instruction_are_excluded():
    late = revision(first_observed_at=NOW + timedelta(days=1), decision_available_at=NOW + timedelta(days=1))
    assert incident([late]).points == 0
    assert incident([revision(payment_id="current")]).points == 0


def test_incomplete_incident_visibility_remains_unknown_and_adds_no_points():
    snapshot = IncidentSourceSnapshot("incidents", "world", "payee", CUTOFF, False)
    result = incident([revision()], snapshot=snapshot)
    assert (result.points, result.active_mature_qualified) == (0, None)
    result = project_incident_risk(
        [], [], [], receiver_account_id="payee", candidate_instruction_id="current", cutoff=CUTOFF, source=None
    )
    assert (result.points, result.active_mature_qualified) == (0, None)


def test_duplicate_case_replay_and_conflicting_immutable_revision():
    assert incident([revision(), revision()]).active_count == 1
    with pytest.raises(ValueError, match="conflicting_immutable"):
        incident([revision(), replace(revision(), conclusion="legitimate")])


def test_structured_false_positive_is_preserved_without_consulting_lawful_truth():
    # The same mistaken upstream records must yield the same risk as genuine
    # evidence. Filtering this record with evaluator truth would hide harm.
    assert incident([revision()]).points == 6
    with pytest.raises(TypeError):
        revision(evaluator_truth="lawful")
    with pytest.raises(ValueError, match="typed_public"):
        incident([{"conclusion": "fraud", "truth": "APP"}])


def test_opaque_identifier_renaming_does_not_change_incident_risk():
    renamed = replace(revision(), incident_id="new-case", receipt_id="opaque", owner_report_id="new-report")
    assert incident([renamed], reports=[replace(report(), report_id="new-report")]) == incident([revision()])
