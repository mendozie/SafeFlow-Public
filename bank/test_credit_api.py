"""Credit product acceptance through HTTP on PostgreSQL."""

from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import Account, World


class CreditApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("credit-owner")
        self.world = World.objects.create(name="credit test", clock=datetime(2026, 9, 30, 6, tzinfo=timezone.utc))
        self.account = Account.objects.create(world=self.world, owner=self.owner, name="Cash", balance=20000000)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def offer(self):
        return self.client.post(
            "/api/credit/",
            {
                "account": str(self.account.pk),
                "limit_minor": "10000000",
                "idempotency_key": "offer-1",
            },
            format="json",
        ).data

    def command(self, card, command, key, **values):
        return self.client.post(
            f"/api/credit/{card['id']}/commands/",
            {
                "command": command,
                "idempotency_key": key,
                **values,
            },
            format="json",
        )

    def advance(self, seconds):
        self.owner.groups.add(Group.objects.get_or_create(name="researcher")[0])
        response = self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": seconds}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_offer_is_idempotent_and_does_not_create_cash(self):
        body = {"account": str(self.account.pk), "limit_minor": "10000000", "idempotency_key": "offer-1"}
        response = self.client.post("/api/credit/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["status"], "offered")
        self.assertEqual(response.data["available_minor"], "0")
        self.assertEqual(response.data["principal_minor"], "0")
        again = self.client.post("/api/credit/", body, format="json")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data["id"], response.data["id"])
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "20000000")

    def test_credit_transfer_draws_once_after_cooling_and_keeps_cash_account_nonnegative(self):
        recipient = get_user_model().objects.create_user("recipient")
        target = Account.objects.create(world=self.world, owner=recipient, name="Recipient", balance=0)
        card = self.offer()
        accepted = self.command(card, "accept", "accept-1")
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertEqual(accepted.data["available_minor"], "0")
        self.advance(4 * 3600)
        spend = self.command(
            card, "spend", "spend-1", operation_kind="transfer", amount_minor="100000", target=str(target.pk)
        )
        self.assertEqual(spend.status_code, 200, spend.content)
        self.assertEqual(spend.data["principal_minor"], "100000")
        self.assertEqual(spend.data["fees_minor"], "33000")
        self.assertEqual(spend.data["available_minor"], "9867000")
        again = self.command(
            card, "spend", "spend-1", operation_kind="transfer", amount_minor="100000", target=str(target.pk)
        )
        self.assertEqual(again.status_code, 200, again.content)
        self.client.force_authenticate(recipient)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "100000")
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "20000000")

    def test_quote_and_card_projection_expose_conditions_without_creating_debt(self):
        from bank.financial_models import FinancialEvent

        card = self.offer()
        count = FinancialEvent.objects.count()
        response = self.client.post(
            f"/api/credit/{card['id']}/quote/",
            {
                "operation_kind": "cash",
                "amount_minor": "1000000",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["fee_minor"], "60000")
        self.assertEqual(response.data["total_minor"], "1060000")
        self.assertEqual(response.data["annual_rate"], "48")
        self.assertFalse(response.data["grace_eligible"])
        for field in ("pending_limit_minor", "released_limit_minor", "full_payoff_minor"):
            self.assertIsInstance(card[field], str)
        self.assertIsNone(card["due_at"])
        self.assertEqual(card["operations"], [])
        self.assertEqual(FinancialEvent.objects.count(), count)
        self.assertEqual(self.client.get("/api/credit/terms/").data["version"], "educational-credit-v1")

    def test_unavailable_policy_returns_error_and_rolls_back_attempt(self):
        from bank.financial_models import FinancialEvent

        card = self.active_card()
        self.world.refresh_from_db()
        self.world.financial_policy = {"mode": "unavailable"}
        self.world.save(update_fields=["financial_policy"])
        count = FinancialEvent.objects.count()
        result = self.command(card, "spend", "unavailable", operation_kind="cash", amount_minor="100000")
        self.assertEqual(result.status_code, 503)
        self.assertEqual(FinancialEvent.objects.count(), count)
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").data["operations"], [])

    def active_card(self):
        card = self.offer()
        self.assertEqual(self.command(card, "accept", "accept").status_code, 200)
        self.advance(14400)
        return card

    def test_insufficient_credit_native_instruction_is_not_scored_even_when_model_is_unavailable(self):
        card = self.active_card()
        self.world.refresh_from_db()
        self.world.financial_policy = {
            "feature_schema": "financial-prefix179.v1",
            "mode": "ml",
            "strength": 1,
            "reaction": "verify",
            "enable_cash": True,
        }
        self.world.save(update_fields=["financial_policy"])
        response = self.command(
            card, "spend", "ineligible-native", operation_kind="purchase", amount_minor="20000000", merchant="demo-shop"
        )
        self.assertEqual(response.status_code, 200, response.data)
        operation = response.data["operations"][0]
        self.assertEqual(operation["state"], "declined")
        self.assertFalse(operation["assessment"]["financial_eligible"])
        self.assertIsNone(operation["assessment"]["score"])
        self.assertEqual(operation["assessment"]["execution_reason"], "insufficient_credit")
        self.assertEqual(operation["assessment"]["reason_codes"], [])
        self.assertEqual(operation["allowed_actions"], [])

    def test_repayment_uses_cash_and_refund_after_payoff_restores_cash_once(self):
        card = self.active_card()
        spend = self.command(
            card, "spend", "purchase", operation_kind="purchase", amount_minor="1000000", merchant="demo-shop"
        )
        self.assertEqual(spend.status_code, 200, spend.content)
        operation = spend.data["operations"][0]["id"]
        repaid = self.command(card, "repay", "repay", amount_minor="1000000")
        self.assertEqual(repaid.status_code, 200, repaid.content)
        self.assertEqual(repaid.data["principal_minor"], "0")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19000000")
        denied = self.command(card, "refund", "refund", operation_id=operation, amount_minor="200000")
        self.assertEqual(denied.status_code, 403)
        self.owner.groups.add(Group.objects.get_or_create(name="analyst")[0])
        refund = self.command(card, "refund", "refund", operation_id=operation, amount_minor="200000")
        self.assertEqual(refund.status_code, 200, refund.content)
        self.assertEqual(refund.data["principal_minor"], "0")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19200000")
        again = self.command(card, "refund", "refund", operation_id=operation, amount_minor="200000")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19200000")

    def test_linked_refund_after_closure_restores_cash_once_without_reopening_credit(self):
        card = self.active_card()
        spend = self.command(
            card, "spend", "purchase", operation_kind="purchase", amount_minor="1000000", merchant="demo-shop"
        )
        self.assertEqual(spend.status_code, 200, spend.content)
        operation = spend.data["operations"][0]["id"]
        self.assertEqual(self.command(card, "repay", "repay", amount_minor="1000000").status_code, 200)
        closed = self.command(card, "close", "close")
        self.assertEqual(closed.status_code, 200, closed.content)
        self.assertEqual(closed.data["status"], "closed")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19000000")
        self.owner.groups.add(Group.objects.get_or_create(name="analyst")[0])

        for _ in range(2):
            refund = self.command(card, "refund", "refund-after-close", operation_id=operation, amount_minor="200000")
            self.assertEqual(refund.status_code, 200, refund.content)
            self.assertEqual(refund.data["status"], "closed")
            self.assertEqual(refund.data["principal_minor"], "0")
            self.assertEqual(refund.data["full_payoff_minor"], "0")
            self.assertEqual(refund.data["available_minor"], "0")
            self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19200000")

        self.assertEqual(self.command(card, "unfreeze", "reopen").status_code, 400)
        self.assertEqual(
            self.command(
                card, "spend", "new-purchase", operation_kind="purchase", amount_minor="100", merchant="demo-shop"
            ).status_code,
            400,
        )
        exceeded = self.command(card, "refund", "exceeded", operation_id=operation, amount_minor="900000")
        self.assertEqual(exceeded.status_code, 400, exceeded.content)
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").data["status"], "closed")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "19200000")

    def test_confirmation_deadline_expires_reserve_without_creating_debt(self):
        card = self.active_card()
        evaluation = {"event": {}, "assessment": {}, "policy": {"action": "confirm", "requires_confirmation": True}}
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            response = self.command(
                card, "spend", "verify", operation_kind="purchase", amount_minor="1000000", merchant="demo-shop"
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["reserved_minor"], "1000000")
        self.assertEqual(response.data["principal_minor"], "0")
        self.assertEqual(response.data["operations"][0]["state"], "awaiting_confirmation")
        self.advance(600)
        result = self.client.get(f"/api/credit/{card['id']}/").data
        self.assertEqual(result["reserved_minor"], "0")
        self.assertEqual(result["principal_minor"], "0")
        self.assertEqual(result["operations"][0]["state"], "expired")

    def test_long_clock_jump_executes_hold_at_boundary_then_accrues_interest(self):
        card = self.active_card()
        evaluation = {"event": {}, "assessment": {}, "policy": {"action": "cool_off", "requires_confirmation": False}}
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            response = self.command(card, "spend", "held", operation_kind="cash", amount_minor="100000")
        self.assertEqual(response.data["reserved_minor"], "133000")
        self.advance(3 * 86400)
        result = self.client.get(f"/api/credit/{card['id']}/").data
        self.assertEqual(result["operations"][0]["state"], "settled")
        self.assertEqual(result["full_payoff_minor"], "133263")
        self.assertEqual(result["statements"][0]["principal_minor"], "0")
        self.advance(0)
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").data["full_payoff_minor"], "133263")

    def test_held_credit_cannot_draw_after_owner_is_deactivated(self):
        from datetime import timedelta

        from bank.credit_models import CreditFacility, CreditInstruction
        from bank.services import process_due

        card = self.active_card()
        evaluation = {"event": {}, "assessment": {}, "policy": {"action": "cool_off", "requires_confirmation": False}}
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            response = self.command(card, "spend", "held-inactive", operation_kind="cash", amount_minor="100000")
        self.assertEqual(response.data["reserved_minor"], "133000")
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])
        self.world.refresh_from_db()
        self.world.clock += timedelta(days=1)
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        facility = CreditFacility.objects.get(pk=card["id"])
        from bank.credit_api import card_data

        result = card_data(facility)
        self.assertEqual(CreditInstruction.objects.get(facility=facility).state, "declined")
        self.assertEqual(result["principal_minor"], "0")
        self.assertEqual(result["fees_minor"], "0")
        self.assertEqual(result["reserved_minor"], "0")
        self.assertEqual(result["cash_position_minor"], "0")

    def test_confirm_cancel_freeze_and_increase_preserve_available_old_limit(self):
        card = self.active_card()
        raised = self.command(card, "increase", "raise", limit_minor="25000000")
        self.assertEqual(raised.status_code, 200, raised.content)
        self.assertEqual(raised.data["available_minor"], "10000000")
        self.assertEqual(raised.data["pending_limit_minor"], "15000000")
        evaluation = {"event": {}, "assessment": {}, "policy": {"action": "confirm", "requires_confirmation": True}}
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            result = self.command(
                card, "spend", "pending", operation_kind="purchase", amount_minor="100000", merchant="demo-shop"
            )
        operation = result.data["operations"][0]["id"]
        confirmed = self.command(card, "confirm", "confirm", operation_id=operation)
        self.assertEqual(confirmed.status_code, 200, confirmed.content)
        self.assertEqual(confirmed.data["principal_minor"], "100000")
        self.assertEqual(
            self.command(card, "confirm", "confirm", operation_id=operation).data["principal_minor"], "100000"
        )
        self.assertEqual(self.command(card, "cancel", "cancel", operation_id=operation).status_code, 409)
        self.assertEqual(self.command(card, "freeze", "freeze").data["status"], "frozen")
        self.assertEqual(
            self.command(card, "spend", "blocked", operation_kind="cash", amount_minor="100").status_code, 400
        )
        self.assertEqual(self.command(card, "unfreeze", "unfreeze").data["status"], "active")
        self.assertEqual(self.command(card, "close", "close").status_code, 400)
        self.assertEqual(self.command(card, "repay", "payoff", amount_minor="100000").status_code, 200)
        self.assertEqual(self.command(card, "close", "close").data["status"], "closed")

    def test_ownership_invalid_fields_and_failed_cash_repayment_are_atomic(self):
        card = self.active_card()
        self.assertEqual(self.command(card, "accept", "bad", amount_minor="1").status_code, 400)
        self.assertEqual(
            self.command(card, "spend", "badkind", operation_kind="cash", amount_minor=10).status_code, 400
        )
        stranger = get_user_model().objects.create_user("stranger")
        self.client.force_authenticate(stranger)
        self.assertEqual(self.command(card, "freeze", "steal").status_code, 403)
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").status_code, 404)
        self.client.force_authenticate(self.owner)
        spent = self.command(
            card, "spend", "spend", operation_kind="purchase", amount_minor="1000000", merchant="demo-shop"
        )
        self.assertEqual(spent.status_code, 200)
        empty = Account.objects.create(world=self.world, owner=self.owner, name="Empty", kind="savings", balance=0)
        failed = self.command(card, "repay", "retryable", amount_minor="1000000", source=str(empty.pk))
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(self.client.get(f"/api/credit/{card['id']}/").data["principal_minor"], "1000000")
        success = self.command(card, "repay", "retryable", amount_minor="1000000")
        self.assertEqual(success.status_code, 200, success.content)
        conflict = self.command(card, "repay", "retryable", amount_minor="100")
        self.assertEqual(conflict.status_code, 409)

    def test_partial_payment_into_accrued_interest_posts_it_and_keeps_balanced_book(self):
        from bank.credit_models import CreditJournal

        card = self.active_card()
        spent = self.command(card, "spend", "cash", operation_kind="cash", amount_minor="100000")
        self.assertEqual(spent.status_code, 200)
        self.advance(2 * 86400)
        current = self.client.get(f"/api/credit/{card['id']}/").data
        self.assertEqual(current["full_payoff_minor"], "133263")
        result = self.command(card, "repay", "partial", amount_minor="133200")
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.data["full_payoff_minor"], "63")
        for journal in CreditJournal.objects.filter(facility_id=card["id"]):
            self.assertEqual(sum(line["delta_minor"] for line in journal.payload["book"]), 0)

    def test_transfer_refund_reverses_recipient_and_reduces_debt_without_reversing_fee(self):
        card = self.active_card()
        recipient = get_user_model().objects.create_user("refund-recipient")
        target = Account.objects.create(world=self.world, owner=recipient, name="Target", balance=0)
        spent = self.command(
            card, "spend", "transfer", operation_kind="transfer", amount_minor="100000", target=str(target.pk)
        )
        self.assertEqual(spent.status_code, 200, spent.content)
        operation = spent.data["operations"][0]["id"]
        analyst = get_user_model().objects.create_user("refund-analyst")
        analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        self.client.force_authenticate(analyst)
        result = self.command(card, "refund", "reverse", operation_id=operation, amount_minor="40000")
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.data["principal_minor"], "60000")
        self.assertEqual(result.data["fees_minor"], "33000")
        self.client.force_authenticate(recipient)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "60000")

    def test_cancellation_and_confirmed_hold_recheck_freeze_without_draw(self):
        card = self.active_card()
        evaluation = {"event": {}, "assessment": {}, "policy": {"action": "cool_off", "requires_confirmation": True}}
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            first = self.command(card, "spend", "held-one", operation_kind="cash", amount_minor="100000")
        op = first.data["operations"][0]["id"]
        cancelled = self.command(card, "cancel", "cancel-one", operation_id=op)
        self.assertEqual(cancelled.data["reserved_minor"], "0")
        with patch("bank.credit_service.evaluate_instruction", return_value=evaluation):
            second = self.command(card, "spend", "held-two", operation_kind="cash", amount_minor="100000")
        op = next(o["id"] for o in second.data["operations"] if o["state"] == "cooling_off")
        confirmed = self.command(card, "confirm", "confirm-two", operation_id=op)
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.data["reserved_minor"], "133000")
        self.command(card, "freeze", "frozen")
        self.advance(86400 * 2)
        result = self.client.get(f"/api/credit/{card['id']}/").data
        self.assertEqual(result["reserved_minor"], "0")
        self.assertEqual(result["principal_minor"], "0")
        self.assertEqual(next(o for o in result["operations"] if o["id"] == op)["state"], "declined")

    def test_paying_minimum_keeps_grace_due_date_visible_and_refund_reduces_it(self):
        card = self.active_card()
        spent = self.command(
            card, "spend", "buy", operation_kind="purchase", amount_minor="1000000", merchant="demo-shop"
        )
        self.assertEqual(spent.status_code, 200)
        self.advance(86400)
        paid = self.command(card, "repay", "minimum", amount_minor="50000")
        self.assertEqual(paid.status_code, 200)
        self.assertEqual(paid.data["minimum_due_minor"], "0")
        self.assertEqual(paid.data["grace_payoff_minor"], "950000")
        self.assertEqual(paid.data["due_at"], "2026-10-26T00:00:00+03:00")
        self.assertEqual(paid.data["statements"][0]["remaining_due_minor"], "0")
        self.owner.groups.add(Group.objects.get_or_create(name="analyst")[0])
        refunded = self.command(
            card, "refund", "refund-minimum", operation_id=spent.data["operations"][0]["id"], amount_minor="200000"
        )
        self.assertEqual(refunded.status_code, 200)
        self.assertEqual(refunded.data["grace_payoff_minor"], "750000")

    def test_ineligible_credit_request_has_one_declined_receipt_without_debt_or_intervention(self):
        from bank.financial_models import FinancialEvent

        card = self.offer()
        self.command(card, "accept", "accept")
        self.advance(14400)
        r = self.command(
            card, "spend", "too-large", operation_kind="purchase", merchant="demo-shop", amount_minor="11000000"
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["principal_minor"], "0")
        self.assertEqual(r.data["operations"][0]["state"], "declined")
        self.assertFalse(r.data["operations"][0]["assessment"]["financial_eligible"])
        again = self.command(
            card, "spend", "too-large", operation_kind="purchase", merchant="demo-shop", amount_minor="11000000"
        )
        self.assertEqual(len(again.data["operations"]), 1)
        self.assertEqual(FinancialEvent.objects.filter(kind="decline").count(), 1)
