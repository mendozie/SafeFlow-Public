"""RR01-L1 calendar and proper owner-response controls on the actual bank API."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils.dateparse import parse_datetime

from bank import test_rr_policy as rr01
from bank.authorization_models import PaymentAuthorization
from bank.financial_models import FinancialEvent
from bank.models import Account, AuditEntry, Journal, Ledger
from bank.services import process_due


@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8816",
    SAFEFLOW_RR01_ENABLED=True,
    SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=None,
)
class RR01LegalProfileTests(TestCase):
    transfer = rr01.RR01PolicyTests.transfer
    enroll_fixture = rr01.RR01PolicyTests.enroll_fixture
    challenge = rr01.RR01PolicyTests.challenge
    assertion = rr01.RR01PolicyTests.assertion
    complete = rr01.RR01PolicyTests.complete

    def setUp(self):
        rr01.RR01PolicyTests.setUp(self)
        self.configure()

    def configure(self, thresholds=(2, None), context="new", clock=None):
        self.world.financial_policy = {
            "rr01_policy": {
                "thresholds": list(thresholds),
                "device_context": context,
                "action_profile": "ordinary_account_confirm",
            }
        }
        if clock is not None:
            self.world.clock = clock
        self.world.save(update_fields=["financial_policy", "clock"])

    def test_notice_and_window_anchor_at_suspension_moscow_day(self):
        self.configure(clock=datetime(2026, 10, 13, 22, 0, tzinfo=timezone.utc))
        response = self.transfer()
        self.assertEqual(response.status_code, 201, response.data)
        payment = response.json()
        self.assertEqual(payment["state"], "awaiting_confirmation")
        self.assertEqual(payment["policy"]["action_profile"], "ordinary_account_confirm")
        self.assertEqual(parse_datetime(payment["deadline"]), datetime(2026, 10, 15, 21, 0, tzinfo=timezone.utc))
        self.assertEqual(parse_datetime(payment["policy"]["initial_acceptance_suspended_at"]), self.world.clock)
        self.assertEqual(payment["policy"]["requested_information"], {"voluntary": True})
        self.assertEqual([row["kind"] for row in payment["journal"]].count("rr01_notice"), 1)

    def test_valid_owner_proof_requires_requested_information_then_settles_immediately(self):
        self.enroll_fixture()
        payment = self.transfer().json()
        options = self.challenge(payment).json()
        proof = self.assertion(options)
        self.assertEqual(self.complete(payment, proof).status_code, 400)
        self.assertEqual(
            self.complete(payment, proof | {"response_information": {"voluntary": False}}).status_code, 400
        )
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/confirm/").status_code, 403)
        result = self.complete(payment, proof | {"response_information": {"voluntary": True}})
        self.assertEqual((result.status_code, result.data["state"]), (200, "settled"))
        self.assertEqual(result.data["confirmed_at"], self.world.clock)
        info = [row for row in result.data["journal"] if row["kind"] == "rr01_response_information"]
        self.assertEqual(len(info), 1)
        self.assertEqual(info[0]["payload"]["response_information"], {"voluntary": True})
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "87655")

    def test_expired_nonce_refreshes_same_payment_old_proof_rejected_fresh_proof_settles(self):
        self.enroll_fixture()
        payment = self.transfer().json()
        original = self.challenge(payment).json()
        stale = self.assertion(original) | {"response_information": {"voluntary": True}}
        expiry = PaymentAuthorization.objects.get(payment_id=payment["id"]).expires_at
        with patch("bank.authorization.timezone.now", return_value=expiry + timedelta(seconds=1)):
            renewed = self.challenge(payment)
            self.assertEqual(renewed.status_code, 200, renewed.data)
            self.assertNotEqual(original["publicKey"]["challenge"], renewed.json()["publicKey"]["challenge"])
            self.assertEqual(renewed.json()["binding"], original["binding"])
            self.assertEqual(self.complete(payment, stale).status_code, 403)
            fresh = self.assertion(renewed.json()) | {"response_information": {"voluntary": True}}
            result = self.complete(payment, fresh)
            self.assertEqual((result.status_code, result.data["state"]), (200, "settled"))
            self.assertEqual(self.complete(payment, fresh).status_code, 409)
        self.assertEqual(len([row for row in result.data["journal"] if row["kind"] == "rr01_challenge_refreshed"]), 1)

    def test_calendar_window_end_denies_proof_and_exact_deadline_drain_releases_reserve(self):
        self.configure(clock=datetime(2026, 10, 13, 20, 0, tzinfo=timezone.utc))
        self.enroll_fixture()
        payment = self.transfer().json()
        proof = self.assertion(self.challenge(payment).json()) | {"response_information": {"voluntary": True}}
        deadline = datetime(2026, 10, 14, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(parse_datetime(payment["deadline"]), deadline)
        self.world.clock = deadline
        self.world.save(update_fields=["clock"])
        self.assertEqual(self.challenge(payment).status_code, 409)
        self.assertEqual(self.complete(payment, proof).status_code, 409)
        self.world.clock += timedelta(hours=48)
        self.world.save(update_fields=["clock"])
        process_due(self.world.pk)
        self.assertEqual(self.client.get(f"/api/transfers/{payment['id']}/").data["state"], "expired")
        self.assertEqual(Journal.objects.get(payment_id=payment["id"], kind="expired").at, deadline)
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("100000", "0"))

    def test_last_second_in_calendar_window_can_settle_without_waiting(self):
        self.configure(clock=datetime(2026, 10, 13, 20, 0, tzinfo=timezone.utc))
        self.enroll_fixture()
        payment = self.transfer().json()
        self.world.clock = datetime(2026, 10, 14, 20, 59, 59, tzinfo=timezone.utc)
        self.world.save(update_fields=["clock"])
        options = self.challenge(payment).json()
        self.assertEqual(options["notice"], payment["policy"]["notice"])
        self.assertEqual(options["requested_information"], {"voluntary": True})
        proof = self.assertion(options) | {"response_information": {"voluntary": True}}
        result = self.complete(payment, proof)
        self.assertEqual(
            (result.status_code, result.data["state"], result.data["confirmed_at"]), (200, "settled", self.world.clock)
        )

    def test_upper_threshold_keeps_proposal_but_capable_persistent_owner_can_execute(self):
        rr01.RR01PolicyTests.configure(self)
        history_target = Account.objects.create(world=self.world, owner=self.payee, name="History target")
        for index in range(5):
            self.assertEqual(
                self.transfer(f"prior-{index}", target=str(history_target.pk), amount_minor="1000").data["state"],
                "settled",
            )
        self.configure((1, 5))
        self.enroll_fixture()
        payment = self.transfer("target").json()
        self.assertEqual(payment["policy"]["proposed_action"], "final_decline")
        self.assertEqual(payment["policy"]["executed_action"], "independent_challenge")
        self.assertTrue(payment["policy"]["permanent_decline_not_admitted"])
        proof = self.assertion(self.challenge(payment).json()) | {"response_information": {"voluntary": True}}
        result = self.complete(payment, proof)
        self.assertEqual((result.status_code, result.data["state"]), (200, "settled"))
        self.assertEqual(Ledger.objects.filter(payment_id=payment["id"]).count(), 2)

    def test_proper_information_does_not_replace_valid_key_up_uv_or_origin(self):
        self.enroll_fixture()
        payment = self.transfer().json()
        options = self.challenge(payment).json()
        for invalid in (
            {"key": ec.generate_private_key(ec.SECP256R1())},
            {"flags": 1},
            {"flags": 4},
            {"rp": "other.example"},
        ):
            proof = self.assertion(options, **invalid) | {"response_information": {"voluntary": True}}
            self.assertEqual(self.complete(payment, proof).status_code, 403)
        proof = rr01.ta01.AuthorizationTests.assertion(self, options, origin="https://other.example") | {
            "response_information": {"voluntary": True}
        }
        self.assertEqual(self.complete(payment, proof).status_code, 403)
        self.assertEqual(Ledger.objects.count(), 0)

    def test_missing_provider_is_explicit_unknown_qualification_gap(self):
        self.configure(context="known")
        payment = self.transfer().json()
        self.assertEqual(
            payment["assessment"]["mandatory_incident"], {"status": "PENDING_PROVIDER", "active_mature_qualified": None}
        )

    def test_invalid_provider_boolean_cannot_be_used_as_qualified_floor(self):
        with override_settings(SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=lambda instruction: True):
            response = self.transfer()
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Ledger.objects.count(), 0)

    def public_incident_provider(self, *, retracted=False):
        """Actual B captures over immutable bank receipts; explicit model clocks."""
        from scripts.phase4.receiver_information import IncidentSourceSnapshot
        from scripts.phase4.receiver_information_bank import (
            capture_case_revision,
            capture_owner_report,
            capture_settlement,
        )
        from scripts.phase4.receiver_observation_v1 import ObservationCutoff

        decision = datetime(2026, 10, 14, 12, tzinfo=timezone.utc)
        rr01.RR01PolicyTests.configure(self)
        self.world.clock = decision - timedelta(hours=4)
        self.world.save(update_fields=["clock"])
        prior = self.transfer("related", amount_minor="1000").json()
        self.assertEqual(prior["state"], "settled")
        settlement = capture_settlement(
            prior["id"],
            world_id=str(self.world.pk),
            available_at=decision - timedelta(hours=3),
            ingestion_sequence=1,
            financial_cutoff_pk=FinancialEvent.objects.latest("pk").pk + 1,
        )
        report = capture_owner_report(
            settlement,
            actor_id=self.owner.pk,
            report_id="rr01-l1-owned-report",
            evidence_reference="explicit-synthetic-owner-receipt",
            reported_at=decision - timedelta(hours=2),
            first_observed_at=decision - timedelta(minutes=90),
            ingestion_sequence=2,
        )
        analyst = get_user_model().objects.create_user("rr01-l1-source-analyst")
        analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        revisions = []
        self.client.force_authenticate(analyst)
        with override_settings(ROOT_URLCONF="bank.urls"):
            for index, conclusion in enumerate(("fraud", "legitimate") if retracted else ("fraud",)):
                response = self.client.post(
                    f"/api/analyst/payments/{prior['id']}/case/",
                    {
                        "conclusion": conclusion,
                        "note": "Free text is excluded from source projection",
                        "expected_revision": index or None,
                        "change_id": str(uuid.uuid4()),
                    },
                    format="json",
                )
                self.assertEqual(response.status_code, 200, response.data)
                audit = AuditEntry.objects.filter(payment_id=prior["id"], kind="case_updated").latest("pk")
                received = decision - timedelta(minutes=60 if index == 0 else 15)
                revisions.append(
                    capture_case_revision(
                        audit.pk,
                        world_id=str(self.world.pk),
                        first_observed_at=received,
                        decision_available_at=received,
                        ingestion_sequence=3 + index,
                        owner_report=report,
                    )
                )
        self.client.force_authenticate(self.owner)
        self.configure(context="known", clock=decision)

        def provider(instruction):
            cutoff = ObservationCutoff(
                datetime.fromtimestamp(instruction.decision_at, timezone.utc), instruction.decision_sequence
            )
            return (
                IncidentSourceSnapshot("bank-incidents", str(self.world.pk), str(self.target.pk), cutoff, True),
                tuple(revisions),
                (report,),
                (settlement,),
            )

        return provider

    def test_actual_qualified_incident_floor_turns_low_sender_allow_into_notified_challenge(self):
        provider = self.public_incident_provider()
        with override_settings(SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=provider):
            response = self.transfer("target")
        self.assertEqual(response.status_code, 201, response.data)
        payment = response.json()
        self.assertEqual(payment["assessment"]["sender"]["score"], 0)
        self.assertEqual(payment["policy"]["proposed_action"], "allow")
        self.assertEqual(payment["policy"]["executed_action"], "independent_challenge")
        self.assertTrue(payment["assessment"]["mandatory_incident"]["active_mature_qualified"])
        self.assertEqual(payment["state"], "awaiting_confirmation")

    def test_latest_actual_retraction_removes_incident_floor(self):
        provider = self.public_incident_provider(retracted=True)
        with override_settings(SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=provider):
            response = self.transfer("target")
        self.assertEqual(response.status_code, 201, response.data)
        payment = response.json()
        self.assertFalse(payment["assessment"]["mandatory_incident"]["active_mature_qualified"])
        self.assertEqual(payment["state"], "settled")


@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8816",
    SAFEFLOW_RR01_ENABLED=True,
    SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=None,
)
class RR01L1ConcurrencyTests(TransactionTestCase):
    setUp = RR01LegalProfileTests.setUp
    configure = RR01LegalProfileTests.configure
    transfer = rr01.RR01PolicyTests.transfer
    enroll_fixture = rr01.RR01PolicyTests.enroll_fixture
    challenge = rr01.RR01PolicyTests.challenge
    assertion = rr01.RR01PolicyTests.assertion
    complete = rr01.RR01PolicyTests.complete
    race = rr01.ta01.AuthorizationConcurrencyTests.race

    def test_two_proper_signed_assertions_settle_once_and_store_information_once(self):
        self.enroll_fixture()
        payment = self.transfer().json()
        proof = self.assertion(self.challenge(payment).json()) | {"response_information": {"voluntary": True}}
        url = f"/api/transfers/{payment['id']}/authorization/"
        results = self.race([(url, proof), (url, proof)])
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        self.assertEqual(Ledger.objects.filter(payment_id=payment["id"]).count(), 2)
        self.assertEqual(Journal.objects.filter(payment_id=payment["id"], kind="rr01_response_information").count(), 1)

    def test_concurrent_expired_options_produce_one_refresh_and_same_nonce(self):
        self.enroll_fixture()
        payment = self.transfer().json()
        original = self.challenge(payment).json()
        expiry = PaymentAuthorization.objects.get(payment_id=payment["id"]).expires_at
        url = f"/api/transfers/{payment['id']}/authorization/options/"
        with patch("bank.authorization.timezone.now", return_value=expiry + timedelta(seconds=1)):
            results = self.race([(url, {}), (url, {})])
        self.assertEqual([status for status, _ in results], [200, 200])
        self.assertEqual(results[0][1]["publicKey"]["challenge"], results[1][1]["publicKey"]["challenge"])
        self.assertNotEqual(original["publicKey"]["challenge"], results[0][1]["publicKey"]["challenge"])
        self.assertEqual(Journal.objects.filter(payment_id=payment["id"], kind="rr01_challenge_refreshed").count(), 1)
