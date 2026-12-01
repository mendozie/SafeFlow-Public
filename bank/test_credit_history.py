"""Database enforcement of the append-only credit evidence boundary."""

from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.test import TestCase

from bank import credit_engine
from bank.credit_models import CreditCommand, CreditFacility, CreditInstruction, CreditJournal
from bank.models import Account, World


class CreditHistoryTests(TestCase):
    def setUp(self):
        at = datetime(2026, 9, 30, tzinfo=timezone.utc)
        owner = get_user_model().objects.create_user("history-owner")
        world = World.objects.create(name="history", clock=at)
        account = Account.objects.create(world=world, owner=owner, name="Cash", balance=0)
        self.card = CreditFacility.objects.create(
            world=world,
            owner=owner,
            account=account,
            state=credit_engine.new_facility(10000000, at),
            created_at=at,
            idempotency_key="offer",
            body={},
        )
        self.journal = CreditJournal.objects.create(
            facility=self.card, revision=1, at=at, kind="accepted", payload={"entries": [], "book": []}
        )
        self.command = CreditCommand.objects.create(
            facility=self.card, actor=owner, idempotency_key="accept", body={"command": "accept"}, at=at
        )
        self.instruction = CreditInstruction.objects.create(
            facility=self.card,
            body={"amount_minor": "100"},
            state="awaiting_confirmation",
            created_at=at,
            event={"amount_minor": 100},
            assessment={"score": 0.5},
            policy={"action": "verify"},
        )

    def test_journal_and_command_cannot_be_rewritten_or_deleted(self):
        for model, pk in ((CreditJournal, self.journal.pk), (CreditCommand, self.command.pk)):
            with self.subTest(model=model.__name__, action="update"):
                with self.assertRaises(DatabaseError), transaction.atomic():
                    model.objects.filter(pk=pk).update(at=datetime(2027, 1, 1, tzinfo=timezone.utc))
            with self.subTest(model=model.__name__, action="delete"):
                with self.assertRaises(DatabaseError), transaction.atomic():
                    model.objects.filter(pk=pk).delete()

    def test_instruction_state_can_change_but_decision_snapshot_is_permanent(self):
        CreditInstruction.objects.filter(pk=self.instruction.pk).update(state="confirmed")
        self.instruction.refresh_from_db()
        self.assertEqual(self.instruction.state, "confirmed")
        for patch in ({"assessment": {"score": 0}}, {"event": {}}, {"policy": {"action": "allow"}}, {"body": {}}):
            with self.subTest(patch=patch):
                with self.assertRaises(DatabaseError), transaction.atomic():
                    CreditInstruction.objects.filter(pk=self.instruction.pk).update(**patch)
        with self.assertRaises(DatabaseError), transaction.atomic():
            CreditInstruction.objects.filter(pk=self.instruction.pk).delete()
