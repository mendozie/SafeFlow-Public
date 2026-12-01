from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from bank import credit_engine
from bank.credit_models import CreditFacility, CreditInstruction
from bank.models import Account, World


class CreditAnalystTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("case-owner")
        self.analyst = get_user_model().objects.create_user("case-analyst")
        self.analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        at = datetime(2026, 9, 30, tzinfo=timezone.utc)
        world = World.objects.create(name="cases", clock=at)
        account = Account.objects.create(world=world, owner=self.owner, name="cash", balance=0)
        card = CreditFacility.objects.create(
            world=world,
            owner=self.owner,
            account=account,
            created_at=at,
            state=credit_engine.new_facility(10000000, at),
            body={},
            idempotency_key="card",
        )
        self.instruction = CreditInstruction.objects.create(
            facility=card,
            body={"operation_kind": "purchase", "amount_minor": "10000"},
            created_at=at,
            state="settled",
            event={"observed": True},
            assessment={"score": 0.6},
            policy={"action": "allow"},
        )
        self.client = APIClient()
        self.client.force_authenticate(self.analyst)
        self.url = f"/api/credit/cases/{self.instruction.pk}/"

    def test_conclusion_has_independent_append_only_revision_and_retry(self):
        body = {"conclusion": "fraud", "note": "Учебная проверка", "expected_revision": 0, "idempotency_key": "note-1"}
        r = self.client.put(self.url, body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["case"]["revision"], 1)
        self.assertEqual(self.client.put(self.url, body, format="json").status_code, 200)
        stale = {**body, "conclusion": "legitimate", "idempotency_key": "note-2"}
        self.assertEqual(self.client.put(self.url, stale, format="json").status_code, 409)
        self.instruction.refresh_from_db()
        self.assertEqual(self.instruction.assessment, {"score": 0.6})
        self.assertEqual(self.instruction.state, "settled")
        self.assertEqual(self.client.get("/api/credit/cases/").data[0]["case"]["conclusion"], "fraud")

    def test_client_cannot_write_analyst_truth(self):
        self.client.force_authenticate(self.owner)
        r = self.client.put(
            self.url, {"conclusion": "fraud", "note": "", "expected_revision": 0, "idempotency_key": "x"}, format="json"
        )
        self.assertEqual(r.status_code, 403)

    def test_malformed_unknown_and_noninteger_revision_leave_case_unchanged(self):
        from bank.credit_models import CreditCaseNote

        valid = {"conclusion": "legitimate", "note": "", "expected_revision": 0, "idempotency_key": "invalid"}
        for body in (
            [],
            [valid],
            {**valid, "assessment": {}},
            {**valid, "expected_revision": True},
            {**valid, "expected_revision": "0"},
        ):
            with self.subTest(body=body):
                response = self.client.put(self.url, body, format="json")
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(CreditCaseNote.objects.count(), 0)
        self.instruction.refresh_from_db()
        self.assertEqual(self.instruction.assessment, {"score": 0.6})
        self.assertEqual(self.instruction.state, "settled")

    def test_case_history_is_database_immutable(self):
        from django.db import DatabaseError, transaction

        from bank.credit_models import CreditCaseNote

        body = {"conclusion": "legitimate", "note": "Original", "expected_revision": 0, "idempotency_key": "immutable"}
        self.assertEqual(self.client.put(self.url, body, format="json").status_code, 200)
        note = CreditCaseNote.objects.get(instruction=self.instruction)
        with self.assertRaises(DatabaseError), transaction.atomic():
            CreditCaseNote.objects.filter(pk=note.pk).update(body={**body, "conclusion": "fraud"})
        with self.assertRaises(DatabaseError), transaction.atomic():
            CreditCaseNote.objects.filter(pk=note.pk).delete()
        response = self.client.get(self.url)
        self.assertEqual(response.data["case"]["revision"], 1)
        self.assertEqual(response.data["case"]["conclusion"], "legitimate")
        self.assertEqual(len(response.data["case_history"]), 1)
