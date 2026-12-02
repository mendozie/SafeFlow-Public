"""Product acceptance checks through HTTP against a real PostgreSQL test database."""

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase

from bank.models import Account, World
from bank.origin_test_client import OriginAPIClient as APIClient


class TransferTests(TestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice", password="test-pass")
        self.bob = get_user_model().objects.create_user("bob", password="test-pass")
        self.world = World.objects.create(name="test")
        self.source = Account.objects.create(world=self.world, owner=self.alice, name="Alice", balance=100000)
        self.target = Account.objects.create(world=self.world, owner=self.bob, name="Bob", balance=20000)
        self.client = APIClient()
        self.client.force_authenticate(self.alice)

    def transfer(self, **overrides):
        payload = {
            "source": str(self.source.pk),
            "target": str(self.target.pk),
            "amount_minor": "12345",
            "idempotency_key": "first",
        }
        return self.client.post("/api/transfers/", payload | overrides, format="json")

    def test_internal_transfer_settles_exact_kopecks(self):
        response = self.transfer()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["state"], "settled")
        accounts = self.client.get("/api/accounts/").json()
        self.assertEqual(accounts[0]["balance_minor"], "87655")
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "32345")

    def test_retry_returns_same_payment_without_second_debit(self):
        first = self.transfer()
        second = self.transfer()
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "87655")

    def test_same_key_with_different_body_conflicts(self):
        self.transfer()
        self.assertEqual(self.transfer(amount_minor="12346").status_code, 409)

    def test_foreign_source_and_overdraft_are_rejected(self):
        self.assertEqual(self.transfer(source=str(self.target.pk), target=str(self.source.pk)).status_code, 403)
        self.assertEqual(self.transfer(amount_minor="100001").status_code, 400)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "100000")

    def test_money_contract_rejects_numbers_and_hidden_fields(self):
        for value in [12, 1.2, "01", "-1", "1.00", "0"]:
            self.assertEqual(self.transfer(amount_minor=value).status_code, 400)
        self.assertEqual(self.transfer(is_fraud=True).status_code, 400)
        self.assertEqual(self.client.post("/api/transfers/", [], format="json").status_code, 400)
        self.assertEqual(self.client.get("/api/recipients/?source=not-a-uuid").status_code, 400)
        self.assertEqual(self.client.get("/api/transfers/?source=not-a-uuid").status_code, 400)

    def test_new_attempt_can_link_cancelled_attempt_without_reusing_it(self):
        self.source.balance = 1000000
        self.source.save()
        old = self.transfer(amount_minor="600000").data
        self.client.post(f"/api/transfers/{old['id']}/cancel/")
        new = self.transfer(idempotency_key="new-attempt", retry_of=old["id"])
        self.assertEqual(new.status_code, 201, new.data)
        self.assertEqual(new.data["retry_of"], old["id"])
        self.assertNotEqual(new.data["id"], old["id"])

    def test_persisted_assessment_and_ledger_cannot_be_rewritten(self):
        from django.db import DatabaseError, transaction

        from bank.models import Ledger, Payment

        payment = self.transfer().data
        with self.assertRaises(DatabaseError), transaction.atomic():
            Payment.objects.filter(pk=payment["id"]).update(assessment={"rewritten": True})
        with self.assertRaises(DatabaseError), transaction.atomic():
            Ledger.objects.filter(payment_id=payment["id"]).update(delta=0)

    def test_rule_flag_reserves_without_credit_until_confirmation(self):
        self.source.balance = 1000000
        self.source.save()
        response = self.transfer(amount_minor="600000")
        self.assertEqual(response.data["state"], "awaiting_confirmation")
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["available_minor"]), ("1000000", "400000"))
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "20000")
        self.assertEqual(self.client.post(f"/api/transfers/{response.data['id']}/confirm/").status_code, 404)
        self.client.force_authenticate(self.alice)
        confirmed = self.client.post(f"/api/transfers/{response.data['id']}/confirm/")
        self.assertEqual(confirmed.data["state"], "settled")
        self.assertEqual(self.client.post(f"/api/transfers/{response.data['id']}/confirm/").data["state"], "settled")

    def test_cancel_releases_reserve_and_is_repeatable(self):
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        url = f"/api/transfers/{payment['id']}/cancel/"
        self.assertEqual(self.client.post(url).data["state"], "cancelled")
        self.assertEqual(self.client.post(url).data["state"], "cancelled")
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["available_minor"], "1000000")

    def test_expiry_at_exact_deadline_wins_confirmation(self):
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        from datetime import timedelta

        self.world.clock += timedelta(hours=24)
        self.world.save()
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").data["state"], "expired")
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["reserved_minor"], "0")

    def test_login_requires_csrf_and_establishes_real_session(self):
        browser = APIClient(enforce_csrf_checks=True)
        self.assertEqual(browser.get("/api/session/").json()["authenticated"], False)
        data = {"username": "alice", "password": "test-pass"}
        self.assertEqual(browser.post("/api/login/", data, format="json").status_code, 403)
        csrf = browser.cookies["csrftoken"].value
        response = browser.post("/api/login/", data, format="json", HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["authenticated"])
        self.assertEqual(len(browser.get("/api/accounts/").json()), 1)
        response = browser.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "1250",
                "idempotency_key": "session-transfer",
            },
            format="json",
            HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 201)

    def test_cooling_confirmation_does_not_shorten_48_hours(self):
        from django.contrib.auth.models import Group

        self.alice.groups.add(Group.objects.get_or_create(name="researcher")[0])
        self.world.flagged_action = "cool_off"
        self.world.save()
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        self.assertEqual(payment["state"], "cooling_off")
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").data["state"], "cooling_off")
        tick = f"/api/worlds/{self.world.pk}/advance/"
        self.assertEqual(self.client.post(tick, {"seconds": 47 * 3600}, format="json").status_code, 200)
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").data["state"], "cooling_off")
        self.client.post(tick, {"seconds": 3600}, format="json")
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").data["state"], "settled")
        self.assertEqual(self.client.post(tick, {"seconds": -1}, format="json").status_code, 400)

    def test_client_cannot_advance_world_clock(self):
        self.assertEqual(
            self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": 1}, format="json").status_code, 403
        )

    def test_recipient_sees_only_settled_receipt_without_private_assessment(self):
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get("/api/transfers/").data, [])
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").status_code, 404)
        self.client.force_authenticate(self.alice)
        self.client.post(f"/api/transfers/{payment['id']}/confirm/")
        self.client.force_authenticate(self.bob)
        receipt = self.client.get(f"/api/transfers/{payment['id']}/").data
        self.assertIsNone(receipt["assessment"])
        self.assertEqual(receipt["allowed_actions"], [])

    def test_disabled_recipient_is_rechecked_on_confirmation(self):
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").data["state"], "declined")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["available_minor"], "1000000")

    def test_confirmed_cooling_survives_large_clock_jump(self):
        from django.contrib.auth.models import Group

        self.alice.groups.add(Group.objects.get_or_create(name="researcher")[0])
        self.world.flagged_action = "cool_off"
        self.world.save()
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        self.client.post(f"/api/transfers/{payment['id']}/confirm/")
        self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": 72 * 3600}, format="json")
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").data["state"], "settled")

    def test_cooling_without_confirmation_settles_at_boundary(self):
        from datetime import timedelta

        from bank.services import process_due

        self.world.flagged_action = "cool_off"
        self.world.cooling_confirmation = False
        self.world.save()
        self.source.balance = 1000000
        self.source.save()
        payment = self.transfer(amount_minor="600000").data
        self.world.clock += timedelta(hours=48)
        self.world.save()
        process_due(self.world.pk)
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").data["state"], "settled")

    def test_unavailable_active_model_records_failure_without_moving_money(self):
        self.world.artifact_id = "not-in-registry"
        self.world.detector_mode = "ml"
        self.world.save()
        payment = self.transfer().data
        self.assertEqual(payment["state"], "failed")
        self.assertIsNone(payment["assessment"]["model_score"])
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "100000")
        self.assertEqual(self.client.get("/api/accounts/").data[0]["reserved_minor"], "0")


class ConcurrentTransfers(TransactionTestCase):
    def test_parallel_spending_cannot_overdraw_and_same_key_is_once(self):
        from concurrent.futures import ThreadPoolExecutor

        from django.db import close_old_connections

        alice = get_user_model().objects.create_user("parallel-alice")
        bob = get_user_model().objects.create_user("parallel-bob")
        world = World.objects.create(name="parallel")
        source = Account.objects.create(world=world, owner=alice, name="A", balance=10000)
        target = Account.objects.create(world=world, owner=bob, name="B")

        def send(key):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(alice)
                return client.post(
                    "/api/transfers/",
                    {
                        "source": str(source.pk),
                        "target": str(target.pk),
                        "amount_minor": "6000",
                        "idempotency_key": key,
                    },
                    format="json",
                ).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=3) as pool:
            statuses = list(pool.map(send, ["same", "same", "other"]))
        self.assertEqual(statuses.count(201), 1)
        self.assertTrue(set(statuses) <= {200, 201, 400})
        client = APIClient()
        client.force_authenticate(alice)
        self.assertEqual(client.get("/api/accounts/").json()[0]["balance_minor"], "4000")
