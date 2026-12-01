"""Atomic cash/credit boundary. World lock serializes every instrument in a world."""

import uuid
from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from bank import credit_engine
from bank.credit_models import CreditCashPosition, CreditCommand, CreditFacility, CreditInstruction, CreditJournal
from bank.credit_terms import increase_offers
from bank.models import Account, World
from bank.release_policy import require_world_write
from bank.services import Conflict, require_free_world


def persist(card, state, kind, *, cash_changes=(), external_delta=0, cash_position_delta=0):
    require_world_write(card.world)
    old_state = card.state
    old = credit_engine.view(card.state)
    new = credit_engine.view(state)
    previous = card.state["entries"]
    if state["entries"][: len(previous)] != previous:
        raise ValueError("credit_history_changed")
    entries = state["entries"][len(previous) :]
    book = []
    for component in ("principal", "interest", "fees"):
        delta = new[component + "_minor"] - old[component + "_minor"]
        if delta:
            book.append({"account": component + "_receivable", "delta_minor": delta})
    income = sum(
        e.get("amount_minor", 0) if e["kind"] == "interest_posted" else e.get("fee_minor", 0)
        for e in entries
        if e["kind"] in ("interest_posted", "settled")
    )
    if income:
        book.append({"account": "bank_income", "delta_minor": -income})
    if external_delta:
        book.append({"account": "external_settlement", "delta_minor": external_delta})
    if cash_position_delta:
        position, _ = CreditCashPosition.objects.select_for_update().get_or_create(
            world_id=card.world_id, owner_id=card.owner_id
        )
        if position.balance_minor + cash_position_delta < 0:
            raise ValidationError("insufficient_cash_position")
        position.balance_minor += cash_position_delta
        position.save(update_fields=["balance_minor"])
        book.append({"account": "cash_position:" + str(position.pk), "delta_minor": -cash_position_delta})
    changes = {}
    for account, delta in cash_changes:
        if account.pk not in changes:
            changes[account.pk] = [account, 0]
        changes[account.pk][1] += delta
    for account, delta in changes.values():
        if delta < 0 and account.balance - account.reserved < -delta:
            raise ValidationError("insufficient_funds")
        account.balance += delta
        account.save(update_fields=["balance"])
        book.append({"account": "cash_liability:" + str(account.pk), "delta_minor": -delta})
    if sum(line["delta_minor"] for line in book):
        raise ValueError("credit_book_unbalanced")
    card.state = state
    card.revision += 1
    card.save(update_fields=["state", "revision"])
    CreditJournal.objects.create(
        facility=card,
        revision=card.revision,
        at=card.world.clock,
        kind=kind,
        payload={"entries": entries, "book": book},
    )
    from bank.financial_events import record_credit_change

    record_credit_change(card, old_state, entries, book, outcome=kind)


def _execute(card, command):
    try:
        return credit_engine.execute(card.state, command, card.world.clock)
    except credit_engine.CreditError as error:
        raise ValidationError(str(error)) from error


def _target(card, body):
    if body["operation_kind"] != "transfer":
        if body.get("target"):
            raise ValidationError("unexpected_target")
        return None
    target = get_object_or_404(Account.objects.select_for_update(), pk=body.get("target"), world=card.world)
    if not target.owner.is_active or (target.kind == "savings" and target.owner_id != card.owner_id):
        raise ValidationError("invalid_target")
    return target


class CreditPolicyUnavailable(APIException):
    status_code = 503
    default_detail = "financial_policy_unavailable"


def evaluate_instruction(card, body, target, *, financial_eligible=True):
    from bank.credit_policy import evaluate_instruction as evaluate

    try:
        return evaluate(card, body, target, financial_eligible=financial_eligible)
    except ValueError as error:
        raise CreditPolicyUnavailable() from error


