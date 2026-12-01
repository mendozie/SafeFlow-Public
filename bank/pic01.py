"""Read-only bank adapter for the opt-in PIC prototype."""

import hashlib
import json
import secrets

from django.core import signing
from django.db import transaction
from django.http import Http404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from bank.models import Payment, World
from safeflow.instruction_check import check_instruction

_DRAFT_SALT = "pic01-prepared-action-v1"


def _command(payment, action, context_nonce):
    if action == "cancel":
        command = {"kind": action, "method": "POST", "path": f"/api/transfers/{payment.pk}/cancel/", "body": {}}
    elif action == "new_debit":
        command = {
            "kind": action,
            "method": "POST",
            "path": "/api/transfers/",
            "body": {
                "source": str(payment.source_id),
                "target": str(payment.target_id),
                "amount_minor": str(payment.amount),
                "idempotency_key": "pic01-preview-" + context_nonce,
                "note": "PIC research preview",
            },
        }
    else:
        raise ValueError("unsupported_prepared_action")
    draft = {"context_nonce": context_nonce, "command": command}
    digest = hashlib.sha256(json.dumps(draft, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {"draft_id": digest, **command}


@transaction.atomic
def build_snapshot(user, payment_id, prepared_command, context_nonce):
    """Read an owned operation under the same world lock as money transitions."""
    reference = Payment.objects.filter(pk=payment_id, actor=user, source__owner=user).values("world_id").first()
    if reference is None:
        raise Http404("object_unavailable")
    world = World.objects.select_for_update().get(pk=reference["world_id"])
    payment = (
        Payment.objects.select_for_update()
        .select_related("source", "target")
        .get(pk=payment_id, actor=user, source__owner=user)
    )
    at = world.clock.isoformat()
    command = _command(payment, prepared_command, context_nonce)
    values = {"payment_state": payment.state, "prepared_action": command["kind"]}
    if command["kind"] == "cancel":
        values["action_target"] = str(payment.pk)
    if payment.target.world_id == world.pk and (payment.target.kind == "primary" or payment.target.owner_id == user.pk):
        values["target_owned"] = payment.target.owner_id == user.pk
    expired = payment.deadline is not None and world.clock >= payment.deadline and payment.confirmed_at is None
    values["cancel_available"] = payment.state == "cancelled" or (
        payment.state in {"awaiting_confirmation", "cooling_off"} and not expired
    )
    version = {
        "payment_id": str(payment.pk),
        "source": str(payment.source_id),
        "target": str(payment.target_id),
        "amount": str(payment.amount),
        "state": payment.state,
        "prepared_command": command,
        "body": payment.body,
        "deadline": payment.deadline.isoformat() if payment.deadline is not None else None,
        "confirmed_at": payment.confirmed_at.isoformat() if payment.confirmed_at is not None else None,
        "authorized_fact_values": values,
    }
    digest = hashlib.sha256(json.dumps(version, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    snapshot = {
        "schema": "pic-facts-v1",
        "principal_id": str(user.pk),
        "operation_id": str(payment.pk),
        "operation_version": digest,
        "checked_at": at,
        "facts": {
            key: {"value": value, "valid_from": at, "valid_until": None, "available_at": at}
            for key, value in values.items()
        },
    }
    return snapshot, command


@api_view(["POST"])
def prepare(request):
    if not isinstance(request.data, dict) or set(request.data) != {"payment_id", "action"}:
        raise ValidationError("payment_and_action_required")
    payment_id = serializers.UUIDField().run_validation(request.data["payment_id"])
    action = serializers.ChoiceField(choices=["new_debit", "cancel"]).run_validation(request.data["action"])
    context_nonce = secrets.token_hex(16)
    snapshot, command = build_snapshot(request.user, payment_id, action, context_nonce)
    payload = {
        "principal_id": str(request.user.pk),
        "payment_id": str(payment_id),
        "action": action,
        "context_nonce": context_nonce,
        "operation_version": snapshot["operation_version"],
    }
    return Response(
        {
            "schema": "pic-prepared-v1",
            "draft_token": signing.dumps(payload, salt=_DRAFT_SALT),
            "command": command,
            "operation_version": snapshot["operation_version"],
            "checked_at": snapshot["checked_at"],
        },
        headers={"Cache-Control": "no-store"},
    )


@api_view(["POST"])
def check(request):
    if not isinstance(request.data, dict) or set(request.data) != {"text", "draft_token"}:
        raise ValidationError("text_and_server_prepared_draft_required")
    text = serializers.CharField(max_length=20000, trim_whitespace=False).run_validation(request.data["text"])
    token = serializers.CharField(max_length=4000, trim_whitespace=False).run_validation(request.data["draft_token"])
    try:
        payload = signing.loads(token, salt=_DRAFT_SALT, max_age=300)
    except signing.BadSignature as error:
        raise ValidationError("invalid_or_expired_prepared_draft") from error
    if not isinstance(payload, dict) or set(payload) != {
        "principal_id",
        "payment_id",
        "action",
        "context_nonce",
        "operation_version",
    }:
        raise ValidationError("invalid_prepared_draft")
    if payload["principal_id"] != str(request.user.pk):
        raise Http404("object_unavailable")
    snapshot, command = build_snapshot(request.user, payload["payment_id"], payload["action"], payload["context_nonce"])
    if snapshot["operation_version"] != payload["operation_version"]:
        return Response({"error": "prepared_action_stale"}, status=409, headers={"Cache-Control": "no-store"})
    try:
        result = check_instruction(text, snapshot, principal_id=str(request.user.pk))
    except ValueError as error:
        raise ValidationError(str(error)) from error
    return Response(
        {**result, "prepared_command": command, "facts_snapshot": snapshot}, headers={"Cache-Control": "no-store"}
    )
