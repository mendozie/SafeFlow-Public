"""Server-bound independent credential proof at the bank's money boundary."""

import hashlib
import json
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from bank.authorization_models import AuthorizationCredential, EnrollmentGrant, PaymentAuthorization
from bank.models import Journal, Payment, World
from bank.release_policy import require_world_write
from bank.services import Conflict, transition

TTL_SECONDS = 120


@transaction.atomic
def issue_enrollment_grant(owner):
    """Trusted local bootstrap only; never exposed as a password-session API."""
    get_user_model().objects.select_for_update().get(pk=owner.pk)
    if (
        AuthorizationCredential.objects.filter(owner=owner).exists()
        or EnrollmentGrant.objects.filter(owner=owner).exists()
    ):
        raise Conflict("pre_enrollment_already_issued")
    token = secrets.token_urlsafe(32)
    EnrollmentGrant.objects.create(
        owner=owner,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    return token


def trusted_grant(actor, token):
    get_user_model().objects.select_for_update().get(pk=actor.pk)
    if not isinstance(token, str) or not 1 <= len(token) <= 128:
        raise PermissionDenied("trusted_pre_enrollment_grant_required")
    grant = (
        EnrollmentGrant.objects.select_for_update()
        .filter(
            owner=actor,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            consumed_at__isnull=True,
        )
        .first()
    )
    if (
        grant is None
        or timezone.now() >= grant.expires_at
        or AuthorizationCredential.objects.filter(owner=actor).exists()
    ):
        raise PermissionDenied("trusted_pre_enrollment_grant_required")
    return grant


@transaction.atomic
def enrollment_options(actor, token):
    grant = trusted_grant(actor, token)
    from fido2.utils import websafe_decode

    request, state = server().register_begin(
        {"id": str(actor.pk).encode(), "name": actor.username, "displayName": actor.username},
        user_verification="required",
        resident_key_requirement="discouraged",
        challenge=websafe_decode(grant.state["challenge"]) if grant.state else None,
    )
    grant.state = state
    grant.save(update_fields=["state"])
    return dict(request)


@transaction.atomic
def enroll(actor, token, payload):
    grant = trusted_grant(actor, token)
    if not grant.state:
        raise Conflict("enrollment_options_required")
    from fido2.utils import websafe_encode
    from fido2.webauthn import RegistrationResponse

    try:
        if not isinstance(payload, dict) or payload.get("id") != payload.get("rawId"):
            raise ValueError("invalid registration envelope")
        response = RegistrationResponse.from_dict(payload)
        if response.response.client_data.cross_origin or json.loads(response.response.client_data).get("topOrigin"):
            raise ValueError("cross-origin registration forbidden")
        if response.response.attestation_object.auth_data.credential_data is None:
            raise ValueError("attested credential data required")
        auth_data = server().register_complete(grant.state, response)
        data = auth_data.credential_data
        if data is None or response.raw_id != data.credential_id:
            raise ValueError("registration credential mismatch")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise PermissionDenied("enrollment_proof_rejected") from error
    AuthorizationCredential.objects.create(
        owner=actor,
        credential_id=websafe_encode(data.credential_id),
        credential_data=websafe_encode(data),
        sign_count=auth_data.counter,
        enrolled_at=timezone.now(),
    )
    grant.consumed_at = timezone.now()
    grant.save(update_fields=["consumed_at"])
    return {"enrolled": True}


def server():
    from fido2.server import Fido2Server

    return Fido2Server(
        {"id": settings.AUTHORIZATION_RP_ID, "name": "SafeFlow authorization demo"},
        verify_origin=lambda origin: origin == settings.AUTHORIZATION_ORIGIN,
    )


def binding(payment):
    snapshot = {
        "owner": str(payment.actor_id),
        "payment": str(payment.pk),
        "source": str(payment.source_id),
        "payee": str(payment.target_id),
        "amount_minor": str(payment.amount),
        "currency": "RUB",
    }
    if payment.policy.get("version") == "rr01-policy.v1":
        snapshot["research_policy"] = payment.policy
    return snapshot


def locked_payment(actor, payment_id):
    reference = get_object_or_404(Payment, pk=payment_id, actor=actor, source__owner=actor)
    world = World.objects.select_for_update().get(pk=reference.world_id)
    require_world_write(world)
    payment = Payment.objects.select_for_update().get(pk=reference.pk)
    if not payment.policy.get("independent_authorization"):
        raise Conflict("payment_does_not_require_independent_authorization")
    return payment


def credential_for(actor):
    credential = AuthorizationCredential.objects.select_for_update().filter(owner=actor).first()
    if credential is None:
        raise PermissionDenied("pre_enrolled_credential_required")
    return credential


def credential_data(credential):
    from fido2.utils import websafe_decode
    from fido2.webauthn import AttestedCredentialData

    return AttestedCredentialData(websafe_decode(credential.credential_data))


def assert_pending(payment):
    if payment.state != "awaiting_confirmation" or payment.confirmed_at is not None:
        raise Conflict("payment_not_pending_independent_authorization")
    if payment.deadline and payment.world.clock >= payment.deadline:
        raise Conflict("payment_expired")


def ordinary_account_confirmation(payment):
    return (
        payment.policy.get("version") == "rr01-policy.v1"
        and payment.policy.get("action_profile") == "ordinary_account_confirm"
    )


@transaction.atomic
def options(actor, payment_id):
    payment = locked_payment(actor, payment_id)
    assert_pending(payment)
    credential = credential_for(actor)
    record = PaymentAuthorization.objects.select_for_update().filter(payment=payment).first()
    now = timezone.now()
    refresh = record is not None and now >= record.expires_at
    if refresh and not ordinary_account_confirmation(payment):
        raise Conflict("challenge_expired_cancel_and_create_new_payment")
    if record and ordinary_account_confirmation(payment):
        if record.completed_at is not None:
            raise Conflict("challenge_consumed")
        if record.binding != binding(payment) or record.credential_id != credential.pk:
            raise PermissionDenied("payment_binding_mismatch")
    from fido2.utils import websafe_decode

    challenge = (
        websafe_decode(record.state["challenge"])
        if record and not refresh
        else hashlib.sha256(secrets.token_bytes(32) + json.dumps(binding(payment), sort_keys=True).encode()).digest()
    )
    request, state = server().authenticate_begin(
        [credential_data(credential)],
        user_verification="required",
        challenge=challenge,
    )
    if record is None:
        record = PaymentAuthorization.objects.create(
            payment=payment,
            binding=binding(payment),
            state=state,
            expires_at=now + timedelta(seconds=TTL_SECONDS),
            credential=credential,
        )
    elif refresh:
        old_challenge = record.state["challenge"]
        previous_expiry = record.expires_at
        record.state = state
        record.expires_at = now + timedelta(seconds=TTL_SECONDS)
        record.save(update_fields=["state", "expires_at"])
        Journal.objects.create(
            payment=payment,
            kind="rr01_challenge_refreshed",
            at=payment.world.clock,
            payload={
                "authorization": record.pk,
                "previous_expires_at": previous_expiry.isoformat(),
                "expires_at": record.expires_at.isoformat(),
                "old_challenge_sha256": hashlib.sha256(websafe_decode(old_challenge)).hexdigest(),
                "new_challenge_sha256": hashlib.sha256(challenge).hexdigest(),
            },
        )
    request_json = dict(request)
    request_json["publicKey"]["timeout"] = TTL_SECONDS * 1000
    response = {
        **request_json,
        "binding": record.binding,
        "display": {
            "source": payment.source.name,
            "payee": payment.target.name,
            "payee_owner": payment.target.owner.username,
            "amount_minor": str(payment.amount),
        },
        "expires_at": record.expires_at.isoformat(),
    }
    if ordinary_account_confirmation(payment):
        response.update(notice=payment.policy["notice"], requested_information=payment.policy["requested_information"])
    return response


def assertion_response(payload):
    from fido2.webauthn import AuthenticationResponse

    try:
        if not isinstance(payload, dict) or set(payload) - {
            "id",
            "rawId",
            "type",
            "response",
            "clientExtensionResults",
            "authenticatorAttachment",
        }:
            raise ValueError("unexpected assertion fields")
        if payload.get("id") != payload.get("rawId"):
            raise ValueError("credential ID mismatch")
        response = AuthenticationResponse.from_dict(payload)
        client_data = response.response.client_data
        if client_data.cross_origin or json.loads(client_data).get("topOrigin"):
            raise ValueError("cross-origin assertion forbidden")
        return response
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValidationError("invalid_assertion_encoding") from error


@transaction.atomic
def complete(actor, payment_id, payload):
    payment = locked_payment(actor, payment_id)
    assert_pending(payment)
    credential = credential_for(actor)
    record = get_object_or_404(PaymentAuthorization.objects.select_for_update(), payment=payment)
    if record.completed_at is not None:
        raise Conflict("challenge_consumed")
    if timezone.now() >= record.expires_at:
        raise Conflict("challenge_expired")
    if record.binding != binding(payment) or record.credential_id != credential.pk:
        raise PermissionDenied("payment_binding_mismatch")
    information = None
    if ordinary_account_confirmation(payment):
        if (
            not isinstance(payload, dict)
            or payload.get("response_information") != {"voluntary": True}
            or payload["response_information"].get("voluntary") is not True
        ):
            raise ValidationError("requested_voluntariness_information_required")
        information = payload["response_information"]
        payload = {key: value for key, value in payload.items() if key != "response_information"}
    response = assertion_response(payload)
    if response.response.user_handle not in (None, str(actor.pk).encode()):
        raise PermissionDenied("credential_owner_mismatch")
    try:
        server().authenticate_complete(record.state, [credential_data(credential)], response)
    except (ValueError, TypeError, KeyError) as error:
        raise PermissionDenied("independent_credential_proof_rejected") from error
    count = response.response.authenticator_data.counter
    if (count or credential.sign_count) and count <= credential.sign_count:
        raise PermissionDenied("credential_counter_not_increasing")
    credential.sign_count = count
    credential.save(update_fields=["sign_count"])
    record.completed_at = timezone.now()
    record.assertion_hash = hashlib.sha256(json.dumps(dict(response), sort_keys=True).encode()).hexdigest()
    record.save(update_fields=["completed_at", "assertion_hash"])
    if information is not None:
        Journal.objects.create(
            payment=payment,
            kind="rr01_response_information",
            at=payment.world.clock,
            payload={
                "response_information": information,
                "authorization": record.pk,
                "assertion_hash": record.assertion_hash,
            },
        )
    # Same atomic boundary and World lock as ordinary money transitions.
    return transition(actor, payment_id, "confirm")
