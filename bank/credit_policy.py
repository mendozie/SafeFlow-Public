"""The credit API uses the same observable prefix and bounded policy as the lab."""

import uuid

from bank import credit_engine, financial_prefix
from bank.financial_deployment import model_score
from bank.financial_events import history, record
from bank.financial_models import FinancialEvent
from bank.release_policy import require_world_write
from scripts.phase4.event_policy_projector import PROJECTOR_VERSION, policy, project, source_hash


def evaluate_instruction(card, body, target, *, financial_eligible=True):
    kind = body["operation_kind"]
    recipient = (
        str(target.pk) if target else ("merchant:" + body.get("merchant", "demo-shop") if kind == "purchase" else None)
    )
    return evaluate_observation(
        card.world,
        card.owner_id,
        str(card.pk),
        int(body["amount_minor"]),
        kind,
        recipient,
        credit_engine.view(card.state)["available_minor"],
        own_recipient=bool(target and target.owner_id == card.owner_id),
        financial_eligible=financial_eligible,
    )


def evaluate_observation(
    world,
    owner_id,
    account_id,
    amount_minor,
    operation_kind,
    recipient,
    available_minor,
    instruction_id=None,
    *,
    device_changed=None,
    own_recipient=False,
    financial_eligible=True,
):
    require_world_write(world)
    config = world.financial_policy or {"mode": "rules", "strength": 1, "reaction": "verify"}
    if config.get("feature_schema", PROJECTOR_VERSION) not in (PROJECTOR_VERSION, financial_prefix.SCHEMA):
        raise ValueError("invalid_financial_feature_schema")
    snapshot = (
        financial_prefix.capture_context(world, owner_id)
        if config.get("feature_schema") == financial_prefix.SCHEMA
        else None
    )
    if snapshot is not None:
        recipient_new = (
            not any(
                row["kind"] == "settle" and row.get("payload", {}).get("recipient_id") == recipient
                for row in snapshot["history"]
            )
            if recipient
            else None
        )
    else:
        recipient_new = (
            not FinancialEvent.objects.filter(
                world=world, owner_id=owner_id, kind="settle", payload__recipient_id=recipient
            ).exists()
            if recipient
            else None
        )
    if own_recipient:
        recipient_new = False
    instruction_id = instruction_id or str(uuid.uuid4())
    payload = {
        "operation_kind": operation_kind,
        "recipient_id": recipient,
        "recipient_new": recipient_new,
        "device_changed": device_changed,
        "available_minor": available_minor,
    }
    row = record(
        world=world,
        owner_id=owner_id,
        account_id=account_id,
        event_key="credit-attempt:" + instruction_id,
        at=world.clock,
        kind="attempt",
        amount_minor=amount_minor,
        instruction_id=instruction_id,
        payload=payload,
    )
    event = {
        "event_id": str(row.pk),
        "owner_id": str(owner_id),
        "account_id": account_id,
        "instruction_id": instruction_id,
        "at": world.clock.isoformat(),
        "sequence": row.pk,
        "amount_minor": row.amount_minor,
        **payload,
    }
    if snapshot is not None:
        snapshot["candidate"] = {**event, "world_id": str(world.pk)}
        snapshot_sha256 = financial_prefix.snapshot_hash(snapshot)
        features = financial_prefix.project_snapshot(snapshot, snapshot_sha256)
        projector_version = financial_prefix.SCHEMA
        projector_hash = financial_prefix.source_hash()
    else:
        prefix = history(world, owner_id, world.clock, before_sequence=row.pk)
        features = project(prefix, event)
        projector_version, projector_hash = PROJECTOR_VERSION, source_hash()
    expected_hash = config.get("projector_hash")
    if expected_hash and expected_hash != projector_hash:
        raise ValueError("financial_projector_source_mismatch")
    score = model_score(features, config) if financial_eligible and config.get("mode", "rules") != "rules" else None
    result = (
        policy(features, config, score=score)
        if financial_eligible
        else {"action": "allow", "reason_codes": [], "max_wait_seconds": 0, "projector_version": PROJECTOR_VERSION}
    )
    result["projector_version"] = projector_version
    action = {"allow": "allow", "verify": "confirm", "hold": "cool_off"}[result["action"]]
    decision = {
        **result,
        "version": "financial-policy.v1",
        "action": action,
        "requires_confirmation": action == "confirm",
        "confirmation_seconds": 600,
        "hold_seconds": 86400,
    }
    assessment = {
        "detector": "financial-rules.v1" if config.get("mode", "rules") == "rules" else "financial-xgboost.v1",
        "score": score,
        "projector_version": projector_version,
        "projector_hash": projector_hash,
        "features": features,
        "reason_codes": result["reason_codes"],
        "quality_status": config.get("quality_status", "quality_not_evaluated"),
        "policy_config": config,
        "financial_eligible": financial_eligible,
    }
    if snapshot is not None:
        assessment.update(
            input_snapshot=snapshot,
            input_snapshot_sha256=snapshot_sha256,
            native_support_status=config.get("native_support_status", "not_measured"),
            unknown_observations=["device_changed"] if device_changed is None else [],
        )
    return {"event": event, "assessment": assessment, "policy": decision}
