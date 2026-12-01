"""Opt-in native API smoke, not a fraud-quality experiment.

SAFEFLOW_BANK_FEASIBILITY_CONFIG points to an owned private JSON containing
descriptor (workspace-relative or absolute), descriptor_sha256 and model_sha256.
The registering runner must explicitly select dedicated safeflow_bank_feasibility*
and test_safeflow_bank_feasibility* databases. No config means no native call or DB.
"""

import json
import math
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import TestCase
from rest_framework.test import APIClient

from bank.financial_deployment import deployment_policy
from bank.financial_events import history, record
from bank.financial_models import FinancialEvent
from bank.models import Account, Ledger, Payment, World
from scripts.phase4.bank_probe_runner import ProbeCaseGuardMixin
from scripts.phase4.event_policy_projector import FEATURE_NAMES, project

PRIVATE_CONFIG = os.environ.get("SAFEFLOW_BANK_FEASIBILITY_CONFIG")


def _require_dedicated_test_database():
    """Run during discovery, before Django creates or opens a test database."""
    from scripts.phase4.bank_probe_runner import require_probe_context

    try:
        require_probe_context("bank-native", settings.DATABASES["default"])
    except ValueError as exc:
        raise ImproperlyConfigured(str(exc)) from exc
    database = os.environ.get("SAFEFLOW_DATABASE", "")
    test_database = os.environ.get("SAFEFLOW_TEST_DATABASE", "")
    configured = settings.DATABASES["default"]
    if not (
        database.startswith("safeflow_bank_feasibility")
        and test_database.startswith("test_safeflow_bank_feasibility")
        and test_database == "test_" + database
        and configured["ENGINE"] == "django.db.backends.postgresql"
        and configured["HOST"] in ("127.0.0.1", "localhost")
        and configured["NAME"] == database
        and configured.get("TEST", {}).get("NAME") == test_database
    ):
        raise ImproperlyConfigured("explicit_dedicated_bank_feasibility_test_database_required")


if PRIVATE_CONFIG:
    _require_dedicated_test_database()


