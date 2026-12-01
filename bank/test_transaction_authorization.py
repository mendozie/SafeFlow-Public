"""Independent P2P authorization through the actual bank HTTP money boundary."""

from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from fido2.cose import ES256
    from fido2.utils import sha256, websafe_decode, websafe_encode
    from fido2.webauthn import AttestationObject, AttestedCredentialData, AuthenticatorData, CollectedClientData

    FIDO2_AVAILABLE = True
except ModuleNotFoundError:
    FIDO2_AVAILABLE = False

from bank.authorization_models import AuthorizationCredential
from bank.models import Account, World


@skipUnless(FIDO2_AVAILABLE, "optional authorization-prototype dependencies are required")
@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8806",
)
class AuthorizationTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner", password="demo-password-only")
        self.payee = get_user_model().objects.create_user("payee", password="demo-password-only")
        self.world = World.objects.create(name="isolated", financial_policy={"independent_p2p": True})
        self.source = Account.objects.create(world=self.world, owner=self.owner, name="Owner", balance=100000)
        self.target = Account.objects.create(world=self.world, owner=self.payee, name="Payee", balance=20000)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def transfer(self, key="first", **overrides):
        return self.client.post(
            "/api/transfers/",
            {
                "source": str(self.source.pk),
                "target": str(self.target.pk),
                "amount_minor": "12345",
                "idempotency_key": key,
            }
            | overrides,
            format="json",
        )

    def enroll_fixture(self, owner=None):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b"pre-enrolled-test-owner-credential"
        self.credential_data = AttestedCredentialData.create(
            bytes(16), self.credential_id, ES256.from_cryptography_key(self.private_key.public_key())
        )
        return AuthorizationCredential.objects.create(
            owner=owner or self.owner,
            credential_id=websafe_encode(self.credential_id),
            credential_data=websafe_encode(self.credential_data),
            enrolled_at=timezone.now(),
        )

    def assertion(
        self,
        options,
        *,
        origin="http://localhost:8806",
        rp="localhost",
        flags=5,
        key=None,
        credential_id=None,
        counter=1,
        cross_origin=False,
        user_handle=None,
    ):
        client_data = CollectedClientData.create(
            "webauthn.get", websafe_decode(options["publicKey"]["challenge"]), origin, cross_origin=cross_origin
        )
        auth_data = AuthenticatorData.create(sha256(rp.encode()), flags, counter)
        signature = (key or self.private_key).sign(auth_data + client_data.hash, ec.ECDSA(hashes.SHA256()))
        cid = websafe_encode(credential_id or self.credential_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client_data),
                "authenticatorData": websafe_encode(auth_data),
                "signature": websafe_encode(signature),
                "userHandle": user_handle,
            },
            "clientExtensionResults": {},
        }

    def challenge(self, payment):
        return self.client.post(f"/api/transfers/{payment['id']}/authorization/options/", {}, format="json")

    def complete(self, payment, assertion):
        return self.client.post(f"/api/transfers/{payment['id']}/authorization/", assertion, format="json")

    def test_enrolled_owner_completes_one_specific_payment_once(self):
        self.enroll_fixture()
        payment = self.transfer().data
        options = self.challenge(payment)
        self.assertEqual(options.status_code, 200, options.content)
        self.assertEqual(options.data["binding"]["amount_minor"], "12345")
        assertion = self.assertion(options.data)
        result = self.complete(payment, assertion)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["state"], "settled")
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "87655")
        self.assertEqual(self.complete(payment, assertion).status_code, 409)
        self.client.force_authenticate(self.payee)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "32345")

    def test_password_only_attempt_cannot_settle_or_use_old_confirm(self):
        response = self.transfer()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["state"], "awaiting_confirmation")
        self.assertEqual(self.client.post(f"/api/transfers/{response.data['id']}/confirm/").status_code, 403)
        account = self.client.get("/api/accounts/").json()[0]
        self.assertEqual((account["balance_minor"], account["available_minor"]), ("100000", "87655"))
        self.client.force_authenticate(self.payee)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "20000")

    def test_password_does_not_allow_enrollment_without_trusted_grant(self):
        response = self.client.post(
            "/api/authorization/enrollment/options/", {"token": "attacker-token"}, format="json"
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(AuthorizationCredential.objects.filter(owner=self.owner).exists())

    def test_trusted_grant_enrolls_once_and_cannot_replace_key(self):
        from bank.authorization import issue_enrollment_grant

        token = issue_enrollment_grant(self.owner)
        options = self.client.post("/api/authorization/enrollment/options/", {"token": token}, format="json")
        self.assertEqual(options.status_code, 200, options.content)
        private_key = ec.generate_private_key(ec.SECP256R1())
        cid = b"newly-trusted-enrolled-key"
        data = AttestedCredentialData.create(bytes(16), cid, ES256.from_cryptography_key(private_key.public_key()))
        client_data = CollectedClientData.create(
            "webauthn.create", options.data["publicKey"]["challenge"], "http://localhost:8806"
        )
        auth_data = AuthenticatorData.create(sha256(b"localhost"), 69, 0, data)
        attestation = AttestationObject.create("none", auth_data, {})
        credential = {
            "id": websafe_encode(cid),
            "rawId": websafe_encode(cid),
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client_data),
                "attestationObject": websafe_encode(attestation),
            },
            "clientExtensionResults": {},
        }
        body = {"token": token, "credential": credential}
        result = self.client.post("/api/authorization/enrollment/", body, format="json")
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(self.client.post("/api/authorization/enrollment/", body, format="json").status_code, 403)
        self.assertEqual(AuthorizationCredential.objects.get(owner=self.owner).credential_id, websafe_encode(cid))

    def test_malformed_enrollment_body_is_rejected_without_server_error(self):
        for url in ("/api/authorization/enrollment/", "/api/authorization/enrollment/options/"):
            response = self.client.post(url, [], format="json")
            self.assertEqual(response.status_code, 400)

    def test_registration_without_attested_credential_data_is_rejected(self):
        from bank.authorization import issue_enrollment_grant

        token = issue_enrollment_grant(self.owner)
        options = self.client.post("/api/authorization/enrollment/options/", {"token": token}, format="json").data
        client_data = CollectedClientData.create(
            "webauthn.create", options["publicKey"]["challenge"], "http://localhost:8806"
        )
        # A parseable attestation with UP+UV but without the AT flag or key data.
        attestation = AttestationObject.create("none", AuthenticatorData.create(sha256(b"localhost"), 5, 0), {})
        payload = {
            "id": "eA",
            "rawId": "eA",
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client_data),
                "attestationObject": websafe_encode(attestation),
            },
        }
        response = self.client.post(
            "/api/authorization/enrollment/", {"token": token, "credential": payload}, format="json"
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(AuthorizationCredential.objects.filter(owner=self.owner).exists())

    def test_invalid_cryptographic_proofs_never_move_money(self):
        self.enroll_fixture()
        payment = self.transfer().data
        options = self.challenge(payment).data
        invalid = [
            {"origin": "https://evil.example"},
            {"rp": "evil.example"},
            {"flags": 1},
            {"flags": 4},
            {"key": ec.generate_private_key(ec.SECP256R1())},
            {"credential_id": b"attacker-key"},
            {"cross_origin": True},
            {"user_handle": websafe_encode(b"other-owner")},
        ]
        for params in invalid:
            with self.subTest(params=list(params)):
                self.assertEqual(
                    self.complete(payment, self.assertion(options, **params)).status_code,
                    400 if "cross_origin" in params else 403,
                )
                account = self.client.get("/api/accounts/").json()[0]
                self.assertEqual((account["balance_minor"], account["reserved_minor"]), ("100000", "12345"))
        self.assertEqual(self.complete(payment, {}).status_code, 400)
        body = self.assertion(options) | {"amount_minor": "1", "target": str(self.source.pk)}
        self.assertEqual(self.complete(payment, body).status_code, 400)
        self.assertEqual(self.complete(payment, self.assertion(options)).data["state"], "settled")

    def test_assertion_for_another_payment_or_source_cannot_authorize_this_one(self):
        self.enroll_fixture()
        one = self.transfer("one").data
        two = self.transfer("two", amount_minor="20000").data
        a, b = self.challenge(one).data, self.challenge(two).data
        self.assertNotEqual(a["publicKey"]["challenge"], b["publicKey"]["challenge"])
        self.assertEqual(self.complete(two, self.assertion(a)).status_code, 403)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "100000")
        self.client.force_authenticate(self.payee)
        self.assertEqual(self.challenge(one).status_code, 404)
        self.assertEqual(self.complete(one, self.assertion(a)).status_code, 404)

    def test_exact_wall_clock_expiry_wins_even_with_valid_proof(self):
        from unittest.mock import patch

        from bank.authorization_models import PaymentAuthorization

        self.enroll_fixture()
        payment = self.transfer().data
        options = self.challenge(payment).data
        expiry = PaymentAuthorization.objects.get(payment_id=payment["id"]).expires_at
        with patch("bank.authorization.timezone.now", return_value=expiry):
            self.assertEqual(self.complete(payment, self.assertion(options)).status_code, 409)
            self.assertEqual(self.challenge(payment).status_code, 409)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], "100000")
        self.assertEqual(self.client.post(f"/api/transfers/{payment['id']}/cancel/").data["state"], "cancelled")
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["available_minor"], "100000")

    def test_repeated_options_are_same_challenge_and_cancel_prevents_completion(self):
        self.enroll_fixture()
        payment = self.transfer().data
        options = self.challenge(payment).data
        self.assertEqual(self.challenge(payment).data, options)
        self.client.post(f"/api/transfers/{payment['id']}/cancel/")
        self.assertEqual(self.complete(payment, self.assertion(options)).status_code, 409)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["available_minor"], "100000")

    def test_assertion_counter_cannot_repeat_across_payments(self):
        self.enroll_fixture()
        one = self.transfer("one").data
        self.assertEqual(self.complete(one, self.assertion(self.challenge(one).data)).status_code, 200)
        two = self.transfer("two").data
        options = self.challenge(two).data
        self.assertEqual(self.complete(two, self.assertion(options, counter=1)).status_code, 403)
        self.assertEqual(self.complete(two, self.assertion(options, counter=2)).status_code, 200)

    def test_protected_create_retries_are_idempotent_and_foreign_source_denied(self):
        self.enroll_fixture()
        first = self.transfer().data
        again = self.transfer()
        self.assertEqual((again.status_code, again.data["id"]), (200, first["id"]))
        self.assertEqual(self.transfer(amount_minor="12346").status_code, 409)
        self.assertEqual(
            self.transfer("foreign", source=str(self.target.pk), target=str(self.source.pk)).status_code, 403
        )
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["reserved_minor"], "12345")

    def test_protected_financial_mode_fails_closed_instead_of_bypassing_gate(self):
        self.world.financial_policy["enable_cash"] = True
        self.world.save()
        self.assertEqual(self.transfer().status_code, 400)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["available_minor"], "100000")

    def test_password_session_has_no_gate_mutation_credit_or_enrollment_reset_route(self):
        for url in (
            f"/api/analyst/worlds/{self.world.pk}/policy/",
            f"/api/lab/worlds/{self.world.pk}/activate/",
            "/api/credit/",
            "/api/authorization/enrollment/reset/",
            "/api/authorization/recovery/",
        ):
            self.assertEqual(self.client.post(url, {"independent_p2p": False}, format="json").status_code, 404)
        self.assertEqual(self.transfer().data["state"], "awaiting_confirmation")

    def test_payment_snapshot_blocks_source_payee_amount_policy_mutation(self):
        from django.db import DatabaseError, transaction

        from bank.models import Payment

        self.enroll_fixture()
        payment = self.transfer().data
        for change in ({"amount": 1}, {"source": self.target}, {"target": self.source}, {"policy": {}}):
            with self.assertRaises(DatabaseError), transaction.atomic():
                Payment.objects.filter(pk=payment["id"]).update(**change)
        self.assertEqual(self.complete(payment, self.assertion(self.challenge(payment).data)).data["state"], "settled")


