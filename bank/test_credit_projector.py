from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase

from bank import credit_engine
from bank.credit_models import CreditFacility
from bank.credit_policy import evaluate_instruction
from bank.financial_events import history, record
from bank.models import Account, World
from scripts.phase4.event_policy_projector import project, source_hash


class CreditProjectorTests(TestCase):
    def setUp(self):
        self.at = datetime(2026, 9, 30, 6, tzinfo=timezone.utc)
        self.owner = get_user_model().objects.create_user("projector-owner")
        self.world = World.objects.create(name="projector", clock=self.at)
        self.account = Account.objects.create(world=self.world, owner=self.owner, name="cash", balance=500)
        state = credit_engine.new_facility(4000000, self.at)
        state = credit_engine.execute(state, {"type": "accept"}, self.at)
        self.card = CreditFacility.objects.create(
            world=self.world,
            owner=self.owner,
            account=self.account,
            state=state,
            created_at=self.at,
            idempotency_key="offer",
            body={},
        )

    def test_online_snapshot_is_exact_shared_prefix_with_unknown_external_information(self):
        result = evaluate_instruction(
            self.card, {"operation_kind": "purchase", "amount_minor": "100000", "merchant": "shop"}, None
        )
        event = result["event"]
        rows = history(self.world, self.owner.pk, self.at, before_sequence=event["sequence"])
        self.assertEqual(result["assessment"]["features"], project(rows, event))
        self.assertEqual(result["assessment"]["projector_hash"], source_hash())
        self.assertIsNone(result["assessment"]["features"]["device_changed"])
        self.assertEqual(result["policy"]["action"], "allow")
        self.assertEqual(len(history(self.world, self.owner.pk, self.at)), 1)

    def test_credit_capacity_is_not_cash_income_and_multiple_signals_have_bounded_verification(self):
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.card.pk),
            event_key="release",
            at=self.at,
            kind="credit_limit_released",
            amount_minor=4000000,
        )
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.card.pk),
            event_key="prior",
            at=self.at,
            kind="settle",
            amount_minor=100000,
            instruction_id="prior",
        )
        result = evaluate_instruction(
            self.card, {"operation_kind": "purchase", "amount_minor": "1000000", "merchant": "new"}, None
        )
        self.assertEqual(result["assessment"]["features"]["cash_inflow_24h"], 0)
        self.assertEqual(result["assessment"]["features"]["credit_released_24h"], 4000000)
        self.assertEqual(result["policy"]["action"], "confirm")
        self.assertEqual(result["policy"]["confirmation_seconds"], 600)
        self.assertIn("released_credit_unusual", result["policy"]["reason_codes"])
