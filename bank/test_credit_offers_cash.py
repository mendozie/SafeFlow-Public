"""Accepted offer limits and the separate educational cash position."""

from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from bank.credit_models import CreditCashPosition, CreditJournal
from bank.models import Account, World


class CreditOffersCashTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("offers-cash-owner")
        self.owner.groups.add(
            Group.objects.get_or_create(name="researcher")[0], Group.objects.get_or_create(name="analyst")[0]
        )
        self.world = World.objects.create(name="offers cash", clock=datetime(2026, 9, 30, 6, tzinfo=timezone.utc))
        self.account = Account.objects.create(world=self.world, owner=self.owner, name="Cash", balance=20000000)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def offer(self, limit="10000000", key="offer"):
        return self.client.post(
            "/api/credit/",
            {"account": str(self.account.pk), "limit_minor": limit, "idempotency_key": key},
            format="json",
        )

    def command(self, card, kind, key, **values):
        return self.client.post(
            f"/api/credit/{card['id']}/commands/", {"command": kind, "idempotency_key": key, **values}, format="json"
        )

    def advance(self, seconds):
        result = self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": seconds}, format="json")
        self.assertEqual(result.status_code, 200, result.content)

    def active_card(self):
        result = self.offer()
        self.assertEqual(result.status_code, 201, result.content)
        card = result.data
        self.assertEqual(self.command(card, "accept", "accept").status_code, 200)
        self.advance(14400)
        return self.client.get(f"/api/credit/{card['id']}/").data

    def test_only_predefined_offers_can_be_accepted_and_increased(self):
        rejected = self.offer("9999999999999", "unsupported")
        self.assertEqual(rejected.status_code, 400)
        card = self.active_card()
        self.assertEqual(card["increase_offers_minor"], ["15000000", "20000000", "25000000"])
        terms = self.client.get("/api/credit/terms/").data
        self.assertEqual(terms["offer_limit_minor"], "10000000")
        self.assertEqual(terms["increase_offers_minor"], ["15000000", "20000000", "25000000"])
        bad = self.command(card, "increase", "bad-increase", limit_minor="21000000")
        self.assertEqual(bad.status_code, 400)
        increased = self.command(card, "increase", "increase", limit_minor="15000000")
        self.assertEqual(increased.status_code, 200, increased.content)
        self.assertEqual(increased.data["released_limit_minor"], "10000000")
        self.assertEqual(increased.data["increase_offers_minor"], [])
        self.advance(14400)
        ready = self.client.get(f"/api/credit/{card['id']}/").data
        self.assertEqual(ready["released_limit_minor"], "15000000")
        self.assertEqual(ready["increase_offers_minor"], ["20000000", "25000000"])

    def test_withdrawal_has_own_cash_position_and_refunds_reverse_it_once(self):
        card = self.active_card()
        self.assertEqual(card.get("cash_position_minor"), "0")
        spent = self.command(card, "spend", "withdraw", operation_kind="cash", amount_minor="100000")
        self.assertEqual(spent.status_code, 200, spent.content)
        self.assertEqual(spent.data["cash_position_minor"], "100000")
        self.assertEqual(spent.data["principal_minor"], "100000")
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, 20000000)
        again = self.command(card, "spend", "withdraw", operation_kind="cash", amount_minor="100000")
        self.assertEqual(again.data["cash_position_minor"], "100000")
        operation = spent.data["operations"][0]["id"]
        refund = self.command(card, "refund", "partial", operation_id=operation, amount_minor="40000")
        self.assertEqual(refund.status_code, 200, refund.content)
        self.assertEqual(refund.data["cash_position_minor"], "60000")
        self.assertEqual(refund.data["principal_minor"], "60000")
        self.assertEqual(refund.data["fees_minor"], "33000")
        paid = self.command(card, "repay", "pay", amount_minor="93000")
        self.assertEqual(paid.data["full_payoff_minor"], "0")
        refunded = self.command(card, "refund", "remaining", operation_id=operation, amount_minor="60000")
        self.assertEqual(refunded.status_code, 200, refunded.content)
        self.assertEqual(refunded.data["cash_position_minor"], "0")
        self.assertEqual(refunded.data["full_payoff_minor"], "0")
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, 19967000)
        self.assertEqual(
            self.command(card, "refund", "remaining", operation_id=operation, amount_minor="60000").data[
                "cash_position_minor"
            ],
            "0",
        )
        journals = CreditJournal.objects.filter(facility_id=card["id"])
        for journal in journals:
            self.assertEqual(sum(line["delta_minor"] for line in journal.payload["book"]), 0)
        book = journals.get(kind="spend").payload["book"]
        self.assertTrue(
            any(line["account"].startswith("cash_position:") and line["delta_minor"] == -100000 for line in book)
        )
        self.assertFalse(any(line["account"] == "external_settlement" for line in book))

    def test_cash_refund_cannot_overdraw_position_or_partially_change_credit(self):
        card = self.active_card()
        spent = self.command(card, "spend", "withdraw", operation_kind="cash", amount_minor="100000")
        self.assertEqual(spent.status_code, 200, spent.content)
        operation = spent.data["operations"][0]["id"]
        # Existing physical cash usage is an initial condition: it must not be
        # silently replenished by reversing the original withdrawal.
        CreditCashPosition.objects.filter(world=self.world, owner=self.owner).update(balance_minor=30000)
        before = self.client.get(f"/api/credit/{card['id']}/").data
        response = self.command(card, "refund", "short-refund", operation_id=operation, amount_minor="40000")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("insufficient_cash_position", str(response.data))
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").data, before)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, 20000000)

    def test_cash_position_is_scoped_to_world_and_owner(self):
        card = self.active_card()
        other = get_user_model().objects.create_user("other-cash-owner")
        CreditCashPosition.objects.create(world=self.world, owner=other, balance_minor=88888)
        other_world = World.objects.create(name="other cash", clock=self.world.clock)
        CreditCashPosition.objects.create(world=other_world, owner=self.owner, balance_minor=77777)
        result = self.command(card, "spend", "withdraw", operation_kind="cash", amount_minor="100000")
        self.assertEqual(result.data["cash_position_minor"], "100000")
        self.assertEqual(CreditCashPosition.objects.get(world=self.world, owner=other).balance_minor, 88888)
        self.assertEqual(CreditCashPosition.objects.get(world=other_world, owner=self.owner).balance_minor, 77777)