def spend(card, body):
    target = _target(card, body)
    eligible = True
    try:
        credit_engine.execute(
            card.state,
            {
                "type": "reserve",
                "operation_id": "eligibility-check",
                "amount_minor": int(body["amount_minor"]),
                "operation_kind": body["operation_kind"],
            },
            card.world.clock,
        )
    except credit_engine.CreditError as error:
        if str(error) != "insufficient_credit" or card.state["status"] != "active":
            raise ValidationError(str(error)) from error
        eligible = False
    evaluation = evaluate_instruction(card, body, target, financial_eligible=eligible)
    evaluation["assessment"]["financial_eligible"] = eligible
    if not eligible:
        evaluation["policy"].update(
            action="decline",
            requires_confirmation=False,
            intervention=False,
            reason_codes=[],
            execution_reason="insufficient_credit",
        )
        evaluation["assessment"]["reason_codes"] = []
        evaluation["assessment"]["execution_reason"] = "insufficient_credit"
    else:
        evaluation["policy"]["intervention"] = evaluation["policy"]["action"] != "allow"
    action = evaluation["policy"]["action"]
    state_name = {
        "allow": "ready",
        "confirm": "awaiting_confirmation",
        "cool_off": "cooling_off",
        "decline": "declined",
    }[action]
    not_before = card.world.clock + timedelta(hours=24) if action == "cool_off" else None
    deadline = (
        (not_before or card.world.clock) + timedelta(minutes=10)
        if evaluation["policy"].get("requires_confirmation")
        else None
    )
    instruction = CreditInstruction.objects.create(
        id=evaluation.get("event", {}).get("instruction_id") or uuid.uuid4(),
        facility=card,
        target=target,
        body=body,
        created_at=card.world.clock,
        state=state_name,
        not_before=not_before,
        deadline=deadline,
        **evaluation,
    )
    if action == "decline":
        from bank.financial_events import record

        record(
            world=card.world,
            owner_id=card.owner_id,
            account_id=str(card.pk),
            event_key="credit-decline:" + str(instruction.pk),
            at=card.world.clock,
            kind="decline",
            amount_minor=int(body["amount_minor"]),
            instruction_id=str(instruction.pk),
        )
        persist(card, credit_engine.advance(card.state, card.world.clock), "declined")
        return
    state = _execute(
        card,
        {
            "type": "reserve",
            "operation_id": str(instruction.pk),
            "amount_minor": int(body["amount_minor"]),
            "operation_kind": body["operation_kind"],
        },
    )
    persist(card, state, "reserved")
    if action == "allow":
        settle_instruction(card, instruction)


def settle_instruction(card, instruction):
    require_world_write(card.world)
    if not get_user_model().objects.filter(pk=card.owner_id, is_active=True).exists():
        release_instruction(card, instruction, "declined")
        return
    target = None
    if instruction.target_id:
        target = get_object_or_404(Account.objects.select_for_update(), pk=instruction.target_id, world=card.world)
        if not target.owner.is_active:
            release_instruction(card, instruction, "declined")
            return
    try:
        state = _execute(card, {"type": "settle", "operation_id": str(instruction.pk)})
    except ValidationError:
        release_instruction(card, instruction, "declined")
        return
    amount = int(instruction.body["amount_minor"])
    is_cash = instruction.body["operation_kind"] == "cash"
    persist(
        card,
        state,
        "spend",
        cash_changes=[(target, amount)] if target else [],
        external_delta=-amount if target is None and not is_cash else 0,
        cash_position_delta=amount if is_cash else 0,
    )
    instruction.state = "settled"
    instruction.save(update_fields=["state"])


def release_instruction(card, instruction, state_name):
    require_world_write(card.world)
    state = _execute(card, {"type": "release", "operation_id": str(instruction.pk)})
    persist(card, state, state_name)
    instruction.state = state_name
    instruction.save(update_fields=["state"])


