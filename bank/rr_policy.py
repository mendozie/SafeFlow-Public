"""Opt-in RR01 sender-policy adapter over the bank's saved monetary receipts."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.db.models import Max
from django.utils.module_loading import import_string
from rest_framework.exceptions import ValidationError

from bank.models import Journal, Payment
from bank.release_policy import require_world_write
from scripts.phase4.rr_core import (
    THRESHOLD_PAIRS,
    AttemptRecord,
    Instruction,
    SenderObservation,
    SettledRecord,
    policy_action,
    sender_snapshot,
)


def configuration(world):
    if getattr(settings, "SAFEFLOW_RR01_ENABLED", False) is not True:
        raise ValidationError("rr01_explicit_settings_required")
    config = world.financial_policy["rr01_policy"]
    if (
        not isinstance(config, dict)
        or set(config) - {"thresholds", "device_context", "action_profile"}
        or not {"thresholds", "device_context"} <= set(config)
        or set(world.financial_policy) != {"rr01_policy"}
        or world.detector_mode != "rules"
    ):
        raise ValidationError("rr01_unsupported_configuration")
    pair = config["thresholds"]
    if (
        not isinstance(pair, list)
        or len(pair) != 2
        or type(pair[0]) is not int
        or (pair[1] is not None and type(pair[1]) is not int)
        or tuple(pair) not in THRESHOLD_PAIRS
        or config["device_context"] not in ("known", "new", "unknown")
        or config.get("action_profile", "diagnostic_permanent_decline")
        not in (
            "diagnostic_permanent_decline",
            "ordinary_account_confirm",
        )
    ):
        raise ValidationError("rr01_unregistered_policy_configuration")
    return config


def observations(payment, config):
    """Journal IDs order this local source; World lock fixes the decision cutoff."""
    world = payment.world
    sequence = (Journal.objects.filter(payment__world=world).aggregate(last=Max("id"))["last"] or 0) + 1
    instruction = Instruction(
        str(world.pk),
        str(payment.pk),
        str(payment.source_id),
        str(payment.target_id),
        payment.amount,
        int(world.clock.timestamp()),
        sequence,
    )
    settlements = []
    provenance = []
    receipts = (
        Journal.objects.filter(payment__world=world, kind="settled", payment__state="settled", at__lte=world.clock)
        .select_related("payment")
        .prefetch_related("payment__ledger_set")
        .order_by("id")
    )
    for receipt in receipts:
        prior = receipt.payment
        ledger = list(prior.ledger_set.all())
        if len(ledger) != 2 or {row.account_id: row.delta for row in ledger} != {
            prior.source_id: -prior.amount,
            prior.target_id: prior.amount,
        }:
            raise ValidationError("rr01_settlement_receipt_invalid")
        settlements.append(
            SettledRecord(
                str(world.pk),
                str(prior.pk),
                str(prior.source_id),
                str(prior.target_id),
                prior.amount,
                int(receipt.at.timestamp()),
                int(receipt.at.timestamp()),
                receipt.pk,
            )
        )
        provenance.append(
            {
                "source_kind": "actual_postgresql",
                "database": settings.DATABASES["default"]["NAME"],
                "payment": str(prior.pk),
                "journal": receipt.pk,
                "ledger": [row.pk for row in ledger],
            }
        )
    attempts = []
    for prior in Payment.objects.filter(world=world).prefetch_related("journal_set"):
        first = min(prior.journal_set.all(), key=lambda row: row.pk, default=None)
        if first is not None and first.at <= world.clock:
            attempts.append(
                AttemptRecord(
                    str(world.pk),
                    str(prior.pk),
                    str(prior.source_id),
                    int(first.at.timestamp()),
                    first.pk,
                )
            )
    observation = SenderObservation(config["device_context"], tuple(settlements), tuple(attempts))
    return instruction, observation, provenance


def mandatory_incident(instruction):
    """Consume RR-B typed immutable source receipts through its own projector."""
    provider = getattr(settings, "SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER", None)
    if provider is None:
        return {"status": "PENDING_PROVIDER", "active_mature_qualified": None}
    if isinstance(provider, str):
        provider = import_string(provider)
    if not callable(provider):
        raise ValidationError("rr01_typed_incident_provider_required")
    from scripts.phase4.receiver_information import IncidentSourceSnapshot, project_incident_risk
    from scripts.phase4.receiver_observation_v1 import ObservationCutoff

    try:
        bundle = provider(instruction)
    except (ValueError, TypeError) as error:
        raise ValidationError("rr01_invalid_incident_source") from error
    if type(bundle) is not tuple or len(bundle) != 4:
        raise ValidationError("rr01_typed_incident_source_bundle_required")
    source, revisions, reports, settlements = bundle
    if any(type(records) is not tuple for records in (revisions, reports, settlements)):
        raise ValidationError("rr01_immutable_incident_source_records_required")
    if type(source) is not IncidentSourceSnapshot or source.world_id != instruction.world_id:
        raise ValidationError("rr01_incident_source_world_mismatch")
    cutoff = ObservationCutoff(
        datetime.fromtimestamp(instruction.decision_at, timezone.utc), instruction.decision_sequence
    )
    try:
        risk = project_incident_risk(
            revisions,
            reports,
            settlements,
            receiver_account_id=instruction.recipient,
            candidate_instruction_id=instruction.payment_id,
            cutoff=cutoff,
            source=source,
        )
    except (ValueError, TypeError) as error:
        raise ValidationError("rr01_invalid_incident_source") from error
    return {
        "status": "AVAILABLE",
        **asdict(risk),
        "source": {
            "source_id": source.source_id,
            "world_id": source.world_id,
            "receiver_account_id": source.receiver_account_id,
            "history_complete": source.history_complete,
            "as_of": {"at": source.as_of.at.isoformat(), "ingestion_sequence": source.as_of.ingestion_sequence},
        },
    }


def create_rr_transfer(payment, source, target, context):
    """Select risk action, then use the unchanged bank settlement/release boundary."""
    require_world_write(payment.world)
    from bank.login_context import save_payment_context
    from bank.services import settle

    config = configuration(payment.world)
    instruction, observation, provenance = observations(payment, config)
    sender = sender_snapshot(instruction, observation)
    proposed_action = policy_action(sender["score"], tuple(config["thresholds"]))
    profile = config.get("action_profile", "diagnostic_permanent_decline")
    floor = mandatory_incident(instruction) if profile == "ordinary_account_confirm" else None
    action = proposed_action
    if profile == "ordinary_account_confirm" and (
        proposed_action == "final_decline" or floor["active_mature_qualified"] is True
    ):
        action = "independent_challenge"
    bank_action = {"allow": "allow", "independent_challenge": "confirm", "final_decline": "decline"}[action]
    payment.assessment = {
        "version": "rr01.sender.v1",
        "sender": sender,
        "instruction": asdict(instruction),
        "observation": asdict(observation),
        "settlement_provenance": provenance,
    }
    payment.policy = {
        "version": "rr01-policy.v1",
        "registration": "RR01-R1",
        "arm": "sender",
        "thresholds": config["thresholds"],
        "risk_action": proposed_action,
        "action": bank_action,
        "requires_confirmation": action == "independent_challenge",
    }
    if profile == "ordinary_account_confirm":
        payment.assessment["mandatory_incident"] = floor
        payment.policy.update(
            action_profile=profile,
            proposed_action=proposed_action,
            executed_action=action,
            permanent_decline_not_admitted=proposed_action == "final_decline",
        )
    if action == "independent_challenge":
        payment.policy["independent_authorization"] = True
        if profile == "ordinary_account_confirm":
            from scripts.phase4.rr_core import confirmation_deadline

            payment.deadline = datetime.fromtimestamp(confirmation_deadline(instruction.decision_at), timezone.utc)
            payment.policy.update(
                initial_acceptance_suspended_at=payment.world.clock.isoformat(),
                notice={
                    "code": "rr01_ordinary_account_confirmation",
                    "proposed_action": proposed_action,
                    "permanent_decline_not_admitted": proposed_action == "final_decline",
                },
                requested_information={"voluntary": True},
            )
        else:
            payment.deadline = payment.world.clock + timedelta(hours=24)
    payment.state = {"allow": "ready", "independent_challenge": "awaiting_confirmation", "final_decline": "declined"}[
        action
    ]
    payment.save()
    save_payment_context(payment, context)
    if action != "final_decline":
        source.reserved += payment.amount
        source.save(update_fields=["reserved"])
    Journal.objects.create(payment=payment, kind=payment.state, at=payment.world.clock)
    if profile == "ordinary_account_confirm" and action == "independent_challenge":
        Journal.objects.create(
            payment=payment,
            kind="rr01_notice",
            at=payment.world.clock,
            payload={
                "notice": payment.policy["notice"],
                "requested_information": payment.policy["requested_information"],
                "initial_acceptance_suspended_at": payment.policy["initial_acceptance_suspended_at"],
            },
        )
    if action == "allow":
        settle(payment, source, target, payment.world.clock)
    return payment, True
