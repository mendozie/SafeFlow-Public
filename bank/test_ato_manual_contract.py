"""Registered, opt-in real password-session/manual legacy12 qualification.

SAFEFLOW_ATO_MANUAL_CONTRACT=1 requires the explicit fresh-only BankProbeRunner
and its private config. No artifact is activated and no fit/predict is requested.
Passwords/cookies stay in test-client memory; receipts contain opaque aliases.
"""

import json
import os
import unittest
from datetime import datetime, timezone
from secrets import token_urlsafe
from uuid import uuid4

from scripts.phase4.bank_probe_runner import ProbeCaseGuardMixin

ATO_OPT_IN = os.environ.get("SAFEFLOW_ATO_MANUAL_CONTRACT") == "1"
DatabaseTestCase = unittest.TestCase
if ATO_OPT_IN:
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core.exceptions import ImproperlyConfigured
    from django.db import connection
    from django.test import TestCase
    from django.utils import timezone as django_timezone
    from rest_framework.test import APIClient

    from bank.models import Account, Ledger, Payment, World
    from safeflow.contracts import ObservedEvent
    from safeflow.features import FEATURE_NAMES
    from scripts.phase4.bank_probe_runner import require_probe_context

    try:
        require_probe_context("bank-native", settings.DATABASES["default"])
    except ValueError as exc:
        raise ImproperlyConfigured(str(exc)) from exc
    DatabaseTestCase = TestCase


