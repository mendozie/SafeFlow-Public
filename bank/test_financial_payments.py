import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase

from bank.financial_events import history, record
from bank.models import Account, World
from bank.services import create_transfer, process_due, transition


class FinancialPaymentTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("financial-owner")
        other = get_user_model().objects.create_user("financial-recipient")
        self.at = datetime(2026, 9, 30, 6, tzinfo=timezone.utc)
        self.world = World.objects.create(
            name="explicit financial sandbox",
            clock=self.at,
            financial_policy={"mode": "rules", "strength": 1, "reaction": "verify", "enable_cash": True},
        )
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="source", balance=2000000)
        self.target = Account.objects.create(world=self.world, owner=other, name="target", balance=0)
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.source.pk),
            event_key="inflow",
            at=self.at,
            kind="cash_inflow",
            amount_minor=1000000,
            payload={"inflow_type": "bank_credit"},
        )

    def send(self, key="first"):
        return create_transfer(
            self.owner,
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "900000",
                "idempotency_key": key,
                "note": "",
            },
        )[0]

    def test_new_policy_confirmation_expires_in_ten_minutes_and_releases_reserve(self):
        p = self.send()
        self.assertEqual(p.state, "awaiting_confirmation")
        self.assertEqual(p.deadline, self.at + timedelta(minutes=10))
        self.world.clock = p.deadline
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        p.refresh_from_db()
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual(
            (p.state, self.source.balance, self.source.reserved, self.target.balance), ("expired", 2000000, 0, 0)
        )
        self.assertEqual(p.assessment["features"]["bank_credit_inflow_24h"], 1000000)

    def test_confirm_once_posts_cash_once(self):
        p = self.send()
        transition(self.owner, p.pk, "confirm")
        transition(self.owner, p.pk, "confirm")
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved, self.target.balance), (1100000, 0, 900000))

    def test_saved_payment_prefix_excludes_later_backdated_observations(self):
        from bank.financial_models import FinancialEvent

        payment = self.send()
        attempt = FinancialEvent.objects.get(world=self.world, kind="attempt", instruction_id=str(payment.pk))
        original = history(self.world, self.owner.pk, self.at, before_sequence=attempt.pk)
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.source.pk),
            event_key="late-backdated-inflow",
            at=self.at - timedelta(hours=1),
            kind="cash_inflow",
            amount_minor=777,
        )
        restored = history(self.world, self.owner.pk, self.at, before_sequence=attempt.pk)
        self.assertEqual(restored, original)
        payment.refresh_from_db()
        self.assertEqual(payment.assessment["features"]["bank_credit_inflow_24h"], 1000000)

    def test_prefix179_payment_persists_nullable_features_and_actual_visible_snapshot(self):
        self.world.financial_policy["feature_schema"] = "financial-prefix179.v1"
        self.world.save(update_fields=["financial_policy"])
        payment = self.send()
        payment.refresh_from_db()
        features = payment.assessment["features"]
        self.assertEqual(len(features), 179)
        self.assertEqual(features["payment_0_present"], 0)
        self.assertIsNone(features["payment_0_log_amount"])
        self.assertEqual(features["device_changed_missing"], 1)
        self.assertEqual(features["inflow_0_bank_credit"], 1)
        snapshot = payment.assessment["input_snapshot"]
        self.assertEqual(snapshot["world_id"], str(self.world.pk))
        self.assertEqual(snapshot["owned_recipient_ids"], [str(self.source.pk)])
        self.assertEqual(snapshot["credit_account_ids"], [])
        self.assertEqual([row["kind"] for row in snapshot["history"]], ["cash_inflow"])
        self.assertEqual(len(payment.assessment["input_snapshot_sha256"]), 64)

    def test_prefix179_saved_replay_ignores_late_events_and_new_accounts(self):
        from copy import deepcopy

        from bank.financial_prefix import project_snapshot

        self.world.financial_policy["feature_schema"] = "financial-prefix179.v1"
        self.world.save(update_fields=["financial_policy"])
        payment = self.send()
        saved = deepcopy(payment.assessment)
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(self.source.pk),
            event_key="late-settlement",
            at=self.at - timedelta(minutes=1),
            kind="settle",
            instruction_id="late",
            amount_minor=42,
            payload={"recipient_id": str(self.target.pk)},
        )
        Account.objects.create(world=self.world, owner=self.owner, name="created later", balance=0)
        self.assertEqual(project_snapshot(saved["input_snapshot"], saved["input_snapshot_sha256"]), saved["features"])
        self.assertEqual(saved["features"]["recipient_new"], 1)
        self.assertEqual(saved["input_snapshot"]["owned_recipient_ids"], [str(self.source.pk)])
        payment.refresh_from_db()
        self.assertEqual(payment.assessment, saved)
        tampered = deepcopy(saved["input_snapshot"])
        tampered["candidate"]["amount_minor"] += 1
        with self.assertRaisesRegex(ValueError, "financial_snapshot_hash_mismatch"):
            project_snapshot(tampered, saved["input_snapshot_sha256"])

    def test_prefix179_native_context_keeps_facility_ids_old_reserve_and_ninth_gap(self):
        from math import log1p

        from bank.credit_models import CreditFacility

        facility = CreditFacility.objects.create(
            world=self.world,
            owner=self.owner,
            account=self.source,
            state={},
            created_at=self.at,
            idempotency_key="fixture-facility",
            body={},
        )
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(facility.pk),
            event_key="old-reserve",
            at=self.at - timedelta(days=31),
            kind="reserve",
            instruction_id="old",
            amount_minor=321,
        )
        for index in range(9):
            record(
                world=self.world,
                owner_id=self.owner.pk,
                account_id=str(facility.pk),
                event_key=f"past-{index}",
                at=self.at - timedelta(minutes=20 - index),
                kind="attempt",
                instruction_id=f"past-{index}",
                amount_minor=100 + index,
                payload={"operation_kind": "purchase", "recipient_id": str(self.target.pk)},
            )
        record(
            world=self.world,
            owner_id=self.owner.pk,
            account_id=str(facility.pk),
            event_key="aux-funding",
            at=self.at - timedelta(minutes=10),
            kind="attempt",
            instruction_id="aux",
            amount_minor=700,
            payload={"operation_kind": "transfer", "recipient_id": str(self.source.pk)},
        )
        self.world.financial_policy["feature_schema"] = "financial-prefix179.v1"
        self.world.save(update_fields=["financial_policy"])
        payment = self.send()
        f = payment.assessment["features"]
        self.assertEqual(payment.assessment["input_snapshot"]["credit_account_ids"], [str(facility.pk)])
        self.assertEqual(f["outstanding_reserved_minor"], 321)
        self.assertEqual(f["attempt_count_24h"], 10)  # Auxiliary funding stays in aggregates.
        self.assertEqual(f["payment_0_log_amount"], log1p(108))
        self.assertEqual(f["payment_0_credit_account"], 1)
        self.assertEqual(f["payment_7_log_amount"], log1p(101))
        self.assertEqual(f["payment_7_log_previous_gap_seconds"], log1p(60))
        self.assertEqual(f["payment_7_gap_missing"], 0)

    def test_prefix179_rejects_a_legacy_world_with_unjournaled_attempts(self):
        from bank.credit_service import CreditPolicyUnavailable
        from bank.models import Payment

        self.world.financial_policy = {}
        self.world.save(update_fields=["financial_policy"])
        self.send("legacy")
        self.world.financial_policy = {
            "feature_schema": "financial-prefix179.v1",
            "mode": "rules",
            "strength": 1,
            "reaction": "verify",
            "enable_cash": True,
        }
        self.world.save(update_fields=["financial_policy"])
        before = Payment.objects.count()
        with self.assertRaises(CreditPolicyUnavailable):
            self.send("native-after-legacy")
        self.assertEqual(Payment.objects.count(), before)

    @skipUnless(os.environ.get("SAFEFLOW_B179_NATIVE_MODEL"), "requires explicit owned B0 fixture")
    def test_prefix179_real_api_scores_before_payment_and_matches_fresh_native_reload(self):
        from hashlib import sha256

        import numpy as np
        import xgboost
        from django.conf import settings
        from rest_framework.test import APIClient

        from bank.financial_deployment import deployment_policy
        from bank.financial_prefix import SCHEMA, source_hash, source_hashes
        from bank.models import Payment
        from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES, project_prefix

        model = Path(os.environ["SAFEFLOW_B179_NATIVE_MODEL"]).resolve()
        model.relative_to(Path(settings.BASE_DIR).resolve())
        raw = model.read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), "164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f")
        self.assertEqual(len(raw), 417628)
        descriptor = {
            "version": SCHEMA,
            "feature_schema": SCHEMA,
            "research_only": True,
            "quality_status": "quality_target_not_met",
            "native_support_status": "not_measured",
            "feature_names": list(PREFIX_FEATURE_NAMES),
            "feature_dtype": "float64",
            "missing": "nan",
            "projector_sha256": source_hash(),
            "source_sha256": source_hashes(),
            "protocol_sha256": sha256(b"synthetic test protocol").hexdigest(),
            "model_file": model.name,
            "model_format": "xgboost_ubj",
            "model_sha256": sha256(raw).hexdigest(),
            "model_bytes": 417628,
            "xgboost_version": "3.4.1",
            "numpy_version": "2.5.3",
            "policy": {"mode": "ml", "strength": 1, "reaction": "verify", "threshold": 0.8049762032926083},
        }
        path = model.parent / "test-native-deployment.json"
        path.write_text(json.dumps(descriptor), encoding="utf-8")
        with self.settings(SAFEFLOW_FINANCIAL_DEPLOYMENT=path):
            try:
                config = deployment_policy()
            except ValueError as error:
                self.fail(f"valid explicit B179 descriptor rejected: {error}")
        self.world.financial_policy = config
        self.world.save(update_fields=["financial_policy"])
        client = APIClient()
        client.force_authenticate(self.owner)
        body = {
            "source": str(self.source.pk),
            "target": str(self.target.pk),
            "amount_minor": "900000",
            "idempotency_key": "real-B0",
            "note": "",
        }
        response = client.post("/api/transfers/", body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        payment = Payment.objects.get(pk=response.data["id"])
        assessment = payment.assessment
        self.assertEqual(len(assessment["features"]), 179)
        self.assertEqual(assessment["projector_version"], SCHEMA)
        self.assertEqual(assessment["model_status"], "ready")
        self.assertEqual(assessment["quality_status"], "quality_target_not_met")
        # Snapshot precedes the current reserve and settlement, even if it allows.
        self.assertEqual([row["kind"] for row in assessment["input_snapshot"]["history"]], ["cash_inflow"])
        self.assertEqual(assessment["features"]["available_minor"], 2000000)
        snapshot = assessment["input_snapshot"]
        reference = project_prefix(
            snapshot["history"],
            snapshot["candidate"],
            owned_recipient_ids=snapshot["owned_recipient_ids"],
            credit_account_ids=snapshot["credit_account_ids"],
        )
        native = np.array(
            [
                np.nan if assessment["features"][name] is None else assessment["features"][name]
                for name in PREFIX_FEATURE_NAMES
            ],
            dtype=np.float64,
        )
        np.testing.assert_array_equal(native, reference)
        loaded = xgboost.XGBClassifier(n_jobs=1)
        loaded.load_model(bytearray(raw))
        self.assertEqual(loaded.get_booster().num_features(), 179)
        score = float(loaded.predict_proba(reference.reshape(1, -1))[0, 1])
        self.assertAlmostEqual(assessment["model_score"], score, delta=1e-12)
        self.assertEqual(payment.policy["action"], "confirm" if score >= 0.8049762032926083 else "allow")
        again = client.post("/api/transfers/", body, format="json")
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data["id"], str(payment.pk))
        payment.refresh_from_db()
        self.assertEqual(payment.assessment, assessment)

        conflict = client.post("/api/transfers/", {**body, "amount_minor": "1"}, format="json")
        self.assertEqual(conflict.status_code, 409)
        self.source.refresh_from_db()
        before_money = (self.source.balance, self.source.reserved)
        before_payments = Payment.objects.count()
        config["artifact"]["path"] = ".local/b179-native-20261022/unavailable-B0.ubj"
        self.world.financial_policy = config
        self.world.save(update_fields=["financial_policy"])
        failure = client.post("/api/transfers/", {**body, "idempotency_key": "missing-B0"}, format="json")
        self.assertEqual(failure.status_code, 503, failure.data)
        self.source.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved), before_money)
        self.assertEqual(Payment.objects.count(), before_payments)
        insufficient = client.post(
            "/api/transfers/",
            {
                **body,
                "amount_minor": "20000000",
                "idempotency_key": "not-scored-B0",
            },
            format="json",
        )
        self.assertEqual(insufficient.status_code, 201, insufficient.data)
        unscored = Payment.objects.get(pk=insufficient.data["id"])
        self.assertEqual(unscored.state, "declined")
        self.assertIsNone(unscored.assessment["model_score"])
        self.assertFalse(unscored.assessment["financial_eligible"])
        self.assertFalse(unscored.policy["intervention"])

    def test_hold_is_bounded_and_does_not_require_confirmation(self):
        self.world.financial_policy["reaction"] = "hold"
        self.world.save(update_fields=["financial_policy"])
        p = self.send()
        self.assertEqual(p.not_before, self.at + timedelta(hours=24))
        self.assertFalse(p.policy["requires_confirmation"])
        self.world.clock = p.not_before
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        p.refresh_from_db()
        self.assertEqual(p.state, "settled")

    def test_cancelled_attempt_does_not_make_recipient_trusted(self):
        first = self.send()
        transition(self.owner, first.pk, "cancel")
        second = self.send("retry-after-cancel")
        self.assertEqual(second.state, "awaiting_confirmation")
        self.assertEqual(second.assessment["features"]["recipient_new"], 1)

    def test_large_clock_jump_executes_at_hold_boundary(self):
        self.world.financial_policy["reaction"] = "hold"
        self.world.save(update_fields=["financial_policy"])
        p = self.send()
        self.world.clock = self.at + timedelta(hours=49)
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        p.refresh_from_db()
        self.assertEqual(p.journal_set.get(kind="settled").at, self.at + timedelta(hours=24))

    def test_unavailable_policy_returns_503_and_rolls_back_public_attempt(self):
        from rest_framework.test import APIClient

        from bank.financial_models import FinancialEvent

        self.world.financial_policy["mode"] = "ml"
        self.world.save(update_fields=["financial_policy"])
        client = APIClient()
        client.force_authenticate(self.owner)
        r = client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "900000",
                "idempotency_key": "unavailable",
                "note": "",
            },
            format="json",
        )
        self.assertEqual(r.status_code, 503)
        self.source.refresh_from_db()
        self.assertEqual(self.source.reserved, 0)
        self.assertEqual(FinancialEvent.objects.filter(kind="attempt").count(), 0)

    def test_ineligible_instruction_is_recorded_once_without_antifraud_intervention(self):
        from bank.financial_models import FinancialEvent

        self.source.balance = 100
        self.source.save(update_fields=["balance"])
        first = self.send()
        second = self.send()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.state, "declined")
        self.assertFalse(first.assessment["financial_eligible"])
        self.assertFalse(first.policy["intervention"])
        self.assertEqual(FinancialEvent.objects.filter(kind="attempt").count(), 1)
        self.assertEqual(FinancialEvent.objects.filter(kind="decline").count(), 1)
        self.source.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved), (100, 0))

    def test_unknown_explicit_feature_schema_cannot_silently_use_27_columns(self):
        from bank.credit_service import CreditPolicyUnavailable
        from bank.financial_models import FinancialEvent

        self.world.financial_policy["feature_schema"] = "financial-prefix180.v1"
        self.world.save(update_fields=["financial_policy"])
        with self.assertRaises(CreditPolicyUnavailable):
            self.send()
        self.assertEqual(FinancialEvent.objects.filter(kind="attempt").count(), 0)

    def test_native_refund_remains_a_cash_observation_without_becoming_an_attempt(self):
        from django.contrib.auth.models import Group

        from bank.analyst import create_refund

        self.world.financial_policy["feature_schema"] = "financial-prefix179.v1"
        self.world.save(update_fields=["financial_policy"])
        original = self.send()
        transition(self.owner, original.pk, "confirm")
        self.owner.groups.add(Group.objects.get_or_create(name="analyst")[0])
        refund, _ = create_refund(
            self.owner,
            original.pk,
            {
                "amount_minor": "200000",
                "idempotency_key": "refund",
                "reason": "controlled refund fixture",
            },
        )
        returned = self.send("after-refund")
        self.assertEqual(returned.assessment["features"]["cash_inflow_24h"], 1200000)
        reverse, _ = create_transfer(
            self.target.owner,
            {
                "source": str(self.target.pk),
                "target": str(self.source.pk),
                "amount_minor": "10000",
                "idempotency_key": "refund-sender-next",
                "note": "",
            },
        )
        self.assertEqual(reverse.assessment["features"]["attempt_count_24h"], 0)
        self.assertEqual(reverse.assessment["features"]["cash_outflow_24h"], 200000)
        self.assertEqual(reverse.assessment["features"]["payment_0_present"], 0)
        self.assertTrue(
            any(
                row["kind"] == "refund" and row["instruction_id"] == str(refund.pk)
                for row in reverse.assessment["input_snapshot"]["history"]
            )
        )


