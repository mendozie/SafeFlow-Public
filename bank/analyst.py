"""Analyst conclusions and refunds preserve the original assessment and ledger."""

import hashlib
import math

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.urls import path
from pydantic import ValidationError as ContractError
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from bank.models import Account, AuditEntry, Case, Journal, Ledger, Payment, World
from bank.release_policy import require_world_write
from bank.services import Conflict, payment_data
from safeflow.contracts import Money, ObservedEvent
from safeflow.rules import RULE_IDS, RuleConfig, evaluate_rules


def analyst_required(actor):
    if not actor.is_authenticated or not actor.groups.filter(name="analyst").exists():
        raise PermissionDenied("analyst_required")


def case_data(case):
    return {
        "id": case.pk,
        "payment_id": str(case.payment_id),
        "conclusion": case.conclusion,
        "note": case.note,
        "analyst_id": case.analyst_id,
        "revision": case.revision,
        "last_change_id": str(case.last_change_id) if case.last_change_id else None,
        "updated_at": case.updated_at,
    }


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError({"request": "unexpected_fields"})
        return super().to_internal_value(data)


class CaseInput(StrictInput):
    conclusion = serializers.ChoiceField(choices=["unreviewed", "legitimate", "fraud", "inconclusive"])
    note = serializers.CharField(max_length=4000, allow_blank=True, trim_whitespace=False)
    expected_revision = serializers.IntegerField(min_value=1, allow_null=True)
    change_id = serializers.UUIDField()


@api_view(["GET", "POST"])
def case_view(request, payment_id):
    analyst_required(request.user)
    payment = get_object_or_404(Payment, pk=payment_id)
    if request.method == "GET":
        case = Case.objects.filter(payment=payment).first()
        return Response(case_data(case) if case else None)
    serializer = CaseInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        world = World.objects.select_for_update().get(pk=payment.world_id)
        require_world_write(world)
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        before = Case.objects.select_for_update().filter(payment=payment).first()
        body = serializer.validated_data
        expected = body["expected_revision"]
        if before and before.last_change_id == body["change_id"] and before.analyst_id == request.user.pk:
            if (
                (expected == before.revision - 1 or (expected is None and before.revision == 1))
                and before.conclusion == body["conclusion"]
                and before.note == body["note"]
            ):
                return Response(case_data(before))
        if (before.revision if before else None) != expected:
            return Response(
                {"error": "case_revision_conflict", "current": case_data(before) if before else None},
                status=409,
            )
        old = {"conclusion": before.conclusion, "note": before.note} if before else None
        if before:
            before.conclusion = body["conclusion"]
            before.note = body["note"]
            before.analyst = request.user
            before.revision += 1
            before.last_change_id = body["change_id"]
            before.save(update_fields=["conclusion", "note", "analyst", "revision", "last_change_id", "updated_at"])
            case = before
        else:
            case = Case.objects.create(
                payment=payment,
                analyst=request.user,
                conclusion=body["conclusion"],
                note=body["note"],
                last_change_id=body["change_id"],
            )
        AuditEntry.objects.create(
            world=payment.world,
            payment=payment,
            actor=request.user,
            kind="case_updated",
            payload={
                "before": old,
                "after": {"conclusion": case.conclusion, "note": case.note},
                "revision": case.revision,
            },
        )
    return Response(case_data(case))


def analyst_payment_data(payment, *, detail=False):
    data = payment_data(payment)
    case = Case.objects.filter(payment=payment).first()
    data.update(
        world=str(payment.world_id),
        case=case_data(case) if case else None,
        refund_of=str(payment.refund_of_id) if payment.refund_of_id else None,
    )
    if detail:
        data.update(
            event=payment.event,
            journal=list(payment.journal_set.order_by("id").values("kind", "at", "payload")),
            audit=list(
                AuditEntry.objects.filter(payment=payment)
                .order_by("id")
                .values("id", "kind", "at", "actor_id", "payload")
            ),
            refunds=[{"id": str(p.pk), "amount_minor": str(p.amount), "state": p.state} for p in payment.refunds.all()],
        )
    return data


@api_view(["GET"])
def payments(request):
    analyst_required(request.user)
    queryset = Payment.objects.all()
    if world := request.query_params.get("world"):
        serializer = serializers.UUIDField()
        world = serializer.run_validation(world)
        queryset = queryset.filter(world_id=world)
    if state := request.query_params.get("state"):
        queryset = queryset.filter(state=state)
    return Response([analyst_payment_data(p) for p in queryset.order_by("-created_at", "-event__event_seq")[:500]])


@api_view(["GET"])
def payment_detail(request, payment_id):
    analyst_required(request.user)
    return Response(analyst_payment_data(get_object_or_404(Payment, pk=payment_id), detail=True))


@api_view(["GET"])
def cases(request):
    analyst_required(request.user)
    return Response([case_data(case) for case in Case.objects.order_by("-updated_at")[:500]])