@skipUnless(PRIVATE_CONFIG, "native feasibility probe requires a registered private config")
class BankFeasibilityContractTests(ProbeCaseGuardMixin, TestCase):
    probe_enabled = bool(PRIVATE_CONFIG)
    databases = {"default"} if PRIVATE_CONFIG else set()

    def require_probe_case_context(self):
        _require_dedicated_test_database()

    @classmethod
    def setUpClass(cls):
        if connection.settings_dict["NAME"] != os.environ["SAFEFLOW_TEST_DATABASE"]:
            raise ImproperlyConfigured("bank_feasibility_probe_requires_test_database")
        super().setUpClass()

    def test_manual_api_native_reload_features_and_money_are_consistent(self):
        private = json.loads(Path(PRIVATE_CONFIG).read_text(encoding="utf-8"))
        workspace = Path(settings.BASE_DIR).resolve()
        descriptor_path = Path(private["descriptor"])
        if not descriptor_path.is_absolute():
            descriptor_path = workspace / descriptor_path
        descriptor_path = descriptor_path.resolve()
        descriptor_path.relative_to(workspace)
        descriptor_bytes = descriptor_path.read_bytes()
        self.assertEqual(sha256(descriptor_bytes).hexdigest(), private["descriptor_sha256"])
        descriptor = json.loads(descriptor_bytes)
        model_path = Path(descriptor["model_file"])
        if not model_path.is_absolute():
            model_path = descriptor_path.parent / model_path
        model_path = model_path.resolve()
        model_path.relative_to(workspace)
        model_bytes = model_path.read_bytes()
        self.assertEqual(sha256(model_bytes).hexdigest(), private["model_sha256"])
        self.assertEqual(descriptor["model_sha256"], private["model_sha256"])
        self.assertEqual(descriptor["quality_status"], "quality_target_not_met")
        self.assertEqual(descriptor["feature_names"], list(FEATURE_NAMES))
        with self.settings(SAFEFLOW_FINANCIAL_DEPLOYMENT=descriptor_path):
            config = deployment_policy()
        self.assertIn(config["mode"], ("ml", "hybrid"))
        self.assertEqual(config["reaction"], "verify")

        owner = get_user_model().objects.create_user("feasibility-sender")
        recipient = get_user_model().objects.create_user("feasibility-recipient")
        at = datetime(2026, 10, 8, 9, tzinfo=timezone.utc)
        world = World.objects.create(name="Native feasibility fixture", clock=at, financial_policy=config)
        source = Account.objects.create(world=world, owner=owner, name="source", balance=1_900_000, reserved=50_000)
        target = Account.objects.create(world=world, owner=recipient, name="target", balance=100_000)
        prior = [
            ("opening", 1_000_000, at - timedelta(days=2), None, {}),
            ("cash_inflow", 1_000_000, at - timedelta(hours=2), None, {"inflow_type": "own_topup"}),
            ("attempt", 100_000, at - timedelta(hours=1), "past-settled", {}),
            ("reserve", 100_000, at - timedelta(hours=1), "past-settled", {}),
            ("settle", 100_000, at - timedelta(hours=1), "past-settled", {"recipient_id": str(target.pk)}),
            ("attempt", 50_000, at - timedelta(minutes=30), "past-pending", {}),
            ("reserve", 50_000, at - timedelta(minutes=30), "past-pending", {}),
        ]
        for index, (kind, amount, occurred, instruction, payload) in enumerate(prior):
            record(
                world=world,
                owner_id=owner.pk,
                account_id=str(source.pk),
                event_key=f"fixture-{index}",
                at=occurred,
                kind=kind,
                amount_minor=amount,
                instruction_id=instruction,
                payload=payload,
            )
        # Worked public fixture: 2 prior attempts, one settlement and one live reserve.
        expected = {
            "amount_minor": 100_000,
            "recipient_new": 0,
            "recipient_new_missing": 0,
            "device_changed": None,
            "device_changed_missing": 1,
            "available_minor": 1_850_000,
            "available_missing": 0,
            "amount_to_available": 100_000 / 1_850_000,
            "attempt_count_24h": 2,
            "attempt_amount_24h": 150_000,
            "settled_count_24h": 1,
            "settled_amount_24h": 100_000,
            "decline_count_24h": 0,
            "outstanding_reserved_minor": 50_000,
            "cash_outflow_24h": 0,
            "settled_median_30d": 100_000,
            "amount_to_settled_median": 1,
            "cash_inflow_24h": 1_000_000,
            "history_count_30d": 7,
            "bank_credit_inflow_24h": 0,
            "own_topup_inflow_24h": 1_000_000,
            "salary_inflow_24h": 0,
            "unknown_inflow_24h": 0,
            "credit_released_24h": 0,
            "minutes_since_cash_inflow": 120,
            "minutes_since_credit_release": None,
            "spend_to_inflow_24h": 0.2,
        }
        client = APIClient()
        client.force_authenticate(owner)
        body = {
            "source": str(source.pk),
            "target": str(target.pk),
            "amount_minor": "100000",
            "idempotency_key": "native-manual",
            "note": "",
        }
        response = client.post("/api/transfers/", body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        payment = Payment.objects.get(pk=response.data["id"])
        self.assertEqual(payment.assessment["features"], expected)
        self.assertEqual(set(expected), set(FEATURE_NAMES))
        self.assertEqual(payment.assessment["model_status"], "ready")
        self.assertEqual(payment.assessment["quality_status"], "quality_target_not_met")
        score = payment.assessment["model_score"]
        self.assertTrue(math.isfinite(score) and 0 <= score <= 1)
        candidate = payment.assessment["financial_event"]
        prefix = history(world, owner.pk, at, before_sequence=candidate["sequence"])
        self.assertEqual(len(prefix), 7)
        self.assertEqual(project(prefix, candidate), expected)
        self.assertEqual(FinancialEvent.objects.filter(world=world, kind="attempt").count(), 3)

        # A second, independent native load proves parity without patching any scorer.
        import numpy as np
        import xgboost

        self.assertEqual(xgboost.__version__, descriptor["xgboost_version"])
        fresh = xgboost.XGBClassifier(n_jobs=1)
        fresh.load_model(bytearray(model_bytes))
        fresh.set_params(n_jobs=1)
        matrix = np.asarray([[np.nan if expected[n] is None else expected[n] for n in FEATURE_NAMES]], dtype=np.float64)
        self.assertEqual(float(fresh.predict_proba(matrix)[0, 1]), score)

        counts = (Payment.objects.count(), FinancialEvent.objects.count(), Ledger.objects.count())
        duplicate = client.post("/api/transfers/", body, format="json")
        self.assertEqual(duplicate.status_code, 200, duplicate.data)
        self.assertEqual(duplicate.data["id"], response.data["id"])
        conflict = client.post("/api/transfers/", {**body, "amount_minor": "100001"}, format="json")
        self.assertEqual(conflict.status_code, 409)
        hidden = client.post("/api/transfers/", {**body, "scenario": "fraud"}, format="json")
        self.assertEqual(hidden.status_code, 400)
        self.assertEqual((Payment.objects.count(), FinancialEvent.objects.count(), Ledger.objects.count()), counts)
        self.assertIn(payment.state, ("settled", "awaiting_confirmation"))
        source.refresh_from_db()
        target.refresh_from_db()
        expected_money = (1_800_000, 50_000, 200_000) if payment.state == "settled" else (1_900_000, 150_000, 100_000)
        self.assertEqual((source.balance, source.reserved, target.balance), expected_money)
        for _ in range(2):
            confirmed = client.post(f"/api/transfers/{payment.pk}/confirm/")
            self.assertEqual(confirmed.status_code, 200, confirmed.data)
            self.assertEqual(confirmed.data["state"], "settled")
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual((source.balance, source.reserved, target.balance), (1_800_000, 50_000, 200_000))
        self.assertEqual(
            sorted(Ledger.objects.filter(payment=payment).values_list("delta", flat=True)), [-100_000, 100_000]
        )

        declined_body = {**body, "amount_minor": "2000000", "idempotency_key": "insufficient"}
        declined = client.post("/api/transfers/", declined_body, format="json")
        self.assertEqual(declined.status_code, 201, declined.data)
        declined_payment = Payment.objects.get(pk=declined.data["id"])
        self.assertEqual(declined_payment.state, "declined")
        self.assertFalse(declined_payment.assessment["financial_eligible"])
        self.assertIsNone(declined_payment.assessment["model_score"])
        declined_counts = (Payment.objects.count(), FinancialEvent.objects.count(), Ledger.objects.count())
        repeated_decline = client.post("/api/transfers/", declined_body, format="json")
        self.assertEqual(repeated_decline.status_code, 200, repeated_decline.data)
        self.assertEqual(repeated_decline.data["id"], declined.data["id"])
        self.assertEqual(
            (Payment.objects.count(), FinancialEvent.objects.count(), Ledger.objects.count()), declined_counts
        )
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual((source.balance, source.reserved, target.balance), (1_800_000, 50_000, 200_000))
        print(
            "BANK_FEASIBILITY_PROBE "
            + json.dumps(
                {
                    "descriptor_sha256": private["descriptor_sha256"],
                    "model_sha256": private["model_sha256"],
                    "feature_count": len(expected),
                    "score": score,
                    "quality_status": "quality_target_not_met",
                    "fit_calls": 0,
                    "evaluation_scope": "native_manual_api_contract_only",
                },
                sort_keys=True,
            )
        )
