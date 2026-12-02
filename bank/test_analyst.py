"""Analyst HTTP contract against PostgreSQL, including actual money effects."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase, override_settings

from bank.analyst import urlpatterns as analyst_patterns
from bank.models import Account, World
from bank.origin_test_client import OriginAPIClient as APIClient
from bank.urls import urlpatterns as main_patterns

urlpatterns = [*analyst_patterns, *main_patterns]


@override_settings(ROOT_URLCONF="bank.test_analyst")
class AnalystTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.alice = users.objects.create_user("alice")
        self.bob = users.objects.create_user("bob")
        self.analyst = users.objects.create_user("analyst")
        self.analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        self.world = World.objects.create(name="analyst world")
        self.source = Account.objects.create(world=self.world, owner=self.alice, name="Alice", balance=1000000)
        self.target = Account.objects.create(world=self.world, owner=self.bob, name="Bob", balance=100000)
        self.client = APIClient()
        self.client.force_authenticate(self.alice)
        self.payment = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "10000",
                "idempotency_key": "original",
            },
            format="json",
        ).data

    def test_client_cannot_write_analyst_conclusion(self):
        response = self.client.post(
            f"/api/analyst/payments/{self.payment['id']}/case/",
            {"conclusion": "fraud", "note": "review"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_case_conclusion_does_not_rewrite_assessment(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        saved = self.client.post(
            url,
            {
                "conclusion": "fraud",
                "note": "analyst finding",
                "expected_revision": None,
                "change_id": "00000000-0000-4000-8000-000000000001",
            },
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        detail = self.client.get(f"/api/analyst/payments/{self.payment['id']}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["assessment"], self.payment["assessment"])
        self.assertEqual(detail.data["case"]["conclusion"], "fraud")
        self.assertEqual(detail.data["audit"][-1]["kind"], "case_updated")

    def test_stale_case_revision_cannot_replace_newer_conclusion(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        first = self.client.post(
            url,
            {
                "conclusion": "fraud",
                "note": "first",
                "expected_revision": None,
                "change_id": "00000000-0000-4000-8000-000000000002",
            },
            format="json",
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["revision"], 1)
        stale = self.client.post(
            url,
            {
                "conclusion": "legitimate",
                "note": "stale",
                "expected_revision": None,
                "change_id": "00000000-0000-4000-8000-000000000003",
            },
            format="json",
        )
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual(stale.data["current"]["revision"], 1)
        self.assertEqual(self.client.get(url).data["note"], "first")
        second = self.client.post(
            url,
            {
                "conclusion": "legitimate",
                "note": "second",
                "expected_revision": 1,
                "change_id": "00000000-0000-4000-8000-000000000004",
            },
            format="json",
        )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(second.data["revision"], 2)
        retry = self.client.post(
            url,
            {
                "conclusion": "fraud",
                "note": "first",
                "expected_revision": None,
                "change_id": "00000000-0000-4000-8000-000000000002",
            },
            format="json",
        )
        self.assertEqual(retry.status_code, 409, retry.data)
        self.assertEqual(self.client.get(url).data["note"], "second")

    def test_case_save_requires_revision_precondition(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        missing = self.client.post(url, {"conclusion": "fraud", "note": "no version"}, format="json")
        self.assertEqual(missing.status_code, 400, missing.data)
        self.assertIsNone(self.client.get(url).data)

    def test_case_retry_after_lost_response_does_not_create_second_revision(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        body = {
            "conclusion": "fraud",
            "note": "reviewed",
            "expected_revision": None,
            "change_id": "00000000-0000-4000-8000-000000000005",
        }
        first = self.client.post(url, body, format="json")
        retry = self.client.post(url, body, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["revision"], first.data["revision"])
        self.assertEqual(retry.data["last_change_id"], body["change_id"])
        detail = self.client.get(f"/api/analyst/payments/{self.payment['id']}/").data
        self.assertEqual([entry["kind"] for entry in detail["audit"]].count("case_updated"), 1)

    def test_case_change_id_cannot_be_reused_for_another_body(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        body = {
            "conclusion": "fraud",
            "note": "reviewed",
            "expected_revision": None,
            "change_id": "00000000-0000-4000-8000-000000000006",
        }
        self.assertEqual(self.client.post(url, body, format="json").status_code, 200)
        changed = self.client.post(url, {**body, "note": "another"}, format="json")
        self.assertEqual(changed.status_code, 409, changed.data)
        self.assertEqual(self.client.get(url).data["note"], "reviewed")

    def test_case_note_preserves_the_text_submitted_by_editor(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/case/"
        saved = self.client.post(
            url,
            {
                "conclusion": "inconclusive",
                "note": "  Needs another look.  ",
                "expected_revision": None,
                "change_id": "00000000-0000-4000-8000-000000000007",
            },
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(saved.data["note"], "  Needs another look.  ")

    def test_partial_refund_is_separate_idempotent_money_effect(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/payments/{self.payment['id']}/refund/"
        body = {"amount_minor": "4000", "idempotency_key": "return-1", "reason": "approved"}
        first = self.client.post(url, body, format="json")
        self.assertEqual(first.status_code, 201, getattr(first, "data", None))
        retry = self.client.post(url, body, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(first.data["id"], retry.data["id"])
        self.assertEqual(first.data["refund_of"], self.payment["id"])
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "994000")
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "106000")

    def test_rule_configuration_is_audited_and_weights_change_evaluation(self):
        from bank.analyst import rule_assessment

        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/worlds/{self.world.pk}/rules/"
        before = self.client.get(url)
        self.assertEqual(before.status_code, 200)
        config = before.data["config"]
        rule = "new_recipient_amount.v1"
        config.update(enabled=[rule], amount_threshold_rub=50, weights={rule: 0.0})
        saved = self.client.post(url, config, format="json")
        self.assertEqual(saved.status_code, 200, saved.data)
        row = {
            "recipient_new": 1.0,
            "device_changed": 0.0,
            "amount_rub": 100.0,
            "count_1h": 0.0,
            "night": 0.0,
            "recipient_unknown": 0.0,
            "device_unknown": 0.0,
        }
        self.assertFalse(rule_assessment(row, saved.data["config"])["flagged"])
        config["weights"][rule] = 2.0
        updated = self.client.post(url, config, format="json")
        self.assertTrue(rule_assessment(row, updated.data["config"])["flagged"])
        self.assertEqual(len(updated.data["audit"]), 2)
        original = self.client.get(f"/api/analyst/payments/{self.payment['id']}/")
        self.assertEqual(original.data["assessment"], self.payment["assessment"])

    def refund(self, **changes):
        self.client.force_authenticate(self.analyst)
        return self.client.post(
            f"/api/analyst/payments/{self.payment['id']}/refund/",
            {"amount_minor": "6000", "idempotency_key": "return", "reason": "reviewed"} | changes,
            format="json",
        )

    def test_total_refunds_cannot_exceed_original_and_key_body_cannot_change(self):
        self.assertEqual(self.refund().status_code, 201)
        self.assertEqual(self.refund(amount_minor="6001").status_code, 409)
        self.assertEqual(self.refund(amount_minor="5000", idempotency_key="second").status_code, 409)
        self.assertEqual(self.refund(amount_minor="4000", idempotency_key="second").status_code, 201)
        self.assertEqual(self.refund(amount_minor="1", idempotency_key="third").status_code, 409)
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "1000000")

    def test_reserved_recipient_funds_cannot_fund_refund(self):
        self.target.refresh_from_db()
        self.target.reserved = self.target.balance - 1000
        self.target.save()
        self.assertEqual(self.refund().status_code, 400)
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "990000")
        self.client.force_authenticate(self.analyst)
        original = self.client.get(f"/api/analyst/payments/{self.payment['id']}/").data
        self.assertEqual(original["refunds"], [])
        self.assertEqual(original["audit"], [])

    def test_refund_of_refund_and_unsettled_original_are_rejected(self):
        refund = self.refund()
        repeated = self.client.post(
            f"/api/analyst/payments/{refund.data['id']}/refund/",
            {"amount_minor": "1", "idempotency_key": "reverse", "reason": "invalid"},
            format="json",
        )
        self.assertEqual(repeated.status_code, 409)
        self.client.force_authenticate(self.alice)
        fresh = Account.objects.create(world=self.world, owner=self.bob, name="fresh")
        pending = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(fresh.pk),
                "amount_minor": "600000",
                "idempotency_key": "pending",
            },
            format="json",
        )
        self.assertEqual(pending.data["state"], "awaiting_confirmation")
        self.client.force_authenticate(self.analyst)
        response = self.client.post(
            f"/api/analyst/payments/{pending.data['id']}/refund/",
            {"amount_minor": "1", "idempotency_key": "pending-return", "reason": "invalid"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)

    def test_client_and_researcher_cannot_read_or_mutate_analyst_data(self):
        urls = [
            "/api/analyst/payments/",
            f"/api/analyst/payments/{self.payment['id']}/",
            "/api/analyst/cases/",
            "/api/analyst/worlds/",
            f"/api/analyst/worlds/{self.world.pk}/rules/",
        ]
        for research in (False, True):
            if research:
                self.alice.groups.add(Group.objects.get_or_create(name="researcher")[0])
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 403, url)
            self.assertEqual(
                self.client.post(f"/api/analyst/worlds/{self.world.pk}/rules/", {}, format="json").status_code, 403
            )
            self.assertEqual(
                self.client.post(f"/api/analyst/payments/{self.payment['id']}/refund/", {}, format="json").status_code,
                403,
            )

    def test_invalid_rules_and_money_do_not_create_effects(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/worlds/{self.world.pk}/rules/"
        for config in (
            {"weights": {"unknown": 1}},
            {"weights": {"new_recipient_amount.v1": -1}},
            {"weights": {"new_recipient_amount.v1": True}},
            {"weights": {"new_recipient_amount.v1": 1e308, "new_recipient_device.v1": 1e308}},
            {"flag_threshold": 0},
            {"actor": "fraud"},
        ):
            self.assertEqual(self.client.post(url, config, format="json").status_code, 400)
        self.assertEqual(self.client.get(url).data["audit"], [])
        for amount in (0, 10, "01", "-1", "1.5"):
            self.assertEqual(self.refund(amount_minor=amount).status_code, 400)

    def test_real_session_refund_requires_csrf_and_handles_lazy_user(self):
        self.analyst.set_password("test-pass")
        self.analyst.save()
        browser = APIClient(enforce_csrf_checks=True)
        browser.get("/api/session/")
        csrf = browser.cookies["csrftoken"].value
        login = browser.post(
            "/api/login/", {"username": "analyst", "password": "test-pass"}, format="json", HTTP_X_CSRFTOKEN=csrf
        )
        self.assertEqual(login.status_code, 200)
        csrf = browser.cookies["csrftoken"].value
        url = f"/api/analyst/payments/{self.payment['id']}/refund/"
        body = {"amount_minor": "1000", "idempotency_key": "session-return", "reason": "approved"}
        self.assertEqual(browser.post(url, body, format="json").status_code, 403)
        self.assertEqual(browser.post(url, body, format="json", HTTP_X_CSRFTOKEN=csrf).status_code, 201)

    def test_config_change_only_affects_next_real_payment(self):
        self.client.force_authenticate(self.analyst)
        rule = "new_recipient_amount.v1"
        url = f"/api/analyst/worlds/{self.world.pk}/rules/"
        self.client.post(url, {"enabled": [rule], "amount_threshold_rub": 50, "weights": {rule: 2}}, format="json")
        self.client.force_authenticate(self.alice)
        fresh = Account.objects.create(world=self.world, owner=self.bob, name="new target")
        next_payment = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(fresh.pk),
                "amount_minor": "10000",
                "idempotency_key": "after-rules",
            },
            format="json",
        )
        self.assertEqual(next_payment.data["state"], "awaiting_confirmation")
        self.assertEqual(next_payment.data["assessment"]["rules"]["score"], 2)
        self.client.force_authenticate(self.analyst)
        original = self.client.get(f"/api/analyst/payments/{self.payment['id']}/").data
        self.assertEqual(original["state"], "settled")
        self.assertEqual(original["assessment"], self.payment["assessment"])

    def test_policy_permissions_validation_and_replay_freeze(self):
        from bank.replay_models import ReplayRun

        url = f"/api/analyst/worlds/{self.world.pk}/policy/"
        config = {"flagged_action": "decline", "cooling_confirmation": True}
        for actor in (self.alice, self.bob):
            actor.groups.add(Group.objects.get_or_create(name="researcher")[0])
            self.client.force_authenticate(actor)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, config, format="json").status_code, 403)
        self.client.force_authenticate(self.analyst)
        original = self.client.get(url).data["config"]
        for invalid in (
            [],
            {**config, "flagged_action": "allow"},
            {**config, "cooling_confirmation": "false"},
            {**config, "unknown": 1},
        ):
            self.assertEqual(self.client.post(url, invalid, format="json").status_code, 400)
        run = ReplayRun.objects.create(owner=self.alice, world=self.world, idempotency_key="policy-freeze", config={})
        for state in ("queued", "running", "paused", "failed"):
            run.state = state
            run.save(update_fields=["state"])
            self.assertEqual(self.client.post(url, config, format="json").status_code, 409)
        unchanged = self.client.get(url).data
        self.assertEqual(unchanged["config"], original)
        self.assertEqual(unchanged["audit"], [])

    def test_policy_api_makes_cooling_reachable_and_preserves_old_decisions(self):
        self.client.force_authenticate(self.analyst)
        url = f"/api/analyst/worlds/{self.world.pk}/policy/"
        saved = self.client.post(url, {"flagged_action": "cool_off", "cooling_confirmation": False}, format="json")
        self.assertEqual(saved.status_code, 200, getattr(saved, "data", None))
        self.assertEqual(saved.data["config"]["flagged_action"], "cool_off")
        self.client.force_authenticate(self.alice)
        fresh = Account.objects.create(world=self.world, owner=self.bob, name="cooling target")
        payment = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(fresh.pk),
                "amount_minor": "600000",
                "idempotency_key": "policy-cooling",
            },
            format="json",
        ).data
        self.assertEqual(payment["state"], "cooling_off")
        self.assertFalse(payment["policy"]["requires_confirmation"])
        self.client.force_authenticate(self.analyst)
        changed = self.client.post(url, {"flagged_action": "decline", "cooling_confirmation": True}, format="json")
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(len(changed.data["audit"]), 2)
        preserved = self.client.get(f"/api/analyst/payments/{payment['id']}/").data
        self.assertEqual(preserved["policy"], payment["policy"])
        self.assertEqual(preserved["assessment"], payment["assessment"])
        self.client.post(f"/api/analyst/worlds/{self.world.pk}/rules/", {"amount_threshold_rub": 50}, format="json")
        self.client.force_authenticate(self.alice)
        self.source.refresh_from_db()
        before = (self.source.balance, self.source.reserved)
        declined_target = Account.objects.create(world=self.world, owner=self.bob, name="declined target")
        declined = self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(declined_target.pk),
                "amount_minor": "300000",
                "idempotency_key": "policy-decline",
            },
            format="json",
        )
        self.assertEqual(declined.data["state"], "declined")
        self.source.refresh_from_db()
        self.assertEqual((self.source.balance, self.source.reserved), before)
        self.client.force_authenticate(self.analyst)
        self.analyst.groups.add(Group.objects.get_or_create(name="researcher")[0])
        self.client.post(f"/api/worlds/{self.world.pk}/advance/", {"seconds": 48 * 3600}, format="json")
        settled = self.client.get(f"/api/analyst/payments/{payment['id']}/").data
        self.assertEqual(settled["state"], "settled")


@override_settings(ROOT_URLCONF="bank.test_analyst")
class RefundConcurrencyTests(TransactionTestCase):
    setUp = AnalystTests.setUp

    def test_different_analysts_cannot_race_past_original_amount(self):
        from concurrent.futures import ThreadPoolExecutor

        from django.db import close_old_connections

        second = get_user_model().objects.create_user("analyst2")
        second.groups.add(Group.objects.get(name="analyst"))

        def send(actor):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(actor)
                return client.post(
                    f"/api/analyst/payments/{self.payment['id']}/refund/",
                    {"amount_minor": "7000", "idempotency_key": "race", "reason": "reviewed"},
                    format="json",
                ).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(send, [self.analyst, second]))
        self.assertEqual(sorted(statuses), [201, 409])
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.client.get("/api/accounts/").data[0]["balance_minor"], "997000")

    def test_two_first_case_saves_only_one_wins(self):
        from concurrent.futures import ThreadPoolExecutor

        from django.db import close_old_connections

        second = get_user_model().objects.create_user("analyst-case-2")
        second.groups.add(Group.objects.get(name="analyst"))
        url = f"/api/analyst/payments/{self.payment['id']}/case/"

        def send(index, actor):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(actor)
                return client.post(
                    url,
                    {
                        "conclusion": "fraud" if index == 1 else "legitimate",
                        "note": f"review {index}",
                        "expected_revision": None,
                        "change_id": f"00000000-0000-4000-8000-{index:012d}",
                    },
                    format="json",
                ).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda pair: send(*pair), [(1, self.analyst), (2, second)]))
        self.assertEqual(sorted(statuses), [200, 409])
        self.client.force_authenticate(self.analyst)
        self.assertEqual(self.client.get(url).data["revision"], 1)
