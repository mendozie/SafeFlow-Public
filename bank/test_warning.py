from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import Account, World


class WarningTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("sender")
        self.other = get_user_model().objects.create_user("receiver")
        self.world = World.objects.create(name="warning test")
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="source", balance=5_500_000)
        self.target = Account.objects.create(world=self.world, owner=self.other, name="target")
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def create(self, amount=4_500_000):
        result = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": str(amount),
                "idempotency_key": "attempt",
            },
            format="json",
        )
        self.assertEqual(result.status_code, 201, result.content)
        return f"/api/transfers/{result.data['id']}/"

    def event(self, url, event):
        return self.client.post(url + "warning/", {"version": "transfer-warning.v1", "event": event}, format="json")

    def test_reload_and_retry_record_one_exposure_and_one_click_before_money_result(self):
        url = self.create()
        for event in ("shown", "shown", "cancel_clicked", "cancel_clicked"):
            result = self.event(url, event)
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.data["state"], "awaiting_confirmation")
        result = self.client.post(url + "cancel/")
        self.assertEqual(
            [row["kind"] for row in result.data["journal"]],
            [
                "awaiting_confirmation",
                "warning_shown",
                "warning_cancel_clicked",
                "cancelled",
            ],
        )
        self.assertEqual(result.data["journal"][1]["payload"]["version"], "transfer-warning.v1")
        self.assertIn("recorded_at", result.data["journal"][1]["payload"])

    def test_wait_only_cooling_hides_and_refuses_confirmation(self):
        self.world.flagged_action = "cool_off"
        self.world.cooling_confirmation = False
        self.world.save()
        url = self.create()
        self.assertEqual(self.client.get(url).data["allowed_actions"], ["cancel"])
        self.assertEqual(self.client.post(url + "confirm/").status_code, 409)
        self.assertEqual(self.event(url, "shown").status_code, 200)
        self.assertEqual(self.event(url, "confirm_clicked").status_code, 409)
        self.assertEqual(self.client.get(url).data["confirmed_at"], None)

    def test_closed_then_expired_preserves_timing_and_late_click_without_cancellation(self):
        from bank.models import Payment
        from bank.services import process_due

        url = self.create()
        self.assertEqual(self.event(url, "closed").status_code, 409)
        for event in ("shown", "closed", "closed", "shown"):
            self.assertEqual(self.event(url, event).status_code, 200)
        payment = Payment.objects.get(world=self.world)
        self.world.clock = payment.deadline
        self.world.save()
        process_due(self.world.pk)
        late = self.event(url, "cancel_clicked")
        self.assertEqual(late.status_code, 200)
        self.assertEqual((late.data["state"], late.data["allowed_actions"]), ("expired", []))
        self.assertEqual(self.client.post(url + "cancel/").status_code, 409)
        self.assertEqual(
            [row["kind"] for row in late.data["journal"]],
            [
                "awaiting_confirmation",
                "warning_shown",
                "warning_closed",
                "expired",
                "warning_cancel_clicked",
            ],
        )
        self.assertEqual(self.client.get("/api/accounts/").data[0]["available_minor"], "5500000")

    def test_unexposed_settlement_foreign_access_and_frozen_world_leave_journal_unchanged(self):
        url = self.create(100)
        self.assertEqual(self.event(url, "shown").status_code, 409)
        self.assertEqual(self.event(url, "cancel_clicked").status_code, 409)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.event(url, "shown").status_code, 404)
        self.client.force_authenticate(self.owner)
        with self.settings(SAFEFLOW_FROZEN_WORLD_IDS=[str(self.world.pk)]):
            self.assertEqual(self.event(url, "shown").status_code, 403)
        self.assertFalse(any(row["kind"].startswith("warning_") for row in self.client.get(url).data["journal"]))

    def test_other_version_extra_fields_and_malformed_event_are_rejected(self):
        url = self.create()
        for body in (
            {"version": "transfer-warning.v2", "event": "shown"},
            {"version": "transfer-warning.v1", "event": "shown", "gold": True},
            {"version": "transfer-warning.v1", "event": ["shown"]},
        ):
            self.assertEqual(self.client.post(url + "warning/", body, format="json").status_code, 400)
        self.assertEqual(len(self.client.get(url).data["journal"]), 1)
