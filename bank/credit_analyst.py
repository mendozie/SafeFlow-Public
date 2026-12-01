"""Analyst conclusions are separate, append-only annotations, never detector truth."""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.analyst import analyst_required
from bank.credit_models import CreditCaseNote, CreditInstruction, CreditJournal
from bank.models import World
from bank.release_policy import require_world_write
from bank.services import Conflict


class NoteInput(serializers.Serializer):
    conclusion = serializers.ChoiceField(choices=["unreviewed", "legitimate", "fraud", "inconclusive"])
    note = serializers.CharField(max_length=2000, allow_blank=True)
    expected_revision = serializers.IntegerField(min_value=0)
    idempotency_key = serializers.CharField(min_length=1, max_length=80)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields) or type(data.get("expected_revision")) is not int:
            raise serializers.ValidationError({"detail": "unexpected_fields_or_revision_type"})
        return super().to_internal_value(data)


def case_data(instruction):
    latest = CreditCaseNote.objects.filter(instruction=instruction).order_by("-revision").first()
    operation = instruction.facility.state["operations"].get(str(instruction.pk), {})
    refundable = (
        operation.get("amount_minor", 0) - operation.get("refunded_minor", 0) if instruction.state == "settled" else 0
    )
    return {
        "operation_id": str(instruction.pk),
        "facility_id": str(instruction.facility_id),
        "refundable_minor": str(refundable),
        "owner_name": instruction.facility.owner.get_full_name() or instruction.facility.owner.username,
        "kind": instruction.body["operation_kind"],
        "amount_minor": instruction.body["amount_minor"],
        "state": instruction.state,
        "assessment": instruction.assessment,
        "event": instruction.event,
        "case": {"conclusion": latest.body["conclusion"], "note": latest.body["note"], "revision": latest.revision}
        if latest
        else {"conclusion": "unreviewed", "note": "", "revision": 0},
        "history": [
            {"kind": j.kind, "at": j.at.isoformat(), "payload": j.payload}
            for j in CreditJournal.objects.filter(facility=instruction.facility).order_by("revision")
        ],
        "case_history": [
            {
                "revision": n.revision,
                "at": n.at.isoformat(),
                "analyst": n.analyst_id,
                "conclusion": n.body["conclusion"],
                "note": n.body["note"],
            }
            for n in CreditCaseNote.objects.filter(instruction=instruction).order_by("revision")
        ],
    }


@api_view(["GET"])
def cases(request):
    analyst_required(request.user)
    return Response(
        [
            case_data(i)
            for i in CreditInstruction.objects.select_related("facility__owner").order_by("-created_at", "-id")[:100]
        ]
    )


@api_view(["GET", "PUT"])
@transaction.atomic
def detail(request, instruction_id):
    analyst_required(request.user)
    if request.method == "GET":
        return Response(case_data(get_object_or_404(CreditInstruction, pk=instruction_id)))
    data = NoteInput(data=request.data)
    data.is_valid(raise_exception=True)
    body = dict(data.validated_data)
    reference = get_object_or_404(CreditInstruction.objects.select_related("facility"), pk=instruction_id)
    world = World.objects.select_for_update().get(pk=reference.facility.world_id)
    require_world_write(world)
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    instruction = get_object_or_404(CreditInstruction.objects.select_for_update(), pk=instruction_id)
    previous = CreditCaseNote.objects.filter(analyst=request.user, idempotency_key=body["idempotency_key"]).first()
    if previous:
        if previous.instruction_id != instruction.pk or previous.body != body:
            raise Conflict("idempotency_conflict")
        return Response(case_data(instruction))
    latest = CreditCaseNote.objects.filter(instruction=instruction).order_by("-revision").first()
    revision = latest.revision if latest else 0
    if body["expected_revision"] != revision:
        raise Conflict("case_revision_conflict")
    CreditCaseNote.objects.create(
        instruction=instruction,
        analyst=request.user,
        revision=revision + 1,
        idempotency_key=body["idempotency_key"],
        body=body,
        at=instruction.facility.world.clock,
    )
    return Response(case_data(instruction))


urlpatterns = [path("api/credit/cases/", cases), path("api/credit/cases/<uuid:instruction_id>/", detail)]
