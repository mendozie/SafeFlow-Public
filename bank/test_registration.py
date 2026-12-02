from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from bank.auth_limits import AuthAttemptWindow
from bank.models import Account, Ledger, Payment, World
from bank.origin_test_client import OriginAPIClient as APIClient


class RegistrationTests(TestCase):
    password = "River-Cloud-29746"

    def browser(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/session/")
        return client

    def register(self, client, username="new-client", **changes):
        body = {"username": username, "password": self.password, "password_confirm": self.password, **changes}
        return client.post(
            "/api/register/", body, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
        )

    def test_registration_creates_isolated_empty_client_and_authenticates(self):
        client = self.browser()
        prior_csrf = client.cookies["csrftoken"].value
        response = self.register(client)
        self.assertEqual(response.status_code, 201)
        session = response.json()
        self.assertTrue(session["authenticated"])
        self.assertTrue(session["registration_available"])
        self.assertEqual(session["user"]["username"], "new-client")
        self.assertEqual(session["user"]["roles"], ["client"])
        self.assertNotEqual(client.cookies["csrftoken"].value, prior_csrf)
        self.assertEqual(client.get("/api/session/").json()["user"], session["user"])
        accounts = client.get("/api/accounts/").json()
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0]["kind"], "primary")
        self.assertEqual(accounts[0]["balance_minor"], "0")
        self.assertEqual(accounts[0]["reserved_minor"], "0")
        self.assertEqual(accounts[0]["available_minor"], "0")
        self.assertEqual(client.get("/api/transfers/").json(), [])
        self.assertEqual(client.get("/api/credit/").json(), [])
        self.assertEqual(client.get("/api/lab/").status_code, 403)
        self.assertEqual(client.get("/api/analyst/payments/").status_code, 403)
        user = get_user_model().objects.get(pk=session["user"]["id"])
        self.assertTrue(user.check_password(self.password))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), [])
        world = World.objects.get(pk=accounts[0]["world"])
        self.assertIsNone(world.artifact_id)
        self.assertEqual(world.detector_mode, "rules")
        self.assertEqual(world.financial_policy, {"mode": "rules"})
        self.assertEqual(Account.objects.filter(world=world).count(), 1)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(Ledger.objects.count(), 0)

    def test_accounts_return_saved_world_clock_and_keep_owner_filter(self):
        users = get_user_model()
        owner = users.objects.create_user("clock-owner")
        other = users.objects.create_user("clock-other")
        logical_at = datetime(2025, 4, 12, 13, 0, tzinfo=timezone.utc)
        world = World.objects.create(name="Stored clock", clock=logical_at)
        owned = Account.objects.create(owner=owner, world=world, name="Owned")
        Account.objects.create(owner=other, world=world, name="Hidden")
        client = APIClient()
        client.force_authenticate(owner)
        response = client.get("/api/accounts/")
        self.assertEqual(response.status_code, 200)
        accounts = response.json()
        self.assertEqual([row["id"] for row in accounts], [str(owned.pk)])
        self.assertEqual(datetime.fromisoformat(accounts[0]["world_clock"]), logical_at)

    def test_invalid_registration_cannot_create_users_worlds_money_or_roles(self):
        client = self.browser()
        valid = {"username": "new-client", "password": self.password, "password_confirm": self.password}
        invalid = [
            [], None, {}, {**valid, "username": 123}, {**valid, "username": ""},
            {**valid, "username": " "}, {**valid, "username": "bad/name"}, {**valid, "username": "x" * 151},
            {**valid, "password": 123}, {**valid, "password_confirm": "other"},
            {**valid, "roles": ["analyst", "researcher"]}, {**valid, "is_staff": True},
            {**valid, "balance": 1000000}, {**valid, "world": "00000000-0000-4000-8000-000000000001"},
        ]
        for password in ("short", "1234567890123", "password123", "new-client", "x" * 129):
            invalid.append({**valid, "password": password, "password_confirm": password})
        for body in invalid:
            with self.subTest(payload=body):
                AuthAttemptWindow.objects.filter(endpoint="register").delete()
                response = client.post(
                    "/api/register/", body, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(client.get("/api/session/").json()["authenticated"])
        malformed = client.post(
            "/api/register/", "{", content_type="application/json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
        )
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertEqual(World.objects.count(), 0)
        self.assertEqual(Account.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(Ledger.objects.count(), 0)

    def test_duplicate_username_keeps_existing_credentials_world_and_balance(self):
        user = get_user_model().objects.create_user("existing-client", password="Prior-Cloud-28546")
        world = World.objects.create(name="Existing")
        account = Account.objects.create(owner=user, world=world, name="Existing", balance=75000)
        client = self.browser()
        response = self.register(client, user.username)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "username_taken")
        self.assertFalse(client.get("/api/session/").json()["authenticated"])
        user.refresh_from_db()
        account.refresh_from_db()
        self.assertTrue(user.check_password("Prior-Cloud-28546"))
        self.assertEqual(account.balance, 75000)
        self.assertEqual(account.world_id, world.pk)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(World.objects.count(), 1)
        self.assertEqual(Account.objects.count(), 1)

    def test_registration_requires_csrf_and_trusted_origin(self):
        client = self.browser()
        body = {"username": "new-client", "password": self.password, "password_confirm": self.password}
        self.assertEqual(client.get("/api/register/").status_code, 405)
        self.assertEqual(client.post("/api/register/", body, format="json").status_code, 403)
        foreign = client.post(
            "/api/register/", body, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
            HTTP_ORIGIN="http://untrusted.example",
        )
        self.assertEqual(foreign.status_code, 403)
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertEqual(World.objects.count(), 0)

    def test_registration_does_not_switch_an_authenticated_actor(self):
        user = get_user_model().objects.create_user("current-client", password=self.password)
        client = self.browser()
        client.force_login(user)
        response = self.register(client)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "already_authenticated")
        self.assertEqual(client.get("/api/session/").json()["user"]["id"], user.pk)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(World.objects.count(), 0)

    @override_settings(SAFEFLOW_EXECUTION_MODE="saved_read")
    def test_saved_read_mode_reports_registration_unavailable_and_denies_writes(self):
        client = self.browser()
        self.assertFalse(client.get("/api/session/").json()["registration_available"])
        response = self.register(client)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"], "registration_unavailable")
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertEqual(World.objects.count(), 0)

    @override_settings(SAFEFLOW_EXECUTION_MODE="rules_engineering", SAFEFLOW_ENGINEERING_WORLD_IDS=[])
    def test_bounded_registration_preserves_world_allowlist_and_ownership(self):
        other = get_user_model().objects.create_user("other-client")
        old_world = World.objects.create(name="Preserved world")
        old_account = Account.objects.create(owner=other, world=old_world, name="Preserved account", balance=75000)
        client = self.browser()
        response = self.register(client)
        self.assertEqual(response.status_code, 201)
        new_account = client.get("/api/accounts/").json()[0]
        self.assertNotEqual(new_account["world"], str(old_world.pk))
        self.assertFalse(new_account["writable"])
        self.assertEqual(new_account["write_restriction"], "world_not_admitted")
        self.assertEqual(new_account["balance_minor"], "0")
        self.assertEqual(client.get("/api/recipients/", {"source": new_account["id"]}).json(), [])
        denied = client.post(
            "/api/transfers/",
            {"source": str(old_account.pk), "target": new_account["id"], "amount_minor": "100", "idempotency_key": "foreign-source"},
            format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["detail"], "source_not_owned")
        old_account.refresh_from_db()
        self.assertEqual(old_account.balance, 75000)
        self.assertEqual(old_account.world_id, old_world.pk)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(Ledger.objects.count(), 0)

    @override_settings(SAFEFLOW_DEMO_ACCESS_PATH="/demo-access.json")
    def test_session_advertises_only_the_explicit_local_demo_access_path(self):
        client = self.browser()
        self.assertEqual(client.get("/api/session/").json().get("demo_access_path"), "/demo-access.json")
        with override_settings(SAFEFLOW_DEMO_ACCESS_PATH=None):
            self.assertNotIn("demo_access_path", client.get("/api/session/").json())
        with override_settings(SAFEFLOW_DEMO_ACCESS_PATH="/private/credentials.json"):
            self.assertNotIn("demo_access_path", client.get("/api/session/").json())
