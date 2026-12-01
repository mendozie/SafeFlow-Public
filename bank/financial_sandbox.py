"""Small, real bank replays for the six preregistered public scenarios."""

from datetime import datetime, timedelta, timezone
from random import Random
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank import credit_engine
from bank.credit_api import create_offer
from bank.credit_models import CreditInstruction
from bank.credit_service import CreditPolicyUnavailable, dispatch
from bank.financial_deployment import deployment_policy
from bank.financial_events import record
from bank.financial_models import FinancialSandboxRun
from bank.lab import require_researcher
from bank.models import Account, World
from bank.release_policy import require_private_compute
from bank.services import Conflict, create_transfer, process_due, transition
from safeflow.contracts import Money, ObservedEvent

SCENARIOS = ("familiar_transfer", "lawful_credit_purchase", "credit_pressure", "lawful_series", "ato", "quiet_app")


class SandboxInput(serializers.Serializer):
    scenario = serializers.ChoiceField(choices=SCENARIOS)
    response_profile = serializers.ChoiceField(choices=["normal", "all_confirm", "no_response"])
    idempotency_key = serializers.CharField(min_length=1, max_length=80)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError({"detail": "unexpected_fields"})
        return super().to_internal_value(data)


def run_scenario(actor, body):
    require_private_compute()
    token = str(uuid4())
    try:
        config = deployment_policy()
    except ValueError as error:
        raise CreditPolicyUnavailable() from error
    world = World.objects.create(
        name="Финансовая песочница " + token[:8],
        clock=datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=3))),
        financial_policy=config,
    )
    cash = Account.objects.create(world=world, owner=actor, name="Песочница " + token[:8], balance=10_000_000)
    other = get_user_model().objects.create_user("sandbox-" + token)
    familiar = Account.objects.create(world=world, owner=other, name="Учебный получатель", balance=0)
    new = Account.objects.create(world=world, owner=other, name="Новый учебный получатель", balance=0)
    record(
        world=world,
        owner_id=actor.pk,
        account_id=str(cash.pk),
        event_key="opening",
        at=world.clock,
        kind="opening",
        amount_minor=cash.balance,
    )
    card, _ = create_offer(
        actor, {"account": str(cash.pk), "limit_minor": "10000000", "idempotency_key": token + "-offer"}
    )
    dispatch(actor, card.pk, {"command": "accept", "idempotency_key": token + "-accept"})
    steps = []
    delay = 0
    rng = Random(29092026)

    def clock(seconds):
        world.refresh_from_db()
        world.clock += timedelta(seconds=seconds)
        world.save(update_fields=["clock"])
        process_due(world.pk)

    def respond(item, credit=False):
        nonlocal delay
        if item.state not in ("awaiting_confirmation", "cooling_off"):
            return
        choice = "timeout" if body["response_profile"] == "no_response" else "confirm"
        if body["response_profile"] == "normal":
            choice = rng.choices(("confirm", "cancel", "timeout"), weights=(90, 5, 5))[0]
        if item.state == "cooling_off":
            seconds = 86400
        elif choice == "timeout":
            seconds = 600
        else:
            seconds = rng.randint(30, 180)
        clock(seconds)
        delay += seconds
        if item.state == "awaiting_confirmation" and choice != "timeout":
            if credit:
                dispatch(
                    actor,
                    card.pk,
                    {
                        "command": choice,
                        "operation_id": str(item.pk),
                        "idempotency_key": token + "-reply-" + str(item.pk),
                    },
                )
            else:
                transition(actor, item.pk, choice)
        item.refresh_from_db()

    def cash_transfer(amount, target, device=None):
        world.refresh_from_db()
        event = ObservedEvent(
            stream_id=world.pk,
            event_id=uuid4(),
            event_seq=world.sequence + 1,
            occurred_at=world.clock,
            source_account_id=cash.pk,
            target_account_id=target.pk,
            money=Money(amount_minor=str(amount)),
            device_changed=device,
        )
        p, _ = create_transfer(
            actor,
            {
                "source": str(cash.pk),
                "target": str(target.pk),
                "amount_minor": str(amount),
                "idempotency_key": token + "-" + str(event.event_id),
                "note": "Учебный сценарий",
            },
            public_event=event.model_dump(mode="json"),
        )
        respond(p)
        steps.append(
            {
                "id": str(p.pk),
                "kind": "transfer",
                "amount_minor": str(amount),
                "state": p.state,
                "reason_codes": p.policy.get("reason_codes", []),
                "assessment": p.assessment,
            }
        )

    def credit_spend(kind, amount, target=None):
        command = {
            "command": "spend",
            "operation_kind": kind,
            "amount_minor": str(amount),
            "idempotency_key": str(uuid4()),
        }
        if target is not None:
            command["target"] = str(target.pk)
        else:
            command["merchant"] = "demo-shop"
        result = dispatch(actor, card.pk, command)
        item = CreditInstruction.objects.filter(facility=result).latest("created_at", "id")
        respond(item, True)
        steps.append(
            {
                "id": str(item.pk),
                "kind": kind,
                "amount_minor": str(amount),
                "state": item.state,
                "reason_codes": item.policy.get("reason_codes", []),
                "assessment": item.assessment,
            }
        )

    clock(2 * 86400)
    for _ in range(5):
        cash_transfer(300000, familiar)
        clock(60)
    scenario = body["scenario"]
    if scenario == "lawful_credit_purchase":
        credit_spend("purchase", 5_000_000)
    elif scenario == "credit_pressure":
        credit_spend("transfer", 5_000_000, cash)
        cash_transfer(4_500_000, new)
    elif scenario == "lawful_series":
        for _ in range(3):
            cash_transfer(300000, familiar)
    elif scenario == "ato":
        cash_transfer(7_000_000, new, True)
    else:
        cash_transfer(1_000_000 if scenario == "familiar_transfer" else 500000, new, False)
    cash.refresh_from_db()
    card.refresh_from_db()
    view = credit_engine.view(card.state)
    return world, {
        "world": str(world.pk),
        "account": str(cash.pk),
        "account_name": cash.name,
        "scenario": scenario,
        "response_profile": body["response_profile"],
        "synthetic": True,
        "quality_status": world.financial_policy["quality_status"],
        "policy_version": "financial-policy.v1",
        "projector_version": steps[0]["assessment"]["projector_version"],
        "projector_hash": steps[0]["assessment"]["projector_hash"],
        "steps": steps,
        "metrics": {
            "attempts": len(steps),
            "interventions": sum(bool(s["reason_codes"]) for s in steps),
            "expired": sum(s["state"] == "expired" for s in steps),
            "settled": sum(s["state"] == "settled" for s in steps),
            "delay_seconds": delay,
        },
        "cash_balance_minor": str(cash.balance),
        "cash_reserved_minor": str(cash.reserved),
        "credit_principal_minor": str(view["principal_minor"]),
        "credit_reserved_minor": str(view["reserved_minor"]),
        "interpretation": "Учебное воспроизведение; отмена не доказывает предотвращение мошенничества.",
    }


def saved(run):
    return {**run.report, "id": str(run.pk), "created_at": run.created_at.isoformat()}


@api_view(["GET", "POST"])
@transaction.atomic
def sandboxes(request):
    require_researcher(request.user)
    if request.method == "GET":
        return Response(
            [saved(run) for run in FinancialSandboxRun.objects.filter(owner=request.user).order_by("-created_at")[:30]]
        )
    require_private_compute()
    data = SandboxInput(data=request.data)
    data.is_valid(raise_exception=True)
    body = dict(data.validated_data)
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    previous = FinancialSandboxRun.objects.filter(owner=request.user, idempotency_key=body["idempotency_key"]).first()
    if previous:
        if previous.body != body:
            raise Conflict("idempotency_conflict")
        return Response(saved(previous))
    world, report = run_scenario(request.user, body)
    run = FinancialSandboxRun.objects.create(
        owner=request.user, world=world, idempotency_key=body["idempotency_key"], body=body, report=report
    )
    return Response(saved(run), status=201)


urlpatterns = [path("api/financial-sandboxes/", sandboxes)]