class ConcurrentFinancialPaymentTests(TransactionTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("native-race-owner")
        other = get_user_model().objects.create_user("native-race-recipient")
        self.world = World.objects.create(
            name="native concurrency fixture",
            financial_policy={
                "feature_schema": "financial-prefix179.v1",
                "enable_cash": True,
                "mode": "rules",
                "strength": 1,
                "reaction": "verify",
            },
        )
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="source", balance=10000)
        self.target = Account.objects.create(world=self.world, owner=other, name="target", balance=0)

    def send(self, key):
        return create_transfer(
            self.owner,
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "6000",
                "idempotency_key": key,
                "note": "",
            },
        )

    def test_parallel_native_transfers_respect_capacity_and_idempotency(self):
        from concurrent.futures import ThreadPoolExecutor

        from django.db import close_old_connections

        from bank.financial_models import FinancialEvent
        from bank.models import Ledger, Payment

        def send(key):
            close_old_connections()
            try:
                payment, created = self.send(key)
                return str(payment.pk), created
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(send, ["same", "same", "other"]))
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(sum(created for _, created in results), 2)
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved, self.target.balance), (4000, 0, 6000))
        self.assertEqual(Payment.objects.filter(state="declined").count(), 1)
        self.assertEqual(Ledger.objects.count(), 2)
        self.assertEqual(FinancialEvent.objects.filter(kind="attempt").count(), 2)
        declined = Payment.objects.get(state="declined")
        self.assertFalse(declined.assessment["financial_eligible"])
        self.assertIsNone(declined.assessment["model_score"])
        self.assertFalse(declined.policy["intervention"])

    def test_later_commit_of_an_allocated_lower_pk_does_not_change_saved_inputs(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from django.db import close_old_connections, connection, transaction

        from bank.financial_models import FinancialEvent
        from bank.financial_prefix import project_snapshot

        allocated, permit_commit = Event(), Event()

        def writer():
            close_old_connections()
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT nextval(pg_get_serial_sequence('bank_financialevent', 'id'))")
                        sequence = cursor.fetchone()[0]
                    allocated.set()
                    if not permit_commit.wait(timeout=10):
                        raise RuntimeError("native_fixture_writer_timeout")
                    FinancialEvent.objects.create(
                        id=sequence,
                        world=self.world,
                        owner=self.owner,
                        account_id=str(self.source.pk),
                        event_key="allocated-before-observed-later",
                        at=self.world.clock - timedelta(hours=1),
                        kind="cash_inflow",
                        amount_minor=999,
                        payload={"inflow_type": "other"},
                    )
                return sequence
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(writer)
            try:
                self.assertTrue(allocated.wait(timeout=10))
                payment, _ = self.send("snapshot")
                saved = payment.assessment
            finally:
                permit_commit.set()
            late_pk = pending.result(timeout=10)
        snapshot = saved["input_snapshot"]
        self.assertLess(late_pk, snapshot["candidate"]["sequence"])
        self.assertEqual(snapshot["history"], [])
        # A fresh cutoff query now sees the row: PK order is not commit order.
        current = history(
            self.world, self.owner.pk, self.world.clock, before_sequence=snapshot["candidate"]["sequence"]
        )
        self.assertEqual([row["event_id"] for row in current], [str(late_pk)])
        self.assertEqual(project_snapshot(snapshot, saved["input_snapshot_sha256"]), saved["features"])
