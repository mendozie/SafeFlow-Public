"""RR-B source controls run only through explicit dedicated PostgreSQL settings."""

import json
import os
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from bank.financial_models import FinancialEvent
from bank.models import Account, AuditEntry, Journal, Ledger, World
from scripts.phase4.receiver_information import (
    IncidentSourceSnapshot,
    SettlementReceipt,
    project_incident_risk,
    project_receiver_risk,
)
from scripts.phase4.receiver_information_bank import capture_case_revision, capture_owner_report, capture_settlement
from scripts.phase4.receiver_observation_v1 import ObservationCutoff, ReceiverSourceSnapshot

if not (
    os.environ.get("SAFEFLOW_RR_B_QUALIFICATION") == "1"
    and settings.DATABASES["default"]["NAME"] == "rr_receiver_information"
    and settings.DATABASES["default"]["TEST"]["NAME"] == "test_rr_receiver_information"
    and str(settings.DATABASES["default"]["PORT"]) == "55526"
):
    raise ValueError("dedicated_receiver_qualification_database_required")

NOW = datetime(2026, 10, 13, 12, tzinfo=timezone.utc)


class ReceiverBankProofTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner", password="synthetic-password")
        self.payee = get_user_model().objects.create_user("payee", password="synthetic-password")
        self.world = World.objects.create(name="RR01 tiny public-source", clock=NOW - timedelta(hours=4))
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="Source", balance=100000)
        self.target = Account.objects.create(world=self.world, owner=self.payee, name="Target", balance=10000)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def transfer(self):
        response = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "100",
                "idempotency_key": str(uuid.uuid4()),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        if response.data["state"] != "settled":
            response = self.client.post(f"/api/transfers/{response.data['id']}/confirm/", {}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["state"], "settled")
        return response.data["id"]

    def capture(self, payment_id, **updates):
        return capture_settlement(
            payment_id,
            **(
                dict(
                    world_id=str(self.world.pk),
                    available_at=NOW - timedelta(hours=3),
                    ingestion_sequence=1,
                    financial_cutoff_pk=FinancialEvent.objects.latest("pk").pk + 1,
                )
                | updates
            ),
        )

    def test_real_settled_cross_owner_cash_has_exact_immutable_source_proof(self):
        payment_id = self.transfer()
        receipt = self.capture(payment_id)
        self.assertIsInstance(receipt, SettlementReceipt)
        self.assertEqual(receipt.settlement.amount_minor, 100)
        self.assertEqual(receipt.settlement.sender_account_id, str(self.source.pk))
        self.assertEqual(receipt.settlement.receiver_account_id, str(self.target.pk))
        self.assertEqual(sum(Ledger.objects.filter(payment_id=payment_id).values_list("delta", flat=True)), 0)

    def case_update(self, payment_id, conclusion, expected_revision):
        analyst, _ = get_user_model().objects.get_or_create(username="analyst")
        analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        self.client.force_authenticate(analyst)
        response = self.client.post(
            f"/api/analyst/payments/{payment_id}/case/",
            {
                "conclusion": conclusion,
                "note": "Private free text must never be a feature",
                "expected_revision": expected_revision,
                "change_id": str(uuid.uuid4()),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return AuditEntry.objects.filter(payment_id=payment_id, kind="case_updated").latest("pk")

    def test_owner_report_and_immutable_analyst_revision_qualify_on_explicit_receipt_clock(self):
        payment_id = self.transfer()
        settlement = self.capture(payment_id)
        owner_report = capture_owner_report(
            settlement,
            actor_id=self.owner.pk,
            report_id="report",
            evidence_reference="owner-evidence",
            reported_at=NOW - timedelta(hours=2),
            first_observed_at=NOW - timedelta(minutes=90),
            ingestion_sequence=2,
        )
        audit = self.case_update(payment_id, "fraud", None)
        receipt = capture_case_revision(
            audit.pk,
            world_id=str(self.world.pk),
            first_observed_at=NOW - timedelta(minutes=60),
            decision_available_at=NOW - timedelta(minutes=60),
            ingestion_sequence=3,
            owner_report=owner_report,
        )
        result = project_incident_risk(
            [receipt],
            [owner_report],
            [settlement],
            receiver_account_id=str(self.target.pk),
            candidate_instruction_id="current",
            cutoff=ObservationCutoff(NOW, 100),
            source=IncidentSourceSnapshot(
                "bank-incidents", str(self.world.pk), str(self.target.pk), ObservationCutoff(NOW, 100), True
            ),
        )
        self.assertEqual((result.points, result.active_mature_qualified), (6, True))
        witness_name = os.environ.get("SAFEFLOW_RR_B_WITNESS_NAME")
        if witness_name:
            if Path(witness_name).name != witness_name or not witness_name.endswith(".json"):
                raise ValueError("local_witness_basename_required")
            output = (
                Path(__file__).resolve().parents[2] / ".local/phase4/receiver-information-20261013-r1" / witness_name
            )
            evidence = {
                "schema": "rr01-postgresql-source-witness.v1",
                "date": "13-10-2026",
                "scope": "dedicated PostgreSQL transactional test fixture; rolled back after assertion",
                "source_kind": "postgresql",
                "settlement_receipt": asdict(settlement),
                "owner_report_receipt": asdict(owner_report),
                "case_revision_receipt": asdict(receipt),
                "projected_incident": asdict(result),
                "raw_ledger": list(Ledger.objects.filter(payment_id=payment_id).values("id", "account_id", "delta")),
                "raw_settled_journal": list(
                    Journal.objects.filter(payment_id=payment_id, kind="settled").values("id", "at", "kind")
                ),
                "raw_cash": list(
                    FinancialEvent.objects.filter(instruction_id=payment_id).values(
                        "id", "world_id", "account_id", "at", "kind", "amount_minor", "payload"
                    )
                ),
                "raw_case_audit": {
                    "id": audit.pk,
                    "world_id": str(audit.world_id),
                    "payment_id": payment_id,
                    "kind": audit.kind,
                    "at": audit.at,
                    "payload": audit.payload,
                },
            }
            with output.open("x", encoding="utf-8") as stream:
                json.dump(evidence, stream, indent=2, default=str)

    def test_saved_ingestion_pk_excludes_backdated_settlement(self):
        payment_id = self.transfer()
        with self.assertRaisesRegex(ValueError, "saved_ingestion_cutoff"):
            self.capture(payment_id, financial_cutoff_pk=1)

    def test_pending_reserve_is_not_a_settlement_source(self):
        self.world.rule_config = {"enabled": ["new_recipient_amount.v1"], "amount_threshold_rub": 0.1}
        self.world.save(update_fields=["rule_config"])
        response = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "100",
                "idempotency_key": "pending",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["state"], "awaiting_confirmation")
        with self.assertRaisesRegex(ValueError, "actual_settled_money_proof"):
            capture_settlement(
                response.data["id"],
                world_id=str(self.world.pk),
                available_at=NOW,
                ingestion_sequence=1,
                financial_cutoff_pk=100000,
            )

    def test_other_world_and_nonowner_report_are_rejected(self):
        payment_id = self.transfer()
        with self.assertRaisesRegex(ValueError, "world_mismatch"):
            self.capture(payment_id, world_id=str(uuid.uuid4()))
        settlement = self.capture(payment_id)
        with self.assertRaisesRegex(ValueError, "owner_report_required"):
            capture_owner_report(
                settlement,
                actor_id=self.payee.pk,
                report_id="other-report",
                evidence_reference="x",
                reported_at=NOW - timedelta(hours=2),
                first_observed_at=NOW - timedelta(minutes=90),
                ingestion_sequence=2,
            )

    def test_case_current_conclusion_cannot_rewrite_past_immutable_revision(self):
        payment_id = self.transfer()
        first = self.case_update(payment_id, "fraud", None)
        self.case_update(payment_id, "legitimate", 1)
        receipt = capture_case_revision(
            first.pk,
            world_id=str(self.world.pk),
            first_observed_at=NOW,
            decision_available_at=NOW,
            ingestion_sequence=3,
        )
        self.assertEqual((receipt.revision, receipt.conclusion), (1, "fraud"))
        self.assertEqual(receipt.source_recorded_at, first.at)
        self.assertNotIn("Private free text", repr(receipt))

    def test_ledger_journal_financial_and_case_audit_are_database_immutable(self):
        payment_id = self.transfer()
        audit = self.case_update(payment_id, "fraud", None)
        attempts = (
            (Ledger.objects.filter(payment_id=payment_id), {"delta": 999}),
            (Journal.objects.filter(payment_id=payment_id, kind="settled"), {"kind": "reserve"}),
            (FinancialEvent.objects.filter(instruction_id=payment_id), {"amount_minor": 999}),
            (AuditEntry.objects.filter(pk=audit.pk), {"payload": {"after": "truth"}}),
        )
        for queryset, updates in attempts:
            with self.subTest(table=queryset.model.__name__), self.assertRaises(DatabaseError), transaction.atomic():
                queryset.update(**updates)

    def test_ten_actual_settled_donors_and_ninety_percent_onward_match_literal_risk(self):
        payment_ids = []
        for index in range(10):
            donor = get_user_model().objects.create_user(f"donor-{index}")
            source = Account.objects.create(world=self.world, owner=donor, name="Donor", balance=1000)
            self.client.force_authenticate(donor)
            response = self.client.post(
                "/api/transfers/",
                {
                    "source": str(source.pk),
                    "target": str(self.target.pk),
                    "amount_minor": "100",
                    "idempotency_key": f"donation-{index}",
                },
                format="json",
            )
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data["state"], "settled", response.data)
            payment_ids.append(response.data["id"])
        sink_owner = get_user_model().objects.create_user("sink-owner")
        sink = Account.objects.create(world=self.world, owner=sink_owner, name="Sink", balance=0)
        self.client.force_authenticate(self.payee)
        onward = self.client.post(
            "/api/transfers/",
            {"source": str(self.target.pk), "target": str(sink.pk), "amount_minor": "900", "idempotency_key": "onward"},
            format="json",
        )
        self.assertEqual(onward.status_code, 201, onward.data)
        self.assertEqual(onward.data["state"], "settled", onward.data)
        payment_ids.append(onward.data["id"])
        receipts = [
            self.capture(payment_id, ingestion_sequence=index + 1) for index, payment_id in enumerate(payment_ids)
        ]
        cutoff = ObservationCutoff(NOW, 100)
        snapshot = ReceiverSourceSnapshot(
            "bank-settlements",
            str(self.world.pk),
            str(self.target.pk),
            cutoff,
            NOW - timedelta(days=30),
            True,
            "bank_account",
            True,
            str(self.world.pk),
        )
        result = project_receiver_risk(
            [receipt.settlement for receipt in receipts],
            receiver_account_id=str(self.target.pk),
            candidate_instruction_id="current",
            cutoff=cutoff,
            source=snapshot,
        )
        self.assertEqual((result.points, result.many_distinct_incoming, result.fast_onward), (2, True, True))
        self.assertEqual((result.distinct_incoming, result.incoming_minor, result.outgoing_minor), (10, 1000, 900))