from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from threading import Barrier  # noqa: E402

from django.db import close_old_connections  # noqa: E402
from django.test import TransactionTestCase  # noqa: E402


@skipUnless(FIDO2_AVAILABLE, "optional authorization-prototype dependencies are required")
@override_settings(
    ROOT_URLCONF="bank.authorization_demo_urls",
    AUTHORIZATION_RP_ID="localhost",
    AUTHORIZATION_ORIGIN="http://localhost:8806",
)
class AuthorizationConcurrencyTests(TransactionTestCase):
    setUp = AuthorizationTests.setUp
    transfer = AuthorizationTests.transfer
    enroll_fixture = AuthorizationTests.enroll_fixture
    assertion = AuthorizationTests.assertion
    challenge = AuthorizationTests.challenge

    def race(self, requests):
        barrier = Barrier(len(requests))

        def send(request):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(get_user_model().objects.get(pk=self.owner.pk))
                barrier.wait(timeout=10)
                response = client.post(request[0], request[1], format="json")
                return response.status_code, response.data
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            return list(pool.map(send, requests))

    def assert_money(self, owner_balance, payee_balance, reserved="0"):
        self.assertEqual(
            (
                self.client.get("/api/accounts/").json()[0]["balance_minor"],
                self.client.get("/api/accounts/").json()[0]["reserved_minor"],
            ),
            (owner_balance, reserved),
        )
        self.client.force_authenticate(self.payee)
        self.assertEqual(self.client.get("/api/accounts/").json()[0]["balance_minor"], payee_balance)

    def test_concurrent_assertions_move_money_once(self):
        self.enroll_fixture()
        payment = self.transfer().data
        assertion = self.assertion(self.challenge(payment).data)
        url = f"/api/transfers/{payment['id']}/authorization/"
        results = self.race([(url, assertion), (url, assertion)])
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        self.assert_money("87655", "32345")

    def test_cancel_and_assertion_have_one_conserving_terminal_outcome(self):
        self.enroll_fixture()
        payment = self.transfer().data
        assertion = self.assertion(self.challenge(payment).data)
        base = f"/api/transfers/{payment['id']}"
        results = self.race([(base + "/authorization/", assertion), (base + "/cancel/", {})])
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        state = self.client.get(base + "/").data["state"]
        self.assertIn(state, ["settled", "cancelled"])
        self.assert_money("87655" if state == "settled" else "100000", "32345" if state == "settled" else "20000")

    def test_concurrent_password_creates_one_reserve_no_settlement(self):
        body = {
            "source": str(self.source.pk),
            "target": str(self.target.pk),
            "amount_minor": "12345",
            "idempotency_key": "same",
        }
        results = self.race([("/api/transfers/", body), ("/api/transfers/", body)])
        self.assertEqual(sorted(status for status, _ in results), [200, 201])
        self.assertEqual(results[0][1]["id"], results[1][1]["id"])
        self.assert_money("100000", "20000", "12345")
