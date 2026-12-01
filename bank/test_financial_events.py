"""Public journal causality and immutable evidence tests."""

from datetime import datetime, timedelta, timezone

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.test import TestCase

from bank.financial_events import history, record
from bank.financial_models import FinancialEvent
from bank.models import Account, World


class FinancialEventsTests(TestCase):
    def setUp(self):
        self.at = datetime(2026, 9, 30, tzinfo=timezone.utc)
        self.owner = get_user_model().objects.create_user("events-owner")
        self.world = World.objects.create(name="events", clock=self.at)
        self.account = Account.objects.create(world=self.world, owner=self.owner, name="Cash", balance=500)

    def put(self, key, **values):
        return record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.account.pk),
            event_key=key,
            at=values.pop("at", self.at),
            kind="cash_inflow",
            amount_minor=500,
            payload=values.pop("payload", {"inflow_type": "unknown"}),
            **values,
        )

    def test_exact_repeat_is_once_but_changed_observation_is_rejected(self):
        first = self.put("a")
        self.assertEqual(self.put("a").pk, first.pk)
        with self.assertRaisesMessage(ValueError, "financial_event_conflict"):
            self.put("a", payload={"inflow_type": "salary"})
        self.assertEqual(FinancialEvent.objects.count(), 1)

    def test_prefix_uses_time_and_sequence_and_excludes_other_owner(self):
        first = self.put("a")
        second = self.put("b")
        self.put("future", at=self.at + timedelta(seconds=1))
        other = get_user_model().objects.create_user("other-events")
        record(
            world=self.world,
            owner_id=other.pk,
            account_id="other",
            event_key="other",
            at=self.at,
            kind="opening",
            amount_minor=999,
        )
        rows = history(self.world, self.owner.pk, self.at, before_sequence=second.pk)
        self.assertEqual([row["event_id"] for row in rows], [str(first.pk)])
        self.assertEqual(rows[0]["payload"]["inflow_type"], "unknown")
        self.assertEqual(rows[0]["amount_minor"], 500)

    def test_hidden_labels_and_invalid_money_cannot_enter_public_journal(self):
        with self.assertRaisesMessage(ValueError, "unknown_financial_payload"):
            self.put("truth", payload={"fraud": True})
        with self.assertRaises(ValueError):
            record(
                world=self.world,
                owner_id=self.owner.pk,
                account_id="cash",
                event_key="negative",
                at=self.at,
                kind="cash_inflow",
                amount_minor=-1,
            )
        self.assertEqual(FinancialEvent.objects.count(), 0)

    def test_stored_observation_cannot_be_rewritten_or_deleted(self):
        row = self.put("a")
        with self.assertRaises(DatabaseError), transaction.atomic():
            FinancialEvent.objects.filter(pk=row.pk).update(amount_minor=1)
        with self.assertRaises(DatabaseError), transaction.atomic():
            FinancialEvent.objects.filter(pk=row.pk).delete()
