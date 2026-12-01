import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import Resolver404, resolve
from django.utils import timezone
from rest_framework.test import APIClient

from bank.models import Account, Payment, World


@override_settings(
    ROOT_URLCONF="bank.pic01_urls",
    SECRET_KEY="pic01-test-only-signing-key-not-used-by-any-runtime-service",
)
class InstructionCheckApiTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.alice = users.objects.create_user("pic-alice", password="pic-research-password")
        self.bob = users.objects.create_user("pic-bob", password="pic-research-password")
        self.world = World.objects.create(name="PIC isolated fixture", clock=timezone.now())
        self.source = Account.objects.create(world=self.world, owner=self.alice, name="Source", balance=10000)
        self.target = Account.objects.create(world=self.world, owner=self.bob, name="Target")
        self.payment = Payment.objects.create(
            world=self.world,
            actor=self.alice,
            source=self.source,
            target=self.target,
            amount=1000,
            idempotency_key="pic-fixture",
            body={},
            event={},
            assessment={"fraud_label": "secret-truth"},
            state="awaiting_confirmation",
            created_at=self.world.clock,
        )
        self.client = APIClient()

    def post(self, text="Это ваш счёт.", **overrides):
        payment_id = overrides.pop("payment_id", str(self.payment.pk))
        action = overrides.pop("prepared_command", "new_debit")
        prepared = self.client.post(
            "/api/research/pic01/prepare/", {"payment_id": payment_id, "action": action}, format="json"
        )
        if prepared.status_code != 200:
            return prepared
        return self.client.post(
            "/api/research/pic01/check/",
            {"text": text, "draft_token": prepared.data["draft_token"], **overrides},
            format="json",
        )

    def test_check_reads_owned_payment_and_bank_fact_instead_of_client_truth(self):
        self.client.force_authenticate(self.alice)
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["claims"][0]["verdict"], "contradicted")
        self.source.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved, Payment.objects.count()), (10000, 0, 1))

    def test_authentication_is_required(self):
        self.assertEqual(self.post().status_code, 403)

    def test_foreign_and_nonexistent_payment_are_indistinguishable(self):
        self.client.force_authenticate(self.bob)
        foreign = self.post()
        missing = self.post(payment_id=str(uuid.uuid4()))
        self.assertEqual((foreign.status_code, missing.status_code), (404, 404))
        self.assertEqual(foreign.data, missing.data)

    def test_client_cannot_inject_bank_facts(self):
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.post(facts={"target_owned": True}).status_code, 400)

    def test_actual_state_change_requires_a_new_bound_result(self):
        self.client.force_authenticate(self.alice)
        text = f"Операция {self.payment.pk} ожидает подтверждения."
        old = self.post(text)
        self.assertEqual(old.data["claims"][0]["verdict"], "supported")
        self.payment.state = "settled"
        self.payment.save(update_fields=["state"])
        new = self.post(text)
        self.assertEqual(new.data["claims"][0]["verdict"], "contradicted")
        self.assertNotEqual(old.data["binding"]["bundle_sha256"], new.data["binding"]["bundle_sha256"])
        self.assertNotEqual(old.data["binding"]["operation_version"], new.data["binding"]["operation_version"])

    def test_cancel_and_new_debit_are_checked_without_executing_either(self):
        self.client.force_authenticate(self.alice)
        text = f"Это действие отменит операцию {self.payment.pk}."
        cancel = self.post(text, prepared_command="cancel")
        debit = self.post(text, prepared_command="new_debit")
        self.assertEqual(cancel.data["claims"][0]["verdict"], "supported")
        self.assertEqual(debit.data["claims"][0]["verdict"], "contradicted")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.state, "awaiting_confirmation")

    def test_expired_cancellation_is_not_promised_and_check_does_not_expire_payment(self):
        self.client.force_authenticate(self.alice)
        self.payment.deadline = self.world.clock
        self.payment.save(update_fields=["deadline"])
        result = self.post(f"Это действие отменит операцию {self.payment.pk}.", prepared_command="cancel")
        self.assertEqual(result.data["claims"][0]["verdict"], "contradicted")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.state, "awaiting_confirmation")

    def test_hidden_assessment_and_other_owner_identity_do_not_enter_explanation(self):
        self.client.force_authenticate(self.alice)
        result = self.post()
        serialized = result.content.decode()
        self.assertNotIn("secret-truth", serialized)
        self.assertNotIn(self.bob.username, serialized)

    def test_server_prepares_canonical_action_and_check_uses_bound_draft(self):
        self.client.force_authenticate(self.alice)
        prepared = self.client.post(
            "/api/research/pic01/prepare/",
            {"payment_id": str(self.payment.pk), "action": "cancel"},
            format="json",
        )
        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(prepared.data["command"]["path"], f"/api/transfers/{self.payment.pk}/cancel/")
        result = self.client.post(
            "/api/research/pic01/check/",
            {"text": f"Это действие отменит операцию {self.payment.pk}.", "draft_token": prepared.data["draft_token"]},
            format="json",
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data["claims"][0]["verdict"], "supported")

    def test_prepared_action_is_rejected_after_payment_changes(self):
        self.client.force_authenticate(self.alice)
        prepared = self.client.post(
            "/api/research/pic01/prepare/",
            {"payment_id": str(self.payment.pk), "action": "cancel"},
            format="json",
        )
        self.assertEqual(prepared.status_code, 200)
        self.payment.state = "settled"
        self.payment.save(update_fields=["state"])
        result = self.client.post(
            "/api/research/pic01/check/",
            {"text": "Это действие отменит выбранную операцию.", "draft_token": prepared.data["draft_token"]},
            format="json",
        )
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.data["error"], "prepared_action_stale")

    def test_tampered_or_other_users_prepared_action_cannot_be_checked(self):
        self.client.force_authenticate(self.alice)
        prepared = self.client.post(
            "/api/research/pic01/prepare/",
            {"payment_id": str(self.payment.pk), "action": "cancel"},
            format="json",
        )
        self.assertEqual(prepared.status_code, 200)
        token = prepared.data["draft_token"]
        altered = self.client.post(
            "/api/research/pic01/check/", {"text": "Это ваш счёт.", "draft_token": token + "tampered"}, format="json"
        )
        self.assertEqual(altered.status_code, 400)
        self.client.force_authenticate(self.bob)
        foreign = self.client.post(
            "/api/research/pic01/check/", {"text": "Это ваш счёт.", "draft_token": token}, format="json"
        )
        self.assertEqual(foreign.status_code, 404)

    def test_client_cannot_change_action_of_existing_draft_and_new_debit_is_a_distinct_command(self):
        self.client.force_authenticate(self.alice)
        drafts = {}
        for action in ("cancel", "new_debit"):
            response = self.client.post(
                "/api/research/pic01/prepare/", {"payment_id": str(self.payment.pk), "action": action}, format="json"
            )
            self.assertEqual(response.status_code, 200)
            drafts[action] = response.data
        self.assertNotEqual(drafts["cancel"]["command"]["draft_id"], drafts["new_debit"]["command"]["draft_id"])
        self.assertNotEqual(drafts["cancel"]["operation_version"], drafts["new_debit"]["operation_version"])
        replaced = self.client.post(
            "/api/research/pic01/check/",
            {
                "text": "Это действие отменит выбранную операцию.",
                "draft_token": drafts["cancel"]["draft_token"],
                "prepared_command": "new_debit",
            },
            format="json",
        )
        self.assertEqual(replaced.status_code, 400)
        checked = self.client.post(
            "/api/research/pic01/check/",
            {"text": "Это действие отменит выбранную операцию.", "draft_token": drafts["new_debit"]["draft_token"]},
            format="json",
        )
        self.assertEqual(checked.data["claims"][0]["verdict"], "contradicted")
        self.assertNotIn("action_target", checked.data["facts_snapshot"]["facts"])
        self.assertEqual(checked.data["prepared_command"]["body"]["source"], str(self.source.pk))
        self.assertEqual(checked.data["prepared_command"]["body"]["target"], str(self.target.pk))
        self.assertEqual(checked.data["prepared_command"]["body"]["amount_minor"], "1000")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.state, "awaiting_confirmation")
        self.assertEqual(Payment.objects.count(), 1)

    def test_failed_payment_can_be_checked(self):
        self.client.force_authenticate(self.alice)
        self.payment.state = "failed"
        self.payment.save(update_fields=["state"])
        result = self.post("Выбранная операция ещё не исполнена.")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data["summary"], "supported")

    def test_changed_cancellation_fact_invalidates_draft_even_with_same_state_and_clock(self):
        self.client.force_authenticate(self.alice)
        prepared = self.client.post(
            "/api/research/pic01/prepare/", {"payment_id": str(self.payment.pk), "action": "cancel"}, format="json"
        )
        self.assertEqual(prepared.status_code, 200)
        self.payment.deadline = self.world.clock
        self.payment.save(update_fields=["deadline"])
        result = self.client.post(
            "/api/research/pic01/check/",
            {"text": "Это действие отменит выбранную операцию.", "draft_token": prepared.data["draft_token"]},
            format="json",
        )
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.data["error"], "prepared_action_stale")

    def test_unchanged_draft_survives_world_clock_advance_with_stable_command(self):
        self.client.force_authenticate(self.alice)
        for action in ("new_debit", "cancel"):
            prepared = self.client.post(
                "/api/research/pic01/prepare/", {"payment_id": str(self.payment.pk), "action": action}, format="json"
            )
            self.assertEqual(prepared.status_code, 200)
            self.world.clock += timedelta(seconds=1)
            self.world.save(update_fields=["clock"])
            checked = self.client.post(
                "/api/research/pic01/check/",
                {"text": "Это ваш счёт.", "draft_token": prepared.data["draft_token"]},
                format="json",
            )
            self.assertEqual(checked.status_code, 200)
            self.assertEqual(checked.data["prepared_command"], prepared.data["command"])
            self.assertEqual(checked.data["binding"]["operation_version"], prepared.data["operation_version"])
            self.assertNotEqual(checked.data["binding"]["checked_at"], prepared.data["checked_at"])

    def test_clock_crossing_deadline_invalidates_the_immutable_draft(self):
        self.client.force_authenticate(self.alice)
        self.payment.deadline = self.world.clock + timedelta(seconds=1)
        self.payment.save(update_fields=["deadline"])
        prepared = self.client.post(
            "/api/research/pic01/prepare/", {"payment_id": str(self.payment.pk), "action": "cancel"}, format="json"
        )
        self.assertEqual(prepared.status_code, 200)
        self.world.clock += timedelta(seconds=2)
        self.world.save(update_fields=["clock"])
        checked = self.client.post(
            "/api/research/pic01/check/",
            {"text": "Это действие отменит выбранную операцию.", "draft_token": prepared.data["draft_token"]},
            format="json",
        )
        self.assertEqual(checked.status_code, 409)


class InstructionCheckRouteIsolationTests(SimpleTestCase):
    @override_settings(ROOT_URLCONF="bank.urls")
    def test_research_endpoints_remain_absent_from_product_routes(self):
        for endpoint in ("prepare", "check"):
            with self.assertRaises(Resolver404):
                resolve(f"/api/research/pic01/{endpoint}/")
