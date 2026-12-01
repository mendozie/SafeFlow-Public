from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import Account, Payment, World


class AccountKindTests(TestCase):
    def test_accounts_expose_explicit_kind(self):
        user = get_user_model().objects.create_user("account-owner")
        world = World.objects.create(name="kinds")
        Account.objects.create(world=world, owner=user, name="Primary")
        client = APIClient()
        client.force_authenticate(user)
        response = client.get("/api/accounts/")
        self.assertEqual(response.data[0].get("kind"), "primary")

    def test_external_savings_hidden_and_direct_transfer_rejected_own_allowed(self):
        users = get_user_model()
        alice, bob = users.objects.create_user("alice"), users.objects.create_user("bob")
        world = World.objects.create(name="savings")
        source = Account.objects.create(world=world, owner=alice, name="Source", balance=100000)
        own = Account.objects.create(world=world, owner=alice, name="Own savings", kind="savings")
        external = Account.objects.create(world=world, owner=bob, name="Other savings", kind="savings")
        peer = Account.objects.create(world=world, owner=bob, name="Other primary")
        client = APIClient()
        client.force_authenticate(alice)
        directory = client.get(f"/api/recipients/?source={source.pk}").data
        self.assertEqual({row["id"] for row in directory}, {str(own.pk), str(peer.pk)})
        self.assertEqual(next(row for row in directory if row["id"] == str(own.pk))["kind"], "savings")
        body = {
            "source": str(source.pk),
            "target": str(external.pk),
            "amount_minor": "1000",
            "idempotency_key": "savings",
        }
        denied = client.post("/api/transfers/", body, format="json")
        self.assertEqual(denied.status_code, 400)
        source.refresh_from_db()
        self.assertEqual((source.balance, source.reserved, Payment.objects.count()), (100000, 0, 0))
        allowed = client.post("/api/transfers/", {**body, "target": str(own.pk)}, format="json")
        self.assertEqual(allowed.status_code, 201)
        self.assertEqual(allowed.data["state"], "settled")
        self.assertEqual(
            client.post("/api/transfers/", {**body, "target": str(own.pk)}, format="json").status_code, 200
        )

    def test_refund_can_return_money_to_original_savings_source(self):
        from django.contrib.auth.models import Group

        users = get_user_model()
        alice, bob, analyst = (users.objects.create_user(name) for name in ("alice", "bob", "analyst"))
        analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        world = World.objects.create(name="refund savings")
        source = Account.objects.create(world=world, owner=alice, name="Savings source", kind="savings", balance=10000)
        target = Account.objects.create(world=world, owner=bob, name="Primary target")
        client = APIClient()
        client.force_authenticate(alice)
        payment = client.post(
            "/api/transfers/",
            {"source": str(source.pk), "target": str(target.pk), "amount_minor": "1000", "idempotency_key": "outgoing"},
            format="json",
        )
        self.assertEqual(payment.data["state"], "settled")
        client.force_authenticate(analyst)
        refund = client.post(
            f"/api/analyst/payments/{payment.data['id']}/refund/",
            {"amount_minor": "1000", "idempotency_key": "return-savings", "reason": "approved"},
            format="json",
        )
        self.assertEqual(refund.status_code, 201)
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual((source.balance, target.balance), (10000, 0))

    def test_legacy_migration_only_marks_known_demo_savings(self):
        from importlib import import_module

        from django.apps import apps

        user = get_user_model().objects.create_user("alice")
        demo = World.objects.create(name="Демонстрационный банк")
        other = World.objects.create(name="Unrelated")
        legacy = Account.objects.create(world=demo, owner=user, name="Алиса · Накопительный", balance=98765)
        unrelated = Account.objects.create(world=other, owner=user, name="Алиса · Накопительный", balance=12345)
        import_module("bank.migrations.0009_account_kind").mark_demo_savings(apps, None)
        legacy.refresh_from_db()
        unrelated.refresh_from_db()
        self.assertEqual((legacy.kind, legacy.balance), ("savings", 98765))
        self.assertEqual((unrelated.kind, unrelated.balance), ("primary", 12345))

    def test_accounts_include_only_owned_accounts_with_world_labels(self):
        users = get_user_model()
        owner, other = users.objects.create_user("owner"), users.objects.create_user("other")
        own_world = World.objects.create(name="Owned replay world")
        hidden_world = World.objects.create(name="Private other world")
        owned = Account.objects.create(world=own_world, owner=owner, name="Participant")
        Account.objects.create(world=hidden_world, owner=other, name="Participant")
        client = APIClient()
        client.force_authenticate(owner)
        rows = client.get("/api/accounts/").data
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], str(owned.pk))
        self.assertEqual(rows[0].get("world_name"), "Owned replay world")
        self.assertNotIn("Private other world", str(rows))