@transaction.atomic
def dispatch(actor, card_id, body):
    reference = get_object_or_404(CreditFacility, pk=card_id)
    if body["command"] == "refund":
        if not actor.groups.filter(name="analyst").exists():
            raise PermissionDenied("analyst_required")
    elif reference.owner_id != actor.pk:
        raise PermissionDenied("credit_not_owned")
    world = World.objects.select_for_update().get(pk=reference.world_id)
    require_free_world(world)
    get_user_model().objects.select_for_update().get(pk=actor.pk)
    card = CreditFacility.objects.select_for_update().select_related("world").get(pk=card_id)
    full_body = {"facility": str(card.pk), **body}
    previous = CreditCommand.objects.filter(actor=actor, idempotency_key=body["idempotency_key"]).first()
    if previous:
        if previous.body != full_body:
            raise Conflict("idempotency_conflict")
        return card
    if body["command"] == "spend":
        spend(card, body)
    elif body["command"] in ("confirm", "cancel"):
        instruction = get_object_or_404(
            CreditInstruction.objects.select_for_update(), pk=body["operation_id"], facility=card
        )
        if instruction.state not in ("awaiting_confirmation", "cooling_off", "confirmed"):
            raise Conflict("invalid_transition")
        if instruction.deadline and world.clock >= instruction.deadline and instruction.state != "confirmed":
            release_instruction(card, instruction, "expired")
        elif body["command"] == "cancel":
            release_instruction(card, instruction, "cancelled")
        elif not instruction.policy.get("requires_confirmation"):
            raise Conflict("confirmation_not_required")
        else:
            instruction.state = "confirmed"
            instruction.save(update_fields=["state"])
            persist(card, credit_engine.advance(card.state, world.clock), "confirmed")
            if not instruction.not_before or world.clock >= instruction.not_before:
                settle_instruction(card, instruction)
    elif body["command"] == "repay":
        source = get_object_or_404(
            Account.objects.select_for_update(), pk=body.get("source", card.account_id), owner=card.owner, world=world
        )
        amount = int(body["amount_minor"])
        state = _execute(card, {"type": "repay", "amount_minor": amount, "operation_id": str(uuid.uuid4())})
        persist(card, state, "repay", cash_changes=[(source, -amount)])
    elif body["command"] == "refund":
        instruction = get_object_or_404(CreditInstruction, pk=body["operation_id"], facility=card)
        accounts = {
            str(a.pk): a
            for a in Account.objects.select_for_update()
            .filter(pk__in=[card.account_id, instruction.target_id])
            .order_by("pk")
        }
        amount = int(body["amount_minor"])
        state = _execute(
            card,
            {
                "type": "refund",
                "amount_minor": amount,
                "original_operation_id": str(instruction.pk),
                "operation_id": str(uuid.uuid4()),
            },
        )
        surplus = state["entries"][-1]["surplus_minor"]
        changes = [(accounts[str(card.account_id)], surplus)] if surplus else []
        if instruction.target_id:
            changes.append((accounts[str(instruction.target_id)], -amount))
        is_cash = instruction.body["operation_kind"] == "cash"
        persist(
            card,
            state,
            "refund",
            cash_changes=changes,
            external_delta=amount if not instruction.target_id and not is_cash else 0,
            cash_position_delta=-amount if is_cash else 0,
        )
    else:
        command = {"type": body["command"]}
        if body["command"] == "increase":
            command["limit_minor"] = int(body["limit_minor"])
            if command["limit_minor"] not in increase_offers(card.state):
                raise ValidationError("credit_offer_not_available")
        state = _execute(card, command)
        persist(card, state, body["command"])
    CreditCommand.objects.create(
        facility=card, actor=actor, idempotency_key=body["idempotency_key"], body=full_body, at=world.clock
    )
    return card


def process_credit_due(world):
    require_world_write(world)
    for card in CreditFacility.objects.select_for_update().select_related("world").filter(world=world).order_by("pk"):
        final = world.clock
        pending = list(
            CreditInstruction.objects.select_for_update()
            .filter(facility=card, state__in=["awaiting_confirmation", "cooling_off", "confirmed"])
            .order_by("created_at", "pk")
        )
        start = datetime.fromisoformat(card.state["at"])
        if start > final:
            continue
        boundaries = sorted(
            {
                max(start, instant)
                for instruction in pending
                for instant in (instruction.not_before, instruction.deadline)
                if instant and instant <= final
            }
            | {final}
        )
        for boundary in boundaries:
            card.world.clock = boundary
            state = credit_engine.advance(card.state, boundary)
            if state != card.state:
                persist(card, state, "advance")
            for instruction in pending:
                if instruction.state not in ("awaiting_confirmation", "cooling_off", "confirmed"):
                    continue
                if instruction.deadline and boundary >= instruction.deadline and instruction.state != "confirmed":
                    release_instruction(card, instruction, "expired")
                elif instruction.not_before and boundary >= instruction.not_before:
                    if instruction.state == "confirmed" or not instruction.policy.get("requires_confirmation"):
                        settle_instruction(card, instruction)
        card.world.clock = final
