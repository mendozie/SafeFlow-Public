"""Transactional money boundary; detector inputs contain public observations only."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from bank.models import Account, Journal, Ledger, Payment, ReplayRun, World
from bank.release_policy import require_world_write, world_write_allowed
from safeflow.contracts import Money, ObservedEvent
from safeflow.features import FeatureState


class Conflict(APIException):
    status_code = 409


WARNING_VERSION = "transfer-warning.v1"


@transaction.atomic
def record_warning(actor, payment_id, body):
    if (
        not isinstance(body, dict)
        or set(body) != {"version", "event"}
        or body["version"] != WARNING_VERSION
        or body["event"] not in ("shown", "closed", "confirm_clicked", "cancel_clicked")
    ):
        raise ValidationError("invalid_warning_event")
    reference = get_object_or_404(Payment, pk=payment_id, actor=actor)
    world = World.objects.select_for_update().get(pk=reference.world_id)
    require_world_write(world)
    payment = Payment.objects.select_for_update().get(pk=payment_id)
    entries = payment.journal_set.filter(payload__version=WARNING_VERSION)
    kind = "warning_" + body["event"]
    if entries.filter(kind=kind).exists():
        return payment
    payload = {"version": WARNING_VERSION, "recorded_at": timezone.now().isoformat()}
    if body["event"] == "shown":
        payload["allowed_actions"] = payment_actions(payment)
        if not payload["allowed_actions"]:
            raise Conflict("warning_unavailable")
    else:
        shown = entries.filter(kind="warning_shown").first()
        if shown is None:
            raise Conflict("warning_not_shown")
        if body["event"].endswith("_clicked") and body["event"].removesuffix("_clicked") not in shown.payload["allowed_actions"]:
            raise Conflict("warning_action_unavailable")
    Journal.objects.create(payment=payment, kind=kind, at=world.clock, payload=payload)
    return payment


def payment_actions(payment):
    if payment.state not in ("awaiting_confirmation", "cooling_off") or not world_write_allowed(payment.world):
        return []
    if payment.confirmed_at or not payment.policy.get("requires_confirmation", payment.state == "awaiting_confirmation"):
        return ["cancel"]
    if payment.policy.get("independent_authorization"):
        from bank.authorization_models import PaymentAuthorization

        if not PaymentAuthorization.objects.filter(payment=payment, completed_at__isnull=False).exists():
            return ["cancel"]
    return ["confirm", "cancel"]


def require_free_world(world):
    require_world_write(world)
    if ReplayRun.objects.filter(world=world).exclude(state__in=["succeeded", "cancelled"]).exists():
        raise Conflict("world_owned_by_replay")


def payment_data(payment, viewer=None):
    from bank.login_context import payment_context_data

    data = {
        "id": str(payment.pk),
        "source": str(payment.source_id),
        "target": str(payment.target_id),
        "source_name": payment.source.name,
        "target_name": payment.target.name,
        "note": payment.body.get("note", ""),
        "retry_of": payment.body.get("retry_of"),
        "fee_minor": "0",
        "confirmed_at": payment.confirmed_at,
        "amount_minor": str(payment.amount),
        "state": payment.state,
        "created_at": payment.created_at.isoformat(),
        "assessment": payment.assessment,
        "policy": payment.policy,
        "deadline": payment.deadline,
        "not_before": payment.not_before,
        "allowed_actions": payment_actions(payment),
        "journal": list(payment.journal_set.order_by("id").values("kind", "at", "payload")),
        "login_context": payment_context_data(payment),
    }
    if viewer is not None and viewer.pk != payment.source.owner_id:
        data.update(
            assessment=None,
            policy=None,
            deadline=None,
            not_before=None,
            confirmed_at=None,
            allowed_actions=[],
            journal=[row for row in data["journal"] if row["kind"] == "settled"],
            login_context=None,
        )
    return data


@transaction.atomic
def create_transfer(actor, body, *, public_event=None, request_context=None):
    source_ref = Account.objects.filter(pk=body["source"]).first()
    if source_ref is None or source_ref.owner_id != actor.pk:
        raise PermissionDenied("source_not_owned")
    world = World.objects.select_for_update().get(pk=source_ref.world_id)
    if public_event is None:
        require_free_world(world)
    else:
        require_world_write(world)
    # Consistent World -> author -> accounts order, including bank replay.
    get_user_model().objects.select_for_update().get(pk=actor.pk)
    existing = Payment.objects.filter(actor=actor, idempotency_key=body["idempotency_key"]).first()
    if existing:
        if existing.body != body:
            raise Conflict("idempotency_conflict")
        return existing, False
    if (
        body.get("retry_of")
        and not Payment.objects.filter(
            pk=body["retry_of"], actor=actor, world=world, state__in=["cancelled", "expired", "declined", "failed"]
        ).exists()
    ):
        raise ValidationError("invalid_retry_reference")
    accounts = {
        str(a.pk): a
        for a in Account.objects.select_for_update().filter(pk__in=[body["source"], body["target"]]).order_by("pk")
    }
    source = accounts[str(body["source"])]
    target = accounts.get(str(body["target"]))
    if target is None or target.world_id != world.pk or target.pk == source.pk:
        raise ValidationError("invalid_target")
    if target.kind == "savings" and target.owner_id != source.owner_id:
        raise ValidationError("external_savings_target")
    money = Money(amount_minor=body["amount_minor"])
    independent_p2p = world.financial_policy.get("independent_p2p") is True and source.owner_id != target.owner_id
    if independent_p2p and world.financial_policy.get("enable_cash"):
        raise ValidationError("independent_authorization_financial_policy_unsupported")
    if source.balance - source.reserved < money.minor and not world.financial_policy.get("enable_cash"):
        raise ValidationError("insufficient_funds")
    world.sequence += 1
    world.save(update_fields=["sequence"])
    payment = Payment(
        world=world,
        actor=actor,
        source=source,
        target=target,
        amount=money.minor,
        idempotency_key=body["idempotency_key"],
        body=body,
        created_at=world.clock,
    )
    event = ObservedEvent(
        stream_id=world.pk,
        event_id=payment.pk,
        event_seq=world.sequence,
        occurred_at=world.clock,
        source_account_id=source.pk,
        target_account_id=target.pk,
        money=money,
        transfer_kind="own" if source.owner_id == target.owner_id else "peer",
        recipient_new=not Payment.objects.filter(source=source, target=target).exists(),
    )
    if public_event is not None:
        event = ObservedEvent.model_validate(public_event)
        if (
            event.stream_id != world.pk
            or event.source_account_id != source.pk
            or event.target_account_id != target.pk
            or event.money.minor != money.minor
            or event.event_seq != world.sequence
            or event.occurred_at != world.clock
        ):
            raise ValidationError("replay_observation_mismatch")
        payment.id = event.event_id
    from bank.login_context import prepare_payment_context, save_payment_context

    context = prepare_payment_context(actor, request_context)
    if "rr01_policy" in world.financial_policy:
        from bank.rr_policy import create_rr_transfer

        payment.event = event.model_dump(mode="json")
        return create_rr_transfer(payment, source, target, context)
    if world.financial_policy.get("enable_cash"):
        from bank.financial_payments import create_financial_transfer

        payment.event = event.model_dump(mode="json")
        created_payment = create_financial_transfer(payment, source, target)
        save_payment_context(created_payment, context)
        return created_payment, True
    history = FeatureState()
    for prior in Payment.objects.filter(world=world).order_by("event__event_seq"):
        if prior.event:
            history.observe(ObservedEvent.model_validate(prior.event))
    features = history.observe(event)
    payment.event = event.model_dump(mode="json")
    from bank.analyst import rule_assessment
    from bank.detector import evaluate

    prior_events = [
        ObservedEvent.model_validate(p.event)
        for p in Payment.objects.filter(world=world).order_by("event__event_seq")
        if p.event
    ]
    model = evaluate([*prior_events, event], world.artifact_id)
    payment.assessment = {
        **model,
        "features_version": "features.v2",
        "features": features,
        "rules": rule_assessment(features, world.rule_config),
    }
    flagged = payment.assessment["rules"]["flagged"] if world.detector_mode == "rules" else model["model_flagged"]
    if world.detector_mode == "hybrid":
        flagged = flagged or payment.assessment["rules"]["flagged"]
    action = world.flagged_action if flagged else "allow"
    if independent_p2p and action != "decline":
        action = "confirm"
    payment.policy = {
        "version": "policy.v1",
        "action": action,
        "requires_confirmation": action == "confirm" or (action == "cool_off" and world.cooling_confirmation),
    }
    if independent_p2p:
        payment.policy["independent_authorization"] = True
    payment.state = {
        "confirm": "awaiting_confirmation",
        "cool_off": "cooling_off",
        "decline": "declined",
        "allow": "ready",
    }[action]
    if action == "confirm":
        payment.deadline = world.clock + timedelta(hours=24)
    elif action == "cool_off":
        payment.not_before = world.clock + timedelta(hours=48)
        if world.cooling_confirmation:
            payment.deadline = payment.not_before + timedelta(hours=24)
    payment.save()
    save_payment_context(payment, context)
    if world.detector_mode != "rules" and model["model_status"] != "ready":
        payment.state = "failed"
        payment.save(update_fields=["state"])
        Journal.objects.create(payment=payment, kind="failed", at=world.clock, payload={"reason": "model_unavailable"})
        return payment, True
    if action != "decline":
        source.reserved += money.minor
        source.save(update_fields=["reserved"])
    Journal.objects.create(payment=payment, kind=payment.state, at=world.clock)
    if action == "allow":
        settle(payment, source, target, world.clock)
    return payment, True


def settle(payment, source, target, now):
    require_world_write(payment.world)
    require_independent_authorization(payment)
    if not (
        source.owner.is_active
        and target.owner.is_active
        and source.reserved >= payment.amount
        and source.balance >= payment.amount
    ):
        release(payment, source, "declined", now)
        return
    source.reserved -= payment.amount
    source.balance -= payment.amount
    target.balance += payment.amount
    source.save(update_fields=["balance", "reserved"])
    target.save(update_fields=["balance"])
    Ledger.objects.bulk_create(
        [
            Ledger(payment=payment, account=source, delta=-payment.amount),
            Ledger(payment=payment, account=target, delta=payment.amount),
        ]
    )
    payment.state = "settled"
    payment.save(update_fields=["state", "confirmed_at"])
    Journal.objects.create(payment=payment, kind="settled", at=now)
    from bank.financial_events import record_cash_settlement

    record_cash_settlement(payment, source, target, now)


@transaction.atomic
def transition(actor, payment_id, action):
    reference = get_object_or_404(Payment, pk=payment_id, actor=actor)
    world = World.objects.select_for_update().get(pk=reference.world_id)
    require_world_write(world)
    payment = Payment.objects.select_for_update().get(pk=reference.pk)
    accounts = {
        a.pk: a
        for a in Account.objects.select_for_update()
        .filter(pk__in=[payment.source_id, payment.target_id])
        .order_by("pk")
    }
    source, target = accounts[payment.source_id], accounts[payment.target_id]
    if action == "confirm":
        require_independent_authorization(payment)
    if action == "confirm" and payment.state == "settled":
        return payment
    if action == "cancel" and payment.state == "cancelled":
        return payment
    if payment.state not in ("awaiting_confirmation", "cooling_off"):
        raise Conflict("invalid_transition")
    if payment.deadline and world.clock >= payment.deadline and not payment.confirmed_at:
        release(payment, source, "expired", world.clock)
    elif action == "confirm":
        if not payment.policy.get("requires_confirmation", payment.state == "awaiting_confirmation"):
            raise Conflict("confirmation_not_required")
        if not payment.confirmed_at:
            payment.confirmed_at = world.clock
            payment.save(update_fields=["confirmed_at"])
            Journal.objects.create(payment=payment, kind="confirmed", at=world.clock)
        if not payment.not_before or world.clock >= payment.not_before:
            settle(payment, source, target, world.clock)
    elif action == "cancel":
        release(payment, source, "cancelled", world.clock)
    return payment


def require_independent_authorization(payment):
    if payment.policy.get("independent_authorization"):
        # Fail closed until an independently verified authorization is saved.
        from bank.authorization_models import PaymentAuthorization

        if not PaymentAuthorization.objects.filter(payment=payment, completed_at__isnull=False).exists():
            raise PermissionDenied("independent_authorization_required")


def release(payment, source, state, now):
    require_world_write(payment.world)
    payment.state = state
    source.reserved -= payment.amount
    source.save(update_fields=["reserved"])
    payment.save(update_fields=["state"])
    Journal.objects.create(payment=payment, kind=state, at=now)
    from bank.financial_events import record_cash_release

    record_cash_release(payment, source, state, now)


@transaction.atomic
def process_due(world_id):
    world = World.objects.select_for_update().get(pk=world_id)
    require_world_write(world)
    from bank.credit_models import CreditInstruction
    from bank.credit_service import process_credit_due

    final = world.clock
    pending = list(
        Payment.objects.select_for_update()
        .filter(world=world, state__in=["awaiting_confirmation", "cooling_off"])
        .order_by("created_at", "pk")
    )
    credit_pending = CreditInstruction.objects.filter(
        facility__world=world, state__in=["awaiting_confirmation", "cooling_off", "confirmed"]
    )

    def exact_boundary(payment):
        return payment.policy.get("version") == "financial-policy.v1" or (
            payment.policy.get("version") == "rr01-policy.v1"
            and payment.policy.get("action_profile") == "ordinary_account_confirm"
        )

    boundaries = {final}
    for item in [*credit_pending, *(p for p in pending if exact_boundary(p))]:
        boundaries.update(t for t in (item.deadline, item.not_before) if t and t <= final)
    for boundary in sorted(boundaries):
        world.clock = boundary
        process_credit_due(world)
        for payment in pending:
            if payment.state not in ("awaiting_confirmation", "cooling_off"):
                continue
            # Historical worlds retain their existing final-clock behavior.
            if not exact_boundary(payment) and boundary != final:
                continue
            accounts = {
                a.pk: a
                for a in Account.objects.select_for_update()
                .filter(pk__in=[payment.source_id, payment.target_id])
                .order_by("pk")
            }
            source, target = accounts[payment.source_id], accounts[payment.target_id]
            if payment.deadline and boundary >= payment.deadline and not payment.confirmed_at:
                release(payment, source, "expired", boundary)
            elif payment.not_before and boundary >= payment.not_before:
                if payment.confirmed_at or not payment.policy["requires_confirmation"]:
                    Journal.objects.create(payment=payment, kind="rechecked", at=boundary)
                    settle(payment, source, target, boundary)
    world.clock = final


@transaction.atomic
def advance_world(actor, world_id, seconds):
    if not actor.groups.filter(name="researcher").exists():
        raise PermissionDenied("researcher_required")
    if type(seconds) is not int or not 0 <= seconds <= 86400 * 30:
        raise ValidationError("seconds_must_be_integer_between_0_and_2592000")
    world = get_object_or_404(World.objects.select_for_update(), pk=world_id)
    require_free_world(world)
    world.clock += timedelta(seconds=seconds)
    world.save(update_fields=["clock"])
    from bank.tasks import process_due_task

    process_due_task.defer(world_id=str(world.pk))
    process_due(world.pk)
    return {"id": str(world.pk), "clock": world.clock}
