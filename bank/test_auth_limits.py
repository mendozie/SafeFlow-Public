from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from bank.models import World
from bank.origin_test_client import OriginClient


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AnonymousAccessTests(TestCase):
    client_class = OriginClient

    def test_login_budget_is_shared_across_usernames_and_includes_success_and_invalid_requests(self):
        now = timezone.now()
        user = get_user_model().objects.create_user("test-actor", password="Temporary-valid-login")
        with patch("django.utils.timezone.now", return_value=now):
            self.assertEqual(
                self.client.post(
                    "/api/login/",
                    {"username": user.username, "password": "Temporary-valid-login"},
                    content_type="application/json",
                ).status_code,
                200,
            )
            for i in range(8):
                r = self.client.post(
                    "/api/login/", {"username": f"test-name-{i}", "password": "wrong"}, content_type="application/json"
                )
                self.assertEqual(r.status_code, 403)
            self.assertEqual(self.client.post("/api/login/", "{}", content_type="application/json").status_code, 400)
            blocked = OriginClient().post("/api/login/", "{}", content_type="application/json")
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["Retry-After"], "60")
            self.assertEqual(blocked.json()["detail"], "Слишком много попыток. Попробуйте снова через 60 с.")
            self.assertEqual(
                OriginClient().post("/api/register/", "{}", content_type="application/json").status_code, 400
            )
        with patch("django.utils.timezone.now", return_value=now + timedelta(seconds=60)):
            self.assertEqual(OriginClient().post("/api/login/", "{}", content_type="application/json").status_code, 400)

    def test_operator_can_close_registration(self):
        with patch.dict("os.environ", {"SAFEFLOW_REGISTRATION_ENABLED": "0"}):
            self.assertFalse(self.client.get("/api/session/").json()["registration_available"])
            response = self.client.post("/api/register/", {}, content_type="application/json")
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["error"], "registration_unavailable")
        self.assertFalse(get_user_model().objects.exists())
        self.assertFalse(World.objects.exists())

    def test_registration_counts_created_accounts_and_stops_before_provisioning_another(self):
        body = {"password": "Temporary-valid-registration", "password_confirm": "Temporary-valid-registration"}
        for i in range(6):
            response = OriginClient().post(
                "/api/register/", {**body, "username": f"client-{i}"}, content_type="application/json"
            )
            self.assertEqual(response.status_code, 201 if i < 5 else 429)
        self.assertEqual(get_user_model().objects.count(), 5)
        self.assertEqual(World.objects.count(), 5)


class ConcurrentRegistrationTests(TransactionTestCase):
    def test_registration_reserves_only_five_slots_across_connections(self):
        barrier = Barrier(8)

        def attempt(_):
            try:
                barrier.wait(timeout=15)
                response = OriginClient().post("/api/register/", {}, content_type="application/json")
                if response.status_code == 429:
                    self.assertLessEqual(int(response.headers["Retry-After"]), 300)
                return response.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(attempt, range(8)))
        self.assertCountEqual(statuses, [400] * 5 + [429] * 3)
        self.assertFalse(get_user_model().objects.exists())
