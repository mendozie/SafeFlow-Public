from io import StringIO
from secrets import token_urlsafe
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from bank.models import Account, World


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DemoSeedTests(TestCase):
    def test_legacy_rotation_preserves_demo_changed_users_and_money_on_repeat(self):
        users = get_user_model().objects
        old, current, individual = (token_urlsafe(24) for _ in range(3))
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD_DEMO": current}, clear=True):
            call_command("seed_demo", stdout=StringIO())
        for user in users.exclude(username="demo"):
            user.set_password(individual if user.username == "alice" else old)
            user.save(update_fields=["password"])
        Account.objects.filter(owner__username="bob", kind="primary").update(balance=107)
        before = dict(users.values_list("username", "password"))
        with patch.dict("os.environ", {"SAFEFLOW_LEGACY_SEED_PASSWORD": old}, clear=True):
            call_command("seed_demo", stdout=StringIO())
            after = dict(users.values_list("username", "password"))
            call_command("seed_demo", stdout=StringIO())
        self.assertEqual(after, dict(users.values_list("username", "password")))
        for username in ("bob", "researcher", "analyst"):
            self.assertFalse(users.get(username=username).check_password(old))
        for username in ("demo", "alice"):
            self.assertEqual(before[username], after[username])
        self.assertEqual(Account.objects.get(owner__username="bob", kind="primary").balance, 107)

    def test_duplicate_role_secrets_are_rejected_without_partially_seeding(self):
        password = token_urlsafe(24)
        with (
            patch.dict(
                "os.environ", {"SAFEFLOW_SEED_PASSWORD": password, "SAFEFLOW_SEED_PASSWORD_BOB": password}, clear=True
            ),
            self.assertRaises(CommandError),
        ):
            call_command("seed_demo", stdout=StringIO())
        self.assertFalse(get_user_model().objects.exists())

    def test_only_demo_accepts_the_bootstrap_password(self):
        password = token_urlsafe(24)
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD": password}, clear=True):
            call_command("seed_demo", stdout=StringIO())
        users = get_user_model().objects
        self.assertTrue(users.get(username="demo").check_password(password))
        for username in ("alice", "bob", "analyst", "researcher"):
            with self.subTest(username=username):
                self.assertFalse(users.get(username=username).check_password(password))

    def test_existing_demo_is_upgraded_without_reset_and_repeat_is_idempotent(self):
        world = World.objects.create(name="Демонстрационный банк")
        alice = get_user_model().objects.create_user("alice", password="Preserved-secret-79412")
        primary = Account.objects.create(
            world=world, owner=alice, name="Алиса · Основной", balance=123456, reserved=456
        )
        savings = Account.objects.create(world=world, owner=alice, name="Алиса · Накопительный", balance=78900)
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD": "Local-test-secret-39261"}):
            for _ in range(2):
                call_command("seed_demo", stdout=StringIO())
        demo = get_user_model().objects.filter(username="demo").first()
        self.assertIsNotNone(demo)
        self.assertTrue(demo.check_password("Local-test-secret-39261"))
        self.assertEqual(set(demo.groups.values_list("name", flat=True)), {"analyst", "researcher"})
        self.assertEqual(
            set(Account.objects.filter(world=world, owner=demo).values_list("kind", flat=True)), {"primary", "savings"}
        )
        self.assertEqual(Account.objects.filter(world=world, owner=demo).count(), 2)
        primary.refresh_from_db()
        savings.refresh_from_db()
        alice.refresh_from_db()
        self.assertEqual(
            (primary.balance, primary.reserved, savings.balance, savings.kind), (123456, 456, 78900, "savings")
        )
        self.assertTrue(alice.check_password("Preserved-secret-79412"))
        demo.set_password("Changed-demo-secret-19374")
        demo.save()
        call_command("seed_demo", stdout=StringIO())
        demo.refresh_from_db()
        self.assertTrue(demo.check_password("Changed-demo-secret-19374"))

    def test_new_accounts_require_local_bootstrap_secret(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(CommandError):
                call_command("seed_demo", stdout=StringIO())
        self.assertFalse(World.objects.filter(name="Демонстрационный банк").exists())

    def test_unrelated_existing_demo_is_not_granted_roles_or_accounts(self):
        prior = get_user_model().objects.create_user("demo", password="Other-owner-secret-79315")
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD": "Local-test-secret-39261"}):
            with self.assertRaises(CommandError):
                call_command("seed_demo", stdout=StringIO())
        prior.refresh_from_db()
        self.assertFalse(prior.groups.exists())
        self.assertFalse(Account.objects.filter(owner=prior).exists())
        self.assertTrue(prior.check_password("Other-owner-secret-79315"))

    def test_unrelated_existing_analyst_is_not_granted_role(self):
        prior = get_user_model().objects.create_user("analyst", password="Other-owner-secret-79315")
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD": "Local-test-secret-39261"}):
            with self.assertRaises(CommandError):
                call_command("seed_demo", stdout=StringIO())
        prior.refresh_from_db()
        self.assertFalse(prior.groups.exists())
        self.assertFalse(World.objects.filter(name="Демонстрационный банк").exists())

    def test_unrelated_existing_client_is_not_given_demo_money(self):
        prior = get_user_model().objects.create_user("alice", password="Other-owner-secret-79315")
        with patch.dict("os.environ", {"SAFEFLOW_SEED_PASSWORD": "Local-test-secret-39261"}):
            with self.assertRaises(CommandError):
                call_command("seed_demo", stdout=StringIO())
        self.assertFalse(Account.objects.filter(owner=prior).exists())
        self.assertFalse(World.objects.filter(name="Демонстрационный банк").exists())
