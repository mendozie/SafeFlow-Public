"""Opt-in password-session/context qualification on one fresh guarded database."""

import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from scripts.phase4.bank_probe_runner import ProbeCaseGuardMixin

CONTEXT_OPT_IN = os.environ.get("SAFEFLOW_LOGIN_CONTEXT_PROBE") == "1"
DatabaseTestCase = unittest.TestCase
if CONTEXT_OPT_IN:
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.sessions.models import Session
    from django.core.exceptions import ImproperlyConfigured
    from django.db import DatabaseError, connection, transaction
    from django.test import TestCase, override_settings
    from django.utils import timezone
    from rest_framework.test import APIClient

    from bank.models import Account, NativeLoginContext, Payment, PaymentLoginContext, World
    from safeflow.http_context import http_context_features
    from scripts.phase4.bank_probe_runner import require_probe_context

    try:
        require_probe_context("bank-native", settings.DATABASES["default"])
    except ValueError as exc:
        raise ImproperlyConfigured(str(exc)) from exc
    DatabaseTestCase = TestCase


@unittest.skipUnless(CONTEXT_OPT_IN, "login context qualification requires a fresh guarded DB")
class BankLoginContextTests(ProbeCaseGuardMixin, DatabaseTestCase):
    probe_enabled = CONTEXT_OPT_IN
    databases = {"default"} if CONTEXT_OPT_IN else set()

    def require_probe_case_context(self):
        try:
            require_probe_context("bank-native", settings.DATABASES["default"])
        except ValueError as exc:
            raise ImproperlyConfigured(str(exc)) from exc

    @classmethod
    def setUpClass(cls):
        if connection.settings_dict["NAME"] != os.environ["SAFEFLOW_TEST_DATABASE"]:
            raise ImproperlyConfigured("login_context_requires_test_database")
        super().setUpClass()

    def setUp(self):
        self.password = "Native-password-58362"
        self.owner = get_user_model().objects.create_user("context-owner", password=self.password)
        self.recipient = get_user_model().objects.create_user("context-recipient", password=self.password)
        self.world = World.objects.create(name="context-only", clock=datetime(2020, 1, 1, tzinfo=UTC))
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="source", balance=100000)
        self.target = Account.objects.create(world=self.world, owner=self.recipient, name="target")

    def browser(self, ua="ExampleBrowser/1", peer="127.0.0.1", *, owner=None):
        owner = owner or self.owner
        client = APIClient(enforce_csrf_checks=True, HTTP_USER_AGENT=ua, REMOTE_ADDR=peer)
        self.assertFalse(client.get("/api/session/").json()["authenticated"])
        self.assertEqual(
            self.post(client, "/api/login/", {"username": owner.username, "password": self.password}).status_code,
            200,
        )
        return client

    def post(self, client, url, body):
        return client.post(url, body, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)

    def transfer(self, client, key="first", *, amount="100", target=None):
        return self.post(
            client,
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str((target or self.target).pk),
                "amount_minor": amount,
                "idempotency_key": key,
                "note": "",
            },
        )

    def test_cold_login_context_is_separate_from_payment_risk_and_loopback_is_unknown(self):
        client = self.browser()
        response = self.transfer(client)
        self.assertEqual(response.status_code, 201, response.data)
        context = response.data.get("login_context")
        self.assertIsInstance(context, dict, "accepted payment must preserve the actual login context")
        self.assertEqual(context["status"], "linked")
        self.assertEqual(
            context["features"],
            {
                "history_login_count": 0,
                "cold_history": 1,
                "origin_ua_seen_count": 0,
                "origin_peer_seen_count": 0,
                "origin_pair_seen_count": 0,
                "origin_ua_unknown": 0,
                "origin_peer_unknown": 1,
                "request_ua_matches_origin": 1,
                "request_peer_matches_origin": 0,
                "request_ua_unknown": 0,
                "request_peer_unknown": 1,
                "origin_unknown": 0,
            },
        )
        self.assertEqual(context["logical_at"], "2020-01-01T00:00:00+00:00")
        self.assertGreater(datetime.fromisoformat(context["decision_at"]), self.world.clock)
        self.assertEqual(response.data["assessment"]["features_version"], "features.v2")
        self.assertEqual(response.data["state"], "settled")
        self.source.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved, self.target.balance), (99900, 0, 100))

    def test_familiarity_uses_only_same_owner_history_before_origin_and_relogin_keeps_cookie(self):
        first = self.browser("Browser-A/1", "8.8.8.8")
        first_payment = self.transfer(first, "origin").data
        original = first_payment["login_context"]
        self.assertEqual(original["features"]["origin_ua_seen_count"], 0)
        different = self.browser("Browser-B/1", "9.9.9.9")
        new = self.transfer(different, "new").data["login_context"]["features"]
        self.assertEqual((new["history_login_count"], new["cold_history"], new["origin_pair_seen_count"]), (1, 0, 0))
        familiar = self.browser("Browser-A/1", "8.8.8.8")
        known = self.transfer(familiar, "known").data["login_context"]["features"]
        self.assertEqual(
            (known["history_login_count"], known["origin_ua_seen_count"], known["origin_peer_seen_count"],
             known["origin_pair_seen_count"], known["cold_history"]),
            (2, 1, 1, 1, 0),
        )
        cookie = familiar.cookies["sessionid"].value
        self.assertEqual(self.post(familiar, "/api/login/", {
            "username": self.owner.username, "password": self.password,
        }).status_code, 200)
        self.assertEqual(familiar.cookies["sessionid"].value, cookie)
        again = self.transfer(familiar, "relogin").data["login_context"]["features"]
        self.assertEqual((again["history_login_count"], again["origin_pair_seen_count"]), (3, 2))
        saved = first.get("/api/transfers/").data
        self.assertEqual(next(row["login_context"] for row in saved if row["id"] == first_payment["id"]), original)

    def test_duplicate_conflict_rejection_and_recipient_access_preserve_origin(self):
        first = self.browser("Browser-A/1", "8.8.8.8")
        original = self.transfer(first).data
        other = self.browser("Browser-B/1", "9.9.9.9")
        duplicate = self.transfer(other)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.data, original)
        self.assertEqual(self.transfer(other, amount="101").status_code, 409)
        self.assertEqual(self.transfer(other, "rejected", amount="200000").status_code, 400)
        self.assertEqual(self.transfer(other, "self", target=self.source).status_code, 400)
        self.assertEqual(PaymentLoginContext.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        stale = other.get("/api/transfers/", HTTP_X_SAFEFLOW_ACTOR=str(self.recipient.pk))
        self.assertEqual(stale.status_code, 409)
        recipient = self.browser("Browser-A/1", "8.8.8.8", owner=self.recipient)
        incoming = recipient.get("/api/transfers/" + original["id"] + "/")
        self.assertEqual(incoming.status_code, 200)
        self.assertIsNone(incoming.data["login_context"])
        self.assertIsNone(incoming.data["assessment"])
        self.assertEqual(self.transfer(recipient, "foreign").status_code, 403)
        self.assertEqual(PaymentLoginContext.objects.count(), 1)
        own_origin = NativeLoginContext.objects.filter(owner=self.owner).order_by("id").first()
        self.assertEqual(PaymentLoginContext.objects.get(payment_id=original["id"]).origin, own_origin)

    def test_logout_password_rotation_and_foreign_login_keep_durable_snapshot(self):
        current, other = self.browser(), self.browser()
        before = self.transfer(current).data
        origin = PaymentLoginContext.objects.get(payment_id=before["id"]).origin_id
        cookie = current.cookies["sessionid"].value
        self.assertEqual(self.post(current, "/api/password/", {
            "current_password": self.password, "new_password": "Next-password-59237",
            "confirm_password": "Next-password-59237",
        }).status_code, 200)
        self.assertNotEqual(current.cookies["sessionid"].value, cookie)
        second = self.transfer(current, "after-rotation")
        self.assertEqual(second.status_code, 201)
        self.assertEqual(PaymentLoginContext.objects.get(payment_id=second.data["id"]).origin_id, origin)
        self.assertFalse(other.get("/api/session/").json()["authenticated"])
        self.assertEqual(self.transfer(other, "revoked").status_code, 403)
        self.assertEqual(self.post(current, "/api/logout/", {}).status_code, 200)
        self.assertEqual(self.transfer(current, "logout").status_code, 403)
        self.assertEqual(self.post(current, "/api/login/", {
            "username": self.recipient.username, "password": self.password,
        }).status_code, 200)
        self.assertEqual(self.transfer(current, "foreign-login").status_code, 403)
        stored = PaymentLoginContext.objects.get(payment_id=before["id"]).snapshot
        self.assertEqual({key: value for key, value in stored.items() if key != "input"}, before["login_context"])
        serialized = json.dumps(stored)
        for secret in (self.password, cookie, "ExampleBrowser/1", "127.0.0.1"):
            self.assertNotIn(secret, serialized)

    def test_missing_source_and_untrusted_forwarded_address_are_explicit_unknown(self):
        missing = self.browser("", "not-an-address")
        missing.defaults["HTTP_X_FORWARDED_FOR"] = "8.8.8.8"
        missing.defaults["HTTP_FORWARDED"] = "for=8.8.8.8"
        first = self.transfer(missing).data["login_context"]
        self.assertEqual(first["status"], "linked")
        self.assertEqual(first["provenance"]["peer_kind"], "invalid")
        self.assertEqual((first["features"]["origin_ua_unknown"], first["features"]["origin_peer_unknown"]), (1, 1))
        forced = APIClient(HTTP_USER_AGENT="Browser-A/1", REMOTE_ADDR="8.8.8.8")
        forced.force_authenticate(self.owner)
        second = self.transfer_without_csrf(forced, "forced")
        self.assertEqual(second.status_code, 201)
        features = second.data["login_context"]["features"]
        self.assertEqual((features["origin_unknown"], features["cold_history"], features["history_login_count"]), (1, 1, 0))
        self.assertEqual(features["request_ua_unknown"], 0)
        legacy = APIClient(HTTP_USER_AGENT="Browser-A/1", REMOTE_ADDR="8.8.8.8")
        self.assertTrue(legacy.login(username=self.owner.username, password=self.password))
        self.assertEqual(self.transfer_without_csrf(legacy, "legacy").data["login_context"]["status"], "origin_unknown")

    def test_non_text_peer_is_not_invented_as_an_ip_and_oversized_browser_is_unknown(self):
        client = self.browser("x" * 1025, 123)
        context = self.transfer(client).data["login_context"]
        self.assertEqual(context["provenance"]["peer_kind"], "invalid")
        self.assertEqual(context["features"]["origin_ua_unknown"], 1)
        self.assertEqual(context["features"]["origin_peer_unknown"], 1)

    def test_codec_rotation_does_not_compare_old_tokens_and_expiry_cannot_rebind_history(self):
        client = self.browser("Browser-A/1", "8.8.8.8")
        before = self.transfer(client).data
        with override_settings(SECRET_KEY="rotated-context-test-only", SECRET_KEY_FALLBACKS=[settings.SECRET_KEY]):
            self.assertTrue(client.get("/api/session/").json()["authenticated"])
            unknown = self.transfer(client, "rotated").data["login_context"]
            self.assertEqual(unknown["status"], "origin_unknown")
            self.assertEqual(unknown["features"]["history_login_count"], 0)
            self.assertEqual(self.post(client, "/api/login/", {
                "username": self.owner.username, "password": self.password,
            }).status_code, 200)
            fresh = self.transfer(client, "new-namespace").data["login_context"]
            self.assertEqual(fresh["status"], "linked")
            self.assertEqual((fresh["features"]["history_login_count"], fresh["features"]["cold_history"]), (0, 1))
            Session.objects.filter(session_key=client.cookies["sessionid"].value).update(
                expire_date=timezone.now() - timedelta(seconds=1)
            )
            self.assertFalse(client.get("/api/session/").json()["authenticated"])
            self.assertEqual(self.transfer(client, "expired").status_code, 403)
        saved = PaymentLoginContext.objects.get(payment_id=before["id"]).snapshot
        self.assertEqual(saved["features"], before["login_context"]["features"])

    def test_same_wall_timestamp_uses_saved_order_without_normalizing_origin_or_suffix(self):
        wall = timezone.now().replace(microsecond=0)
        with patch("bank.login_context.timezone.now", return_value=wall):
            self.browser("Browser-A/1", "8.8.8.8", owner=self.recipient)
            first = self.browser("Browser-A/1", "8.8.8.8")
            prefix = self.transfer(first, "wall-first").data
            second = self.browser("Browser-A/1", "8.8.8.8")
            later = self.transfer(second, "wall-second").data
            old_origin_after_suffix = self.transfer(first, "wall-old-jar").data
        self.assertEqual(prefix["login_context"]["decision_at"], later["login_context"]["decision_at"])
        self.assertEqual(prefix["login_context"]["features"]["origin_pair_seen_count"], 0)
        self.assertEqual(later["login_context"]["features"]["origin_pair_seen_count"], 1)
        self.assertEqual(old_origin_after_suffix["login_context"]["features"], prefix["login_context"]["features"])
        origins = list(NativeLoginContext.objects.filter(owner=self.owner).order_by("pk"))
        self.assertEqual(origins[0].observed_at, origins[1].observed_at)
        self.assertEqual(origins[1].history["through_id"], origins[0].pk)
        readback = first.get("/api/transfers/" + prefix["id"] + "/")
        self.assertEqual(readback.status_code, 200, readback.content)
        saved = readback.data["login_context"]
        self.assertEqual(saved, prefix["login_context"])

    def test_bound_origin_survives_wall_clock_rollback_without_losing_prior_history(self):
        wall = timezone.now().replace(microsecond=0)
        with patch("bank.login_context.timezone.now", return_value=wall):
            self.browser("Browser-A/1", "8.8.8.8")
        with patch("bank.login_context.timezone.now", return_value=wall + timedelta(minutes=5)):
            client = self.browser("Browser-A/1", "8.8.8.8")
        with patch("bank.login_context.timezone.now", return_value=wall - timedelta(minutes=5)):
            response = self.transfer(client, "rewound-wall")
        self.assertEqual(response.status_code, 201)
        snapshot = response.data["login_context"]
        self.assertEqual(snapshot["status"], "linked")
        self.assertEqual(snapshot["decision_at"], (wall - timedelta(minutes=5)).isoformat())
        self.assertEqual(snapshot["features"]["origin_unknown"], 0)
        self.assertEqual(snapshot["features"]["history_login_count"], 1)
        self.assertEqual(snapshot["features"]["origin_pair_seen_count"], 1)
        self.assertEqual(snapshot["features"]["request_peer_matches_origin"], 1)
        readback = client.get("/api/transfers/" + response.data["id"] + "/")
        self.assertEqual(readback.status_code, 200, readback.content)
        saved = readback.data["login_context"]
        self.assertEqual(saved, snapshot)

    def transfer_without_csrf(self, client, key):
        return client.post("/api/transfers/", {
            "source": str(self.source.pk), "target": str(self.target.pk), "amount_minor": "100",
            "idempotency_key": key, "note": "",
        }, format="json")

    def test_offline_parity_and_database_immutability_survive_later_backdated_login(self):
        client = self.browser("Browser-A/1", "8.8.8.8")
        payload = self.transfer(client).data
        row = PaymentLoginContext.objects.get(payment_id=payload["id"])
        observed = NativeLoginContext.objects.get(pk=row.origin_id)
        inputs = row.snapshot["input"]
        self.assertEqual(http_context_features(inputs["origin"], inputs["history"], inputs["request"]),
                         payload["login_context"]["features"])
        NativeLoginContext.objects.create(owner=self.owner, observed_at=self.world.clock,
                                           context=observed.context, history=observed.history)
        for model, query in ((NativeLoginContext, {"pk": observed.pk}), (PaymentLoginContext, {"pk": row.pk})):
            with self.subTest(model=model.__name__), transaction.atomic(), self.assertRaises(DatabaseError):
                model.objects.filter(**query).delete()
            with self.subTest(model=model.__name__), transaction.atomic(), self.assertRaises(DatabaseError):
                if model is NativeLoginContext:
                    model.objects.filter(**query).update(history={})
                else:
                    model.objects.filter(**query).update(snapshot={})
        saved = client.get("/api/transfers/" + payload["id"] + "/").data["login_context"]
        self.assertEqual(saved, payload["login_context"])

    def test_financial_decline_and_model_unavailable_paths_also_keep_source_snapshot(self):
        client = self.browser()
        self.world.financial_policy = {"mode": "rules", "strength": 1, "reaction": "verify", "enable_cash": True}
        self.world.save(update_fields=["financial_policy"])
        decline = self.transfer(client, "financial-decline", amount="200000")
        self.assertEqual(decline.status_code, 201)
        self.assertEqual(decline.data["state"], "declined")
        self.assertEqual(decline.data["login_context"]["status"], "linked")
        ordinary = self.transfer(client, "financial-ordinary")
        self.assertEqual(ordinary.status_code, 201)
        self.assertEqual(ordinary.data["login_context"]["status"], "linked")
        self.world.financial_policy = {}
        self.world.detector_mode = "model"
        self.world.save(update_fields=["financial_policy", "detector_mode"])
        unavailable = self.transfer(client, "unavailable")
        self.assertEqual(unavailable.status_code, 201)
        self.assertEqual(unavailable.data["state"], "failed")
        self.assertEqual(unavailable.data["login_context"]["status"], "linked")
        self.assertEqual(PaymentLoginContext.objects.count(), 3)

    def test_copied_browser_and_shared_peer_have_indistinguishable_private_intents(self):
        features = []
        for private_intent in ("owner_authorized", "password_attacker_unauthorized"):
            owner = get_user_model().objects.create_user("twin-" + private_intent, password=self.password)
            world = World.objects.create(name=private_intent, clock=self.world.clock)
            source = Account.objects.create(world=world, owner=owner, name="source", balance=100000)
            target = Account.objects.create(world=world, owner=self.recipient, name="target")
            self.browser("CopiedBrowser/1", "8.8.8.8", owner=owner)
            active = self.browser("CopiedBrowser/1", "8.8.8.8", owner=owner)
            response = self.post(active, "/api/transfers/", {
                "source": str(source.pk), "target": str(target.pk), "amount_minor": "100",
                "idempotency_key": str(uuid4()), "note": "",
            })
            self.assertEqual(response.status_code, 201)
            features.append({"manual12": response.data["assessment"]["features"],
                             "http_context12": response.data["login_context"]["features"]})
        self.assertEqual(features[0], features[1])
        self.assertEqual(features[0]["http_context12"]["origin_pair_seen_count"], 1)
        print("LC01_INTENT_TWINS " + json.dumps({
            "private_intents": ["owner_authorized", "password_attacker_unauthorized"],
            "features_equal": True, "features": features[0], "peer_source": "test_client_injection",
            "population_quality_estimate": False,
        }))
