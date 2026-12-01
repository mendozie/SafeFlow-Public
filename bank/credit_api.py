"""Owner-bound HTTP boundary for the educational credit product."""

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank import credit_engine
from bank.credit_models import CreditCashPosition, CreditFacility
from bank.credit_service import dispatch
from bank.credit_terms import INCREASE_OFFERS_MINOR, OFFER_LIMIT_MINOR, increase_offers
from bank.models import Account, World
from bank.release_policy import world_write_allowed
from bank.services import Conflict, require_free_world


class OfferInput(serializers.Serializer):
    account = serializers.UUIDField()
    limit_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$")
    idempotency_key = serializers.CharField(min_length=1, max_length=80)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != set(self.fields) or type(data.get("limit_minor")) is not str:
            raise serializers.ValidationError({"detail": "invalid_offer"})
        return super().to_internal_value(data)


def card_data(card):
    data = credit_engine.view(card.state)
    data = {k: str(v) if k.endswith("_minor") else v for k, v in data.items()}
    data.update(
        id=str(card.pk),
        account=str(card.account_id),
        world=str(card.world_id),
        world_clock=card.world.clock.isoformat(),
        terms_version=card.terms_version,
        revision=card.revision,
        increase_offers_minor=[str(amount) for amount in increase_offers(card.state)],
        cash_position_minor=str(
            CreditCashPosition.objects.filter(world_id=card.world_id, owner_id=card.owner_id)
            .values_list("balance_minor", flat=True)
            .first()
            or 0
        ),
    )
    pending = data.pop("pending_limit")
    data["pending_limit_minor"] = str(
        max(0, pending["limit_minor"] - int(data["released_limit_minor"])) if pending else 0
    )
    data["available_at"] = pending["available_at"] if pending else None
    due = [o["due_at"] for o in card.state["obligations"] if o["remaining_minor"]]
    if card.state["grace"]:
        due.extend(
            s["due_at"]
            for s in card.state["statements"]
            if s["due_at"] > card.state["at"]
            and any(card.state["operations"][key]["principal_minor"] for key in s["purchase_ids"])
        )
    data["due_at"] = min(due) if due else None
    operations = data.pop("operations")
    data["operations"] = []
    for instruction in card.creditinstruction_set.order_by("created_at", "pk"):
        op = operations.get(str(instruction.pk), {})
        allowed = ["cancel"] if instruction.state in ("awaiting_confirmation", "cooling_off", "confirmed") else []
        if instruction.state in ("awaiting_confirmation", "cooling_off") and instruction.policy.get(
            "requires_confirmation"
        ):
            allowed.insert(0, "confirm")
        if not world_write_allowed(card.world):
            allowed = []
        data["operations"].append(
            {
                "id": str(instruction.pk),
                "kind": instruction.body["operation_kind"],
                "amount_minor": str(instruction.body["amount_minor"]),
                "fee_minor": str(op.get("fee_minor", 0)),
                "refunded_minor": str(op.get("refunded_minor", 0)),
                "state": instruction.state,
                "created_at": instruction.created_at.isoformat(),
                "target": str(instruction.target_id) if instruction.target_id else None,
                "merchant": instruction.body.get("merchant"),
                "deadline": instruction.deadline.isoformat() if instruction.deadline else None,
                "not_before": instruction.not_before.isoformat() if instruction.not_before else None,
                "assessment": instruction.assessment,
                "allowed_actions": allowed,
            }
        )
    data["entries"] = [
        {
            **{k: str(v) if k.endswith("_minor") else v for k, v in entry.items()},
            "id": str(entry["sequence"]),
            "created_at": entry["at"],
            "amount_minor": str(entry.get("amount_minor", 0)),
        }
        for entry in data["entries"]
    ]
    statements = []
    for statement in data["statements"]:
        end = datetime.fromisoformat(statement["at"])
        start = (end - timedelta(days=1)).replace(day=1)
        remaining = sum(o["remaining_minor"] for o in card.state["obligations"] if o["statement_id"] == statement["id"])
        statements.append(
            {
                "id": statement["id"],
                "created_at": statement["at"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "due_at": statement["due_at"],
                "principal_minor": str(statement["principal_minor"]),
                "minimum_due_minor": str(statement["minimum_minor"]),
                "remaining_due_minor": str(remaining),
                "interest_minor": str(
                    sum(o["amount_minor"] for o in statement["obligations"] if o["kind"] == "interest")
                ),
                "fees_minor": str(sum(o["amount_minor"] for o in statement["obligations"] if o["kind"] == "fee")),
                "grace_payoff_minor": str(
                    credit_engine.view({**card.state, "statements": [statement]})["grace_payoff_minor"]
                ),
            }
        )
    data["statements"] = statements
    return data


@transaction.atomic
def create_offer(actor, body):
    reference = get_object_or_404(Account, pk=body["account"], owner=actor)
    world = World.objects.select_for_update().get(pk=reference.world_id)
    require_free_world(world)
    get_user_model().objects.select_for_update().get(pk=actor.pk)
    existing = CreditFacility.objects.filter(owner=actor, idempotency_key=body["idempotency_key"]).first()
    if existing:
        if existing.body != body:
            raise Conflict("idempotency_conflict")
        return existing, False
    if int(body["limit_minor"]) != OFFER_LIMIT_MINOR:
        raise serializers.ValidationError("credit_offer_not_available")
    if CreditFacility.objects.filter(owner=actor, world=world).exists():
        raise Conflict("credit_already_exists")
    return CreditFacility.objects.create(
        world=world,
        owner=actor,
        account=reference,
        state=credit_engine.new_facility(int(body["limit_minor"]), world.clock),
        created_at=world.clock,
        body=body,
        idempotency_key=body["idempotency_key"],
    ), True


@api_view(["GET", "POST"])
@transaction.atomic
def cards(request):
    if request.method == "GET":
        return Response(
            [
                card_data(c)
                for c in CreditFacility.objects.select_for_update(of=("self",))
                .filter(owner=request.user)
                .select_related("world")
                .order_by("pk")
            ]
        )
    serializer = OfferInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    body = {key: str(value) for key, value in serializer.validated_data.items()}
    card, created = create_offer(request.user, body)
    return Response(card_data(card), status=201 if created else 200)


@api_view(["GET"])
@transaction.atomic
def detail(request, card_id):
    return Response(
        card_data(get_object_or_404(CreditFacility.objects.select_for_update(), pk=card_id, owner=request.user))
    )


urlpatterns = [path("api/credit/", cards), path("api/credit/<uuid:card_id>/", detail)]


class CommandInput(serializers.Serializer):
    command = serializers.ChoiceField(
        choices=["accept", "increase", "spend", "repay", "refund", "freeze", "unfreeze", "close", "confirm", "cancel"]
    )
    idempotency_key = serializers.CharField(min_length=1, max_length=80)
    operation_kind = serializers.ChoiceField(choices=["purchase", "transfer", "cash"], required=False)
    amount_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$", required=False)
    target = serializers.UUIDField(required=False)
    merchant = serializers.ChoiceField(choices=["demo-shop"], required=False)
    source = serializers.UUIDField(required=False)
    operation_id = serializers.UUIDField(required=False)
    limit_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$", required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError({"detail": "invalid_credit_command"})
        if any(field in data and type(data[field]) is not str for field in ("amount_minor", "limit_minor")):
            raise serializers.ValidationError({"detail": "invalid_amount"})
        return super().to_internal_value(data)

    def validate(self, data):
        kind = data["command"]
        required = {
            "spend": {"amount_minor", "operation_kind"},
            "repay": {"amount_minor"},
            "refund": {"amount_minor", "operation_id"},
            "increase": {"limit_minor"},
            "confirm": {"operation_id"},
            "cancel": {"operation_id"},
        }.get(kind, set())
        optional = {"repay": {"source"}, "spend": {"target", "merchant"}}.get(kind, set())
        supplied = set(data) - {"command", "idempotency_key"}
        if not required <= supplied or supplied - required - optional:
            raise serializers.ValidationError("invalid_command_fields")
        if kind == "spend":
            expected = {"purchase": {"merchant"}, "transfer": {"target"}, "cash": set()}[data["operation_kind"]]
            if supplied - required != expected:
                raise serializers.ValidationError("invalid_spend_fields")
        return data


@api_view(["POST"])
@transaction.atomic
def commands(request, card_id):
    serializer = CommandInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    body = {k: str(v) for k, v in serializer.validated_data.items()}
    return Response(card_data(dispatch(request.user, card_id, body)))


urlpatterns += [path("api/credit/<uuid:card_id>/commands/", commands)]


class QuoteInput(serializers.Serializer):
    operation_kind = serializers.ChoiceField(choices=["purchase", "transfer", "cash"])
    amount_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$")
    target = serializers.UUIDField(required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields) or type(data.get("amount_minor")) is not str:
            raise serializers.ValidationError({"detail": "invalid_quote"})
        return super().to_internal_value(data)


@api_view(["POST"])
def quote(request, card_id):
    card = get_object_or_404(CreditFacility, pk=card_id, owner=request.user)
    serializer = QuoteInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    body = serializer.validated_data
    if body["operation_kind"] == "transfer":
        target = get_object_or_404(Account, pk=body.get("target"), world=card.world)
        if not target.owner.is_active or (target.kind == "savings" and target.owner_id != request.user.pk):
            raise serializers.ValidationError("invalid_target")
    elif "target" in body:
        raise serializers.ValidationError("unexpected_target")
    amount = int(body["amount_minor"])
    purchase = body["operation_kind"] == "purchase"
    fee = (
        0 if purchase else int((Decimal(amount) * Decimal("0.03")).quantize(Decimal(1), rounding=ROUND_HALF_UP)) + 30000
    )
    return Response(
        {
            "operation_kind": body["operation_kind"],
            "amount_minor": str(amount),
            "fee_minor": str(fee),
            "total_minor": str(amount + fee),
            "available_minor": str(credit_engine.view(card.state)["available_minor"]),
            "annual_rate": "36" if purchase else "48",
            "grace_eligible": purchase and card.state["grace"],
        }
    )


@api_view(["GET"])
def terms(request):
    return Response(
        {
            "version": "educational-credit-v1",
            "offer_limit_minor": str(OFFER_LIMIT_MINOR),
            "increase_offers_minor": [str(amount) for amount in INCREASE_OFFERS_MINOR],
            "currency": "RUB",
            "purchase_annual_rate": "36",
            "other_annual_rate": "48",
            "other_fee_percent": "3",
            "other_fee_fixed_minor": "30000",
            "minimum_percent": "5",
            "minimum_floor_minor": "50000",
            "statement_day": 1,
            "due_day_exclusive": 26,
            "timezone": "Europe/Moscow",
            "penalty_minor": "0",
        }
    )


urlpatterns += [path("api/credit/<uuid:card_id>/quote/", quote), path("api/credit/terms/", terms)]
