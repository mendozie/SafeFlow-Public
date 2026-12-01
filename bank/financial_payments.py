"""Opt-in financial-policy cash sandbox; historical worlds keep their detector."""

from datetime import timedelta

from bank.credit_policy import evaluate_observation
from bank.financial_events import record
from bank.models import Journal
from bank.release_policy import require_world_write


def create_financial_transfer(payment, source, target):
    require_world_write(payment.world)
    from bank.services import settle

    world = payment.world
    eligible = payment.amount <= source.balance - source.reserved
    from bank.credit_service import CreditPolicyUnavailable

    try:
        observed = evaluate_observation(
            world,
            source.owner_id,
            str(source.pk),
            payment.amount,
            "transfer",
            str(target.pk),
            source.balance - source.reserved,
            str(payment.pk),
            device_changed=payment.event.get("device_changed"),
            own_recipient=source.owner_id == target.owner_id,
            financial_eligible=eligible,
        )
    except ValueError as error:
        raise CreditPolicyUnavailable() from error
    payment.assessment = {
        **observed["assessment"],
        "financial_event": observed["event"],
        "model_status": "ready" if observed["assessment"]["score"] is not None else "not_evaluated",
        "model_score": observed["assessment"]["score"],
        "model_flagged": "model_risk" in observed["policy"]["reason_codes"],
        "features_version": observed["assessment"]["projector_version"],
        "rules": {"flagged": observed["policy"]["action"] != "allow", "reasons": observed["policy"]["reason_codes"]},
    }
    payment.policy = observed["policy"]
    if not eligible:
        payment.policy.update(action="decline", intervention=False, execution_reason="insufficient_funds")
        payment.state = "declined"
        payment.save()
        record(
            world=world,
            owner_id=source.owner_id,
            account_id=str(source.pk),
            event_key="cash-decline:" + str(payment.pk),
            at=world.clock,
            kind="decline",
            amount_minor=payment.amount,
            instruction_id=str(payment.pk),
        )
        Journal.objects.create(
            payment=payment, kind="declined", at=world.clock, payload={"reason": "insufficient_funds"}
        )
        return payment
    payment.policy["intervention"] = payment.policy["action"] != "allow"
    action = payment.policy["action"]
    payment.state = {"allow": "ready", "confirm": "awaiting_confirmation", "cool_off": "cooling_off"}[action]
    if action == "confirm":
        payment.deadline = world.clock + timedelta(seconds=600)
    elif action == "cool_off":
        payment.not_before = world.clock + timedelta(seconds=86400)
    payment.save()
    source.reserved += payment.amount
    source.save(update_fields=["reserved"])
    record(
        world=world,
        owner_id=source.owner_id,
        account_id=str(source.pk),
        event_key="cash-reserve:" + str(payment.pk),
        at=world.clock,
        kind="reserve",
        amount_minor=payment.amount,
        instruction_id=str(payment.pk),
        payload={"operation_kind": "transfer"},
    )
    Journal.objects.create(payment=payment, kind=payment.state, at=world.clock)
    if action == "allow":
        settle(payment, source, target, world.clock)
    return payment