@unittest.skipUnless(ATO_OPT_IN, "manual ATO API qualification requires registration and fresh guarded test DB")
class BankAtoManualContractTests(ProbeCaseGuardMixin, DatabaseTestCase):
    probe_enabled = ATO_OPT_IN
    databases = {"default"} if ATO_OPT_IN else set()

    def require_probe_case_context(self):
        try:
            require_probe_context("bank-native", settings.DATABASES["default"])
        except ValueError as exc:
            raise ImproperlyConfigured(str(exc)) from exc

    @classmethod
    def setUpClass(cls):
        if connection.settings_dict["NAME"] != os.environ["SAFEFLOW_TEST_DATABASE"]:
            raise ImproperlyConfigured("ato_manual_contract_requires_test_database")
        super().setUpClass()

    def login_client(self, owner, password):
        client = APIClient(enforce_csrf_checks=True)
        self.assertFalse(client.get("/api/session/").json()["authenticated"])
        response = client.post(
            "/api/login/",
            {"username": owner.username, "password": password},
            format="json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user"]["id"], owner.pk)
        self.assertTrue(client.get("/api/session/").json()["authenticated"])
        return client

    def post(self, client, url, body=None):
        self.request_ordinal += 1
        wall_before = django_timezone.now()
        response = client.post(
            url,
            {} if body is None else body,
            format="json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        wall_after = django_timezone.now()
        data = getattr(response, "data", None)
        # The application has no server-generated HTTP request ID. Ordinal is
        # a harness witness, not an invented native identifier or learner field.
        self.receipts.append(
            {
                "session_witness_alias": self.aliases[id(client)],
                "request_ordinal": self.request_ordinal,
                "server_request_id": None,
                "status": response.status_code,
                "event_id": data.get("id") if isinstance(data, dict) else None,
                "wall_before_utc": wall_before.isoformat(),
                "wall_after_utc": wall_after.isoformat(),
                "logical_at": self.world.clock.isoformat(),
            }
        )
        return response

    def body(self, target, amount, key):
        return {
            "source": str(self.source.pk),
            "target": str(target.pk),
            "amount_minor": str(amount),
            "idempotency_key": key,
            "note": "",
        }

    def create(self, client, target, amount, key):
        body = self.body(target, amount, key)
        response = self.post(client, "/api/transfers/", body)
        self.assertEqual(response.status_code, 201, response.data)
        payment = Payment.objects.get(pk=response.data["id"])
        self.assertEqual(payment.actor_id, self.owner.pk)
        self.assertEqual(payment.assessment["features_version"], "features.v2")
        self.assertEqual(payment.assessment["model_status"], "not_active")
        self.assertIsNone(payment.assessment["model_score"])
        return payment, body

    def events(self):
        return tuple(
            ObservedEvent.model_validate(payment.event)
            for payment in Payment.objects.filter(world=self.world).order_by("event__event_seq")
        )

    def counts(self):
        self.world.refresh_from_db()
        return Payment.objects.filter(world=self.world).count(), self.world.sequence, Ledger.objects.count()

    def assert_literal_features(self, payment, amount_rub, count, total_rub, recipient_new):
        expected = {
            "amount_rub": amount_rub,
            "count_1h": count,
            "sum_1h_rub": total_rub,
            "count_1d": count,
            "sum_1d_rub": total_rub,
            "count_7d": count,
            "sum_7d_rub": total_rub,
            "recipient_new": recipient_new,
            "device_changed": 0,
            "recipient_unknown": 0,
            "device_unknown": 1,
            "night": 0,
        }
        self.assertEqual(set(expected), set(FEATURE_NAMES))
        self.assertEqual(payment.assessment["features"], expected)
        self.assertIsNone(payment.event["device_changed"])

    def test_real_password_sessions_preserve_attempt_history_and_offline_parity(self):
        from safeflow.manual_projection import manual_feature_rows

        password = token_urlsafe(32)
        self.owner = get_user_model().objects.create_user("manual-owner", password=password)
        peer = get_user_model().objects.create_user("manual-peer")
        self.world = World.objects.create(
            name="Manual qualification", clock=datetime(2026, 10, 9, 10, tzinfo=timezone.utc)
        )
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="source", balance=2_000_000)
        first_target = Account.objects.create(world=self.world, owner=peer, name="first-target")
        second_target = Account.objects.create(world=self.world, owner=peer, name="second-target")
        self.assertEqual(self.world.financial_policy, {})
        self.assertEqual(self.world.detector_mode, "rules")
        self.assertIsNone(self.world.artifact_id)
        first_client, second_client = self.login_client(self.owner, password), self.login_client(self.owner, password)
        self.assertTrue(
            first_client.cookies["sessionid"].value != second_client.cookies["sessionid"].value,
            "independent authenticated cookie jars must have distinct sessions",
        )
        self.aliases = {id(first_client): str(uuid4()), id(second_client): str(uuid4())}
        self.request_ordinal, self.receipts = 0, []

        first, _ = self.create(first_client, first_target, 600_000, "first-attempt")
        self.assertEqual(first.state, "awaiting_confirmation")
        self.assert_literal_features(first, 6000, 0, 0, 1)
        cancelled = self.post(first_client, f"/api/transfers/{first.pk}/cancel/")
        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.assertEqual(cancelled.data["state"], "cancelled")
        second, second_body = self.create(second_client, second_target, 700_000, "second-attempt")
        self.assertEqual(second.state, "awaiting_confirmation")
        self.assert_literal_features(second, 7000, 1, 6000, 1)
        candidate, _ = self.create(second_client, first_target, 10_000, "third-attempt")
        self.assertEqual(candidate.state, "settled")
        self.assert_literal_features(candidate, 100, 2, 13000, 0)
        prefix = self.events()
        self.assertEqual([event.event_seq for event in prefix], [1, 2, 3])
        self.assertEqual(len({event.occurred_at for event in prefix}), 1)
        expected = [first.assessment["features"], second.assessment["features"], candidate.assessment["features"]]
        self.assertEqual(manual_feature_rows(prefix), expected)

        counts = self.counts()
        duplicate = self.post(first_client, "/api/transfers/", second_body)
        self.assertEqual(duplicate.status_code, 200, duplicate.data)
        self.assertEqual(duplicate.data["id"], str(second.pk))
        conflict = self.post(first_client, "/api/transfers/", {**second_body, "amount_minor": "700001"})
        self.assertEqual(conflict.status_code, 409)
        insufficient = self.post(second_client, "/api/transfers/", self.body(first_target, 1_500_000, "overdraft"))
        self.assertEqual(insufficient.status_code, 400)
        hidden = self.post(
            second_client, "/api/transfers/", {**self.body(first_target, 100, "hidden"), "is_fraud": True}
        )
        self.assertEqual(hidden.status_code, 400)
        self.assertEqual(self.counts(), counts)
        self.assertEqual(self.events(), prefix)
        self.assertEqual(manual_feature_rows(self.events()), expected)
        self.source.refresh_from_db()
        first_target.refresh_from_db()
        second_target.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved), (1_990_000, 700_000))
        self.assertEqual((first_target.balance, second_target.balance), (10_000, 0))
        self.assertEqual(
            sorted(Ledger.objects.filter(payment=candidate).values_list("delta", flat=True)), [-10_000, 10_000]
        )
        self.assertFalse(Ledger.objects.filter(payment_id__in=[first.pk, second.pk]).exists())

        future, _ = self.create(first_client, first_target, 10_000, "future-attempt")
        self.assertEqual(future.event["event_seq"], 4)
        self.assert_literal_features(future, 100, 3, 13100, 0)
        self.assertEqual(manual_feature_rows(self.events())[:3], expected)
        self.assertEqual(manual_feature_rows(prefix), expected)
        candidate.refresh_from_db()
        self.assertEqual(candidate.assessment["features"], expected[-1])
        self.assertEqual(first_client.get("/api/session/").json()["user"]["id"], self.owner.pk)
        self.assertEqual(second_client.get("/api/session/").json()["user"]["id"], self.owner.pk)
        print(
            "ATO_MANUAL_CONTRACT "
            + json.dumps(
                {
                    "contract": "features.v2",
                    "feature_count": 12,
                    "fit_calls": 0,
                    "predict_calls": 0,
                    "scope": "native_password_session_attempt_parity_only_no_quality_claim",
                    "session_payment_link": "test_transport_witness_not_durable_bank_link",
                    "requests": self.receipts,
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    unittest.main()