class RefundInput(StrictInput):
    amount_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$")
    idempotency_key = serializers.CharField(min_length=1, max_length=80)
    reason = serializers.CharField(max_length=1000, allow_blank=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or type(data.get("amount_minor")) is not str:
            raise serializers.ValidationError({"amount_minor": "amount_must_be_decimal_digits_string"})
        return super().to_internal_value(data)


@transaction.atomic
def create_refund(actor, payment_id, body):
    analyst_required(actor)
    ref = get_object_or_404(Payment, pk=payment_id)
    world = World.objects.select_for_update().get(pk=ref.world_id)
    from bank.services import require_free_world

    require_free_world(world)
    # Same hierarchy as transfers and replay: world, actor, payment, accounts.
    get_user_model().objects.select_for_update().get(pk=actor.pk)
    key = "refund:" + hashlib.sha256(body["idempotency_key"].encode()).hexdigest()
    canonical = {"refund_of": str(payment_id), **body}
    existing = Payment.objects.filter(actor=actor, idempotency_key=key).first()
    if existing:
        if existing.body != canonical or existing.refund_of_id != payment_id:
            raise Conflict("idempotency_conflict")
        return existing, False
    original = Payment.objects.select_for_update().get(pk=ref.pk)
    if original.state != "settled" or original.refund_of_id is not None:
        raise Conflict("only_original_settled_payment_can_be_refunded")
    amount = Money(amount_minor=body["amount_minor"]).minor
    refunded = original.refunds.filter(state="settled").aggregate(total=Sum("amount"))["total"] or 0
    if amount > original.amount - refunded:
        raise Conflict("refund_exceeds_remaining_amount")
    accounts = {
        a.pk: a
        for a in Account.objects.select_for_update()
        .filter(pk__in=[original.source_id, original.target_id])
        .order_by("pk")
    }
    source, target = accounts[original.target_id], accounts[original.source_id]
    if source.balance - source.reserved < amount:
        raise ValidationError("insufficient_recipient_available_funds")
    if not source.owner.is_active or not target.owner.is_active:
        raise ValidationError("inactive_account_owner")
    world.sequence += 1
    world.save(update_fields=["sequence"])
    refund = Payment(
        world=world,
        actor=actor,
        source=source,
        target=target,
        amount=amount,
        idempotency_key=key,
        body=canonical,
        refund_of=original,
        state="settled",
        created_at=world.clock,
        policy={"version": "refund.v1", "action": "refund", "authorized_by": "analyst"},
        assessment={
            "kind": "analyst_refund",
            "model_status": "not_evaluated",
            "model_score": None,
            "model_flagged": False,
            "reason": body["reason"],
        },
    )
    event = ObservedEvent(
        stream_id=world.pk,
        event_id=refund.pk,
        event_seq=world.sequence,
        occurred_at=world.clock,
        source_account_id=source.pk,
        target_account_id=target.pk,
        money=Money(amount_minor=str(amount)),
        transfer_kind="own" if source.owner_id == target.owner_id else "peer",
    )
    refund.event = event.model_dump(mode="json")
    refund.save()
    source.balance -= amount
    target.balance += amount
    source.save(update_fields=["balance"])
    target.save(update_fields=["balance"])
    Ledger.objects.bulk_create(
        [Ledger(payment=refund, account=source, delta=-amount), Ledger(payment=refund, account=target, delta=amount)]
    )
    from bank.financial_events import record_cash_refund

    record_cash_refund(refund, source, target, world.clock)
    Journal.objects.create(payment=refund, kind="settled", at=world.clock, payload={"refund_of": str(original.pk)})
    Journal.objects.create(
        payment=original,
        kind="refunded",
        at=world.clock,
        payload={"refund_id": str(refund.pk), "amount_minor": str(amount)},
    )
    AuditEntry.objects.create(
        world=world,
        payment=original,
        actor=actor,
        kind="refund_created",
        payload={"refund_id": str(refund.pk), "amount_minor": str(amount), "reason": body["reason"]},
    )
    return refund, True


@api_view(["POST"])
def refund_view(request, payment_id):
    analyst_required(request.user)
    serializer = RefundInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    refund, created = create_refund(request.user, payment_id, serializer.validated_data)
    return Response(analyst_payment_data(refund, detail=True), status=201 if created else 200)


urlpatterns = [
    path("api/analyst/payments/", payments),
    path("api/analyst/payments/<uuid:payment_id>/", payment_detail),
    path("api/analyst/payments/<uuid:payment_id>/case/", case_view),
    path("api/analyst/payments/<uuid:payment_id>/refund/", refund_view),
    path("api/analyst/cases/", cases),
]


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def normalized_rule_config(config):
    if not isinstance(config, dict):
        raise ValidationError("rule_config_must_be_object")
    standard = {key: value for key, value in config.items() if key not in ("weights", "flag_threshold")}
    try:
        normalized = RuleConfig.model_validate(standard).model_dump(mode="json")
    except ContractError as exc:
        raise ValidationError("invalid_rule_configuration") from exc
    weights = config.get("weights", {})
    if not isinstance(weights, dict) or set(weights) - set(RULE_IDS):
        raise ValidationError("unknown_rule_weight")
    weights = {rule: weights.get(rule, 1.0) for rule in RULE_IDS}
    threshold = config.get("flag_threshold", 1.0)
    if any(not finite_number(value) or value < 0 for value in weights.values()):
        raise ValidationError("weights_must_be_finite_nonnegative_numbers")
    if not finite_number(sum(weights.values())):
        raise ValidationError("combined_weights_must_remain_finite")
    if not finite_number(threshold) or threshold <= 0:
        raise ValidationError("flag_threshold_must_be_positive_finite_number")
    return {**normalized, "weights": weights, "flag_threshold": threshold}


def rule_assessment(features, config):
    normalized = normalized_rule_config(config)
    rules = evaluate_rules(
        features,
        RuleConfig.model_validate({k: v for k, v in normalized.items() if k not in ("weights", "flag_threshold")}),
    )
    rules["match_count"] = rules["score"]
    rules["score"] = sum(normalized["weights"][reason["rule_id"]] for reason in rules["reasons"])
    rules["flagged"] = rules["score"] >= normalized["flag_threshold"]
    rules["configuration"] = normalized
    for reason in rules["reasons"]:
        reason["weight"] = normalized["weights"][reason["rule_id"]]
    return rules


def rules_data(world):
    return {
        "world": str(world.pk),
        "config": normalized_rule_config(world.rule_config),
        "rule_ids": list(RULE_IDS),
        "audit": list(
            AuditEntry.objects.filter(world=world, kind="rules_updated")
            .order_by("id")
            .values("id", "kind", "at", "actor_id", "payload")
        ),
    }


@api_view(["GET", "POST"])
def rules_view(request, world_id):
    analyst_required(request.user)
    if request.method == "GET":
        return Response(rules_data(get_object_or_404(World, pk=world_id)))
    config = normalized_rule_config(request.data)
    with transaction.atomic():
        world = get_object_or_404(World.objects.select_for_update(), pk=world_id)
        from bank.services import require_free_world

        require_free_world(world)
        previous = normalized_rule_config(world.rule_config)
        world.rule_config = config
        world.save(update_fields=["rule_config"])
        audit = AuditEntry.objects.create(
            world=world,
            actor=request.user,
            kind="rules_updated",
            payload={"before": previous, "after": config, "effective_after_sequence": world.sequence},
        )
        response = rules_data(world)
        response["audit_id"] = audit.pk
    return Response(response)


@api_view(["GET"])
def worlds(request):
    analyst_required(request.user)
    return Response(list(World.objects.order_by("name").values("id", "name", "clock")))


urlpatterns += [path("api/analyst/worlds/", worlds), path("api/analyst/worlds/<uuid:world_id>/rules/", rules_view)]


class PolicyInput(StrictInput):
    flagged_action = serializers.ChoiceField(choices=["confirm", "cool_off", "decline"])
    cooling_confirmation = serializers.BooleanField()

    def to_internal_value(self, data):
        if not isinstance(data, dict) or type(data.get("cooling_confirmation")) is not bool:
            raise serializers.ValidationError({"cooling_confirmation": "boolean_required"})
        return super().to_internal_value(data)


def policy_data(world):
    return {
        "world": str(world.pk),
        "config": {"flagged_action": world.flagged_action, "cooling_confirmation": world.cooling_confirmation},
        "audit": list(
            AuditEntry.objects.filter(world=world, kind="policy_updated")
            .order_by("id")
            .values("id", "kind", "at", "actor_id", "payload")
        ),
    }


@api_view(["GET", "POST"])
def policy_view(request, world_id):
    analyst_required(request.user)
    if request.method == "GET":
        return Response(policy_data(get_object_or_404(World, pk=world_id)))
    serializer = PolicyInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        world = get_object_or_404(World.objects.select_for_update(), pk=world_id)
        from bank.services import require_free_world

        require_free_world(world)
        before = policy_data(world)["config"]
        config = serializer.validated_data
        world.flagged_action = config["flagged_action"]
        world.cooling_confirmation = config["cooling_confirmation"]
        world.save(update_fields=["flagged_action", "cooling_confirmation"])
        entry = AuditEntry.objects.create(
            world=world,
            actor=request.user,
            kind="policy_updated",
            payload={"before": before, "after": config, "effective_after_sequence": world.sequence},
        )
        result = policy_data(world)
        result["audit_id"] = entry.pk
    return Response(result)


urlpatterns += [path("api/analyst/worlds/<uuid:world_id>/policy/", policy_view)]
