"""Real PostgreSQL contention through the authenticated command boundary."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import close_old_connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from bank.credit_models import CreditJournal
from bank.models import Account, World


class CreditConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("concurrent-credit")
        self.owner.groups.add(
            Group.objects.get_or_create(name="researcher")[0], Group.objects.get_or_create(name="analyst")[0]
        )
        self.world = World.objects.create(name="contention", clock=datetime(2026, 9, 30, 6, tzinfo=timezone.utc))
        self.account = Account.objects.create(world=self.world, owner=self.owner, name="Cash", balance=20000000)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.card = self.client.post(
            "/api/credit/",
            {"account": str(self.account.pk), "limit_minor": "10000000", "idempotency_key": "offer"},
            format="json",
        ).data
        self.url = f"/api/credit/{self.card['id']}/commands/"
        self.client.post(self.url, {"command": "accept", "idempotency_key": "accept"}, format="json")
        self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": 14400}, format="json")

    def race(self, *bodies):
        barrier = Barrier(len(bodies))
        actor_id = self.owner.pk

        def send(body):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(get_user_model().objects.get(pk=actor_id))
                barrier.wait(timeout=10)
                response = client.post(self.url, body, format="json")
                return response.status_code, response.data
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
            return list(pool.map(send, bodies))

    def assert_balanced(self):
        for journal in CreditJournal.objects.filter(facility_id=self.card["id"]):
            self.assertEqual(sum(line["delta_minor"] for line in journal.payload["book"]), 0)

    def test_two_spends_cannot_overdraw_last_available_limit(self):
        bodies = [
            {
                "command": "spend",
                "idempotency_key": key,
                "operation_kind": "purchase",
                "merchant": "demo-shop",
                "amount_minor": "6000000",
            }
            for key in ("a", "b")
        ]
        with patch(
            "bank.credit_service.evaluate_instruction",
            return_value={"event": {}, "assessment": {}, "policy": {"action": "allow"}},
        ):
            results = self.race(*bodies)
        self.assertEqual(sorted(status for status, _ in results), [200, 200])
        from bank.credit_models import CreditInstruction

        self.assertEqual(CreditInstruction.objects.filter(facility_id=self.card["id"], state="declined").count(), 1)
        card = self.client.get(f"/api/credit/{self.card['id']}/").data
        self.assertEqual(card["principal_minor"], "6000000")
        self.assertEqual(card["available_minor"], "4000000")
        self.assert_balanced()

    def test_simultaneous_retry_draws_once(self):
        body = {
            "command": "spend",
            "idempotency_key": "same",
            "operation_kind": "purchase",
            "merchant": "demo-shop",
            "amount_minor": "100000",
        }
        results = self.race(body, body)
        self.assertEqual([status for status, _ in results], [200, 200])
        card = self.client.get(f"/api/credit/{self.card['id']}/").data
        self.assertEqual(card["principal_minor"], "100000")
        self.assertEqual(len(card["operations"]), 1)
        self.assert_balanced()

    def test_two_refunds_cannot_exceed_original(self):
        spent = self.client.post(
            self.url,
            {
                "command": "spend",
                "idempotency_key": "buy",
                "operation_kind": "purchase",
                "merchant": "demo-shop",
                "amount_minor": "100000",
            },
            format="json",
        ).data
        operation = spent["operations"][0]["id"]
        results = self.race(
            *[
                {"command": "refund", "idempotency_key": key, "operation_id": operation, "amount_minor": "60000"}
                for key in ("refund-a", "refund-b")
            ]
        )
        self.assertEqual(sorted(status for status, _ in results), [200, 400])
        self.assertEqual(self.client.get(f"/api/credit/{self.card['id']}/").data["principal_minor"], "40000")
        self.assert_balanced()

    def test_confirm_cancel_race_has_one_terminal_outcome(self):
        with patch(
            "bank.credit_service.evaluate_instruction",
            return_value={
                "event": {},
                "assessment": {},
                "policy": {"action": "confirm", "requires_confirmation": True},
            },
        ):
            spent = self.client.post(
                self.url,
                {
                    "command": "spend",
                    "idempotency_key": "pending",
                    "operation_kind": "purchase",
                    "merchant": "demo-shop",
                    "amount_minor": "100000",
                },
                format="json",
            ).data
        operation = spent["operations"][0]["id"]
        results = self.race(
            *[
                {"command": action, "idempotency_key": action, "operation_id": operation}
                for action in ("confirm", "cancel")
            ]
        )
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        card = self.client.get(f"/api/credit/{self.card['id']}/").data
        self.assertEqual(card["reserved_minor"], "0")
        self.assertIn(card["operations"][0]["state"], ("settled", "cancelled"))
        self.assertEqual(card["principal_minor"], "100000" if card["operations"][0]["state"] == "settled" else "0")
        self.assert_balanced()

    def test_two_cash_refunds_cannot_overdraw_physical_position(self):
        spent = self.client.post(
            self.url,
            {"command": "spend", "idempotency_key": "cash", "operation_kind": "cash", "amount_minor": "100000"},
            format="json",
        )
        self.assertEqual(spent.status_code, 200, spent.content)
        self.assertEqual(spent.data["cash_position_minor"], "100000")
        operation = spent.data["operations"][0]["id"]
        results = self.race(
            *[
                {"command": "refund", "idempotency_key": key, "operation_id": operation, "amount_minor": "60000"}
                for key in ("cash-refund-a", "cash-refund-b")
            ]
        )
        self.assertEqual(sorted(status for status, _ in results), [200, 400])
        card = self.client.get(f"/api/credit/{self.card['id']}/").data
        self.assertEqual(card["principal_minor"], "40000")
        self.assertEqual(card["cash_position_minor"], "40000")
        self.assertEqual(card["fees_minor"], "33000")
        self.assert_balanced()

    def test_repayment_and_spend_cannot_create_negative_capacity_or_cash(self):
        with patch(
            "bank.credit_service.evaluate_instruction",
            return_value={"event": {}, "assessment": {}, "policy": {"action": "allow"}},
        ):
            initial = self.client.post(
                self.url,
                {
                    "command": "spend",
                    "idempotency_key": "initial",
                    "operation_kind": "purchase",
                    "merchant": "demo-shop",
                    "amount_minor": "9000000",
                },
                format="json",
            )
            self.assertEqual(initial.status_code, 200)
            results = self.race(
                {"command": "repay", "idempotency_key": "repay", "amount_minor": "1000000"},
                {
                    "command": "spend",
                    "idempotency_key": "last",
                    "operation_kind": "purchase",
                    "merchant": "demo-shop",
                    "amount_minor": "2000000",
                },
            )
        self.assertEqual(results[0][0], 200)
        self.assertEqual(results[1][0], 200)
        card = self.client.get(f"/api/credit/{self.card['id']}/").data
        from bank.credit_models import CreditInstruction

        final_spend = CreditInstruction.objects.get(facility_id=self.card["id"], body__idempotency_key="last")
        self.assertEqual(card["principal_minor"], "10000000" if final_spend.state == "settled" else "8000000")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19000000")
        self.assert_balanced()
