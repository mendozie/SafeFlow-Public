"""RR01 risk selection at the existing HTTP and PostgreSQL money boundary."""

from datetime import timedelta

from cryptography.hazmat.primitives.asymmetric import ec
from django.db import DatabaseError, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from bank import test_transaction_authorization as ta01
from bank.models import Account, Journal, Ledger, Payment
from bank.services import process_due


@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8816",
    SAFEFLOW_RR01_ENABLED=True,
)
class RR01PolicyTests(TestCase):
    setUp = ta01.AuthorizationTests.setUp
    transfer = ta01.AuthorizationTests.transfer
    enroll_fixture = ta01.AuthorizationTests.enroll_fixture
    challenge = ta01.AuthorizationTests.challenge
    complete = ta01.AuthorizationTests.complete

    def assertion(self, options, **kwargs):
        return ta01.AuthorizationTests.assertion(self, options, origin="http://localhost:8816", **kwargs)

    def configure(self, thresholds=(2, None), device_context="known"):
        self.world.financial_policy = {
            "rr01_policy": {"thresholds": list(thresholds), "device_context": device_context}
        }
        self.world.save(update_fields=["financial_policy"])

    def test_known_session_low_score_allows_without_independent_flag(self):
        self.configure()
        response = self.transfer()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["state"], "settled")
        self.assertEqual(response.data["policy"]["version"], "rr01-policy.v1")
        self.assertEqual(response.data["assessment"]["sender"]["score"], 1)
        self.assertFalse(response.data["policy"].get("independent_authorization", False))
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("87655", "0"))

    def test_explicit_terminal_drain_releases_challenge_reserve(self):
        self.configure(device_context="new")
        payment = self.transfer().data
        self.assertEqual(payment["state"], "awaiting_confirmation")
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").status_code, 403)
        start = self.world.clock
        self.world.clock += timedelta(hours=48)
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        response = self.client.get(f"/api/transfers/{payment['id']}/").data
        self.assertEqual(response["state"], "expired")
        self.assertEqual(Journal.objects.get(payment_id=payment["id"], kind="expired").at, start + timedelta(hours=48))
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("100000", "0"))

    def test_future_bank_receipts_are_absent_from_public_observation(self):
        self.configure()
        before = self.world.clock
        self.world.clock += timedelta(hours=1)
        self.world.save(update_fields=["clock"])
        self.assertEqual(self.transfer("future").data["state"], "settled")
        self.world.clock = before
        self.world.save(update_fields=["clock"])
        target = self.transfer("earlier").json()
        self.assertTrue(target["assessment"]["sender"]["recipient_new"])
        self.assertEqual(target["assessment"]["observation"]["settlements"], [])
        self.assertEqual(target["assessment"]["observation"]["attempts"], [])

    def test_changed_session_challenge_binds_policy_and_requires_real_proof(self):
        self.configure(device_context="new")
        self.enroll_fixture()
        payment = self.transfer().data
        self.assertEqual(payment["state"], "awaiting_confirmation")
        options = self.challenge(payment)
        self.assertEqual(options.status_code, 200, options.data)
        self.assertEqual(options.data["binding"].get("research_policy"), payment["policy"])
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").status_code, 403)
        proof = self.assertion(options.data)
        result = self.complete(payment, proof)
        self.assertEqual((result.status_code, result.data["state"]), (200, "settled"))
        self.assertEqual(self.complete(payment, proof).status_code, 409)
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("87655", "0"))

    def test_rr01_world_requires_enabled_settings_and_supported_configuration(self):
        self.configure()
        with override_settings(SAFEFLOW_RR01_ENABLED=False):
            self.assertEqual(self.transfer("disabled").status_code, 400)
        invalid = [
            None,
            {},
            {"thresholds": [4, None], "device_context": "known"},
            {"thresholds": [True, None], "device_context": "known"},
            {"thresholds": [2, None], "device_context": "actor_truth"},
            {"thresholds": [2, None], "device_context": "known", "truth": False},
        ]
        for index, config in enumerate(invalid):
            self.world.financial_policy = {"rr01_policy": config}
            self.world.save(update_fields=["financial_policy"])
            self.assertEqual(self.transfer(f"invalid-{index}").status_code, 400)
        for other in ({"enable_cash": True}, {"independent_p2p": True}, {"unknown_mode": True}):
            self.configure()
            self.world.financial_policy.update(other)
            self.world.save(update_fields=["financial_policy"])
            self.assertEqual(self.transfer(f"unsupported-{next(iter(other))}").status_code, 400)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["available_minor"], "100000")

    def test_enabled_setting_without_world_opt_in_keeps_legacy_confirmation(self):
        self.world.financial_policy = {}
        self.world.rule_config = {"amount_threshold_rub": 1}
        self.world.save(update_fields=["financial_policy", "rule_config"])
        payment = self.transfer().data
        self.assertEqual(payment["state"], "awaiting_confirmation")
        self.assertEqual(payment["policy"]["version"], "policy.v1")
        self.assertFalse(payment["policy"].get("independent_authorization", False))
        result = self.client.post(f"/api/transfers/{payment['id']}/confirm/")
        self.assertEqual(result.data["state"], "settled")
        self.assertEqual(Ledger.objects.filter(payment_id=payment["id"]).count(), 2)

    def test_pending_attempts_count_velocity_but_not_settled_recipient_or_amount_history(self):
        self.configure((0, None))
        for index in range(3):
            self.assertEqual(self.transfer(f"pending-{index}").data["state"], "awaiting_confirmation")
        self.configure()
        payment = self.transfer("after-pending").data
        sender = payment["assessment"]["sender"]
        self.assertTrue(sender["recipient_new"])
        self.assertTrue(sender["velocity"])
        self.assertIsNone(sender["unusual_amount"])
        self.assertEqual(sender["amount_history_count"], 0)
        self.assertEqual(payment["state"], "awaiting_confirmation")
        self.assertEqual(Ledger.objects.count(), 0)

    def test_same_clock_settled_receipts_make_recipient_familiar(self):
        self.configure()
        self.assertEqual(self.transfer("prior").data["state"], "settled")
        payment = self.transfer("next").json()
        self.assertFalse(payment["assessment"]["sender"]["recipient_new"])
        self.assertEqual(payment["assessment"]["sender"]["score"], 0)
        self.assertEqual(len(payment["assessment"]["observation"]["settlements"]), 1)
        self.assertEqual(len(payment["assessment"]["settlement_provenance"][0]["ledger"]), 2)

    def test_registered_decline_threshold_never_reserves_or_moves_money(self):
        self.configure()
        history_target = Account.objects.create(world=self.world, owner=self.payee, name="Prior payee")
        for index in range(5):
            response = self.transfer(f"settled-{index}", target=str(history_target.pk), amount_minor="1000")
            self.assertEqual(response.data["state"], "settled")
        self.configure((1, 5), "new")
        payment = self.transfer("final-decline").data
        self.assertEqual(payment["assessment"]["sender"]["score"], 5)
        self.assertEqual(payment["state"], "declined")
        self.assertEqual(payment["policy"]["risk_action"], "final_decline")
        self.assertEqual(Ledger.objects.filter(payment_id=payment["id"]).count(), 0)
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("95000", "0"))

    def test_wrong_key_and_foreign_owner_do_not_authorize_and_mutations_are_immutable(self):
        self.configure(device_context="new")
        self.enroll_fixture()
        payment = self.transfer().data
        options = self.challenge(payment).data
        wrong = self.assertion(options, key=ec.generate_private_key(ec.SECP256R1()))
        self.assertEqual(self.complete(payment, wrong).status_code, 403)
        self.client.force_authenticate(self.payee)
        self.assertEqual(self.challenge(payment).status_code, 404)
        self.assertEqual(self.complete(payment, self.assertion(options)).status_code, 404)
        self.assertEqual(self.transfer("foreign").status_code, 403)
        self.client.force_authenticate(self.owner)
        for change in ({"amount": 1}, {"target": self.source}, {"source": self.target}, {"policy": {}}):
            with self.assertRaises(DatabaseError), transaction.atomic():
                Payment.objects.filter(pk=payment["id"]).update(**change)
        self.assertEqual(Ledger.objects.count(), 0)
        self.assertEqual(self.complete(payment, self.assertion(options)).data["state"], "settled")


@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8816",
    SAFEFLOW_RR01_ENABLED=True,
)
class RR01ConcurrencyTests(TransactionTestCase):
    def setUp(self):
        ta01.AuthorizationTests.setUp(self)
        RR01PolicyTests.configure(self, device_context="new")

    transfer = ta01.AuthorizationTests.transfer
    enroll_fixture = ta01.AuthorizationTests.enroll_fixture
    challenge = ta01.AuthorizationTests.challenge
    assertion = RR01PolicyTests.assertion
    race = ta01.AuthorizationConcurrencyTests.race
    assert_money = ta01.AuthorizationConcurrencyTests.assert_money
    test_concurrent_assertions_move_money_once = (
        ta01.AuthorizationConcurrencyTests.test_concurrent_assertions_move_money_once
    )
    test_cancel_and_assertion_have_one_conserving_terminal_outcome = (
        ta01.AuthorizationConcurrencyTests.test_cancel_and_assertion_have_one_conserving_terminal_outcome
    )
    test_concurrent_password_creates_one_reserve_no_settlement = (
        ta01.AuthorizationConcurrencyTests.test_concurrent_password_creates_one_reserve_no_settlement
    )
