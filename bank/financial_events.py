"""Typed, owner-scoped financial observations; never accepts hidden scenario truth."""

from django.db import transaction

from bank.financial_models import FinancialEvent
from bank.release_policy import require_world_write

KINDS = frozenset(
    {
        "opening",
        "cash_inflow",
        "cash_outflow",
        "credit_limit_released",
        "attempt",
        "reserve",
        "release",
        "settle",
        "decline",
        "repay",
        "refund",
    }
)
PAYLOAD_FIELDS = frozenset(
    {"inflow_type", "operation_kind", "recipient_id", "device_changed", "available_minor", "recipient_new"}
)


def envelope(row):
    return {
        "event_id": str(row.pk),
        "owner_id": str(row.owner_id),
        "account_id": row.account_id,
        "instruction_id": row.instruction_id,
        "at": row.at.isoformat(),
        "sequence": row.pk,
        "kind": row.kind,
        "amount_minor": row.amount_minor,
        "payload": row.payload,
    }


@transaction.atomic
def record(*, world, owner_id, account_id, event_key, at, kind, amount_minor=0, instruction_id=None, payload=None):
    require_world_write(world)
    if kind not in KINDS or type(amount_minor) is not int or amount_minor < 0:
        raise ValueError("invalid_financial_event")
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("aware_datetime_required")
    payload = dict(payload or {})
    if set(payload) - PAYLOAD_FIELDS:
        raise ValueError("unknown_financial_payload")
    if "inflow_type" in payload and (
        kind != "cash_inflow"
        or payload["inflow_type"] not in ("own_topup", "salary", "bank_credit", "other", "unknown")
    ):
        raise ValueError("invalid_inflow_type")
    if "available_minor" in payload and (type(payload["available_minor"]) is not int or payload["available_minor"] < 0):
        raise ValueError("invalid_available_minor")
    for flag in ("device_changed", "recipient_new"):
        if flag in payload and payload[flag] is not None and type(payload[flag]) is not bool:
            raise ValueError("invalid_financial_flag")
    values = {
        "owner_id": owner_id,
        "account_id": str(account_id),
        "at": at,
        "kind": kind,
        "amount_minor": amount_minor,
        "instruction_id": str(instruction_id) if instruction_id else None,
        "payload": payload,
    }
    row, created = FinancialEvent.objects.get_or_create(world=world, event_key=event_key, defaults=values)
    if not created and any(getattr(row, field) != value for field, value in values.items()):
        raise ValueError("financial_event_conflict")
    return row


def history(world, owner_id, at, *, before_sequence=None):
    rows = FinancialEvent.objects.filter(world=world, owner_id=owner_id)
    if before_sequence is None:
        rows = rows.filter(at__lte=at)
    else:
        rows = rows.filter(at__lte=at, pk__lt=before_sequence)
    return [envelope(row) for row in rows.order_by("at", "pk")]


def record_credit_change(card, old_state, entries, book, *, outcome=None):
    """Project committed ledger changes; credit capacity never becomes cash income."""
    from datetime import datetime

    from bank.models import Account

    released = old_state["released_limit_minor"]
    for entry in entries:
        mapped = {
            "limit_available": "credit_limit_released",
            "reserved": "reserve",
            "released": "release",
            "settled": "settle",
            "repaid": "repay",
            "refunded": "refund",
        }.get(entry["kind"])
        if mapped is None:
            continue
        amount = entry.get("amount_minor", 0)
        if mapped == "credit_limit_released":
            amount = entry["limit_minor"] - released
            released = entry["limit_minor"]
        operation_id = entry.get("operation_id")
        operation = card.state["operations"].get(operation_id, {})
        payload = {"operation_kind": operation["operation_kind"]} if operation else {}
        if operation_id:
            attempt = FinancialEvent.objects.filter(
                world=card.world, owner_id=card.owner_id, kind="attempt", instruction_id=operation_id
            ).first()
            if attempt and "recipient_id" in attempt.payload:
                payload["recipient_id"] = attempt.payload["recipient_id"]
        record(
            world=card.world,
            owner_id=card.owner_id,
            account_id=str(card.pk),
            event_key=f"credit:{card.pk}:{entry['sequence']}",
            at=datetime.fromisoformat(entry["at"]),
            kind=mapped,
            amount_minor=amount,
            instruction_id=operation_id,
            payload=payload,
        )
        if mapped == "release" and outcome in ("expired", "declined"):
            record(
                world=card.world,
                owner_id=card.owner_id,
                account_id=str(card.pk),
                event_key=f"credit-decline:{card.pk}:{entry['sequence']}",
                at=datetime.fromisoformat(entry["at"]),
                kind="decline",
                amount_minor=amount,
                instruction_id=operation_id,
                payload=payload,
            )

    # The book uses liabilities with the opposite sign to the customer's cash.
    for index, line in enumerate(book):
        if not line["account"].startswith("cash_liability:"):
            continue
        account_id = line["account"].split(":", 1)[1]
        account = Account.objects.get(pk=account_id)
        delta = -line["delta_minor"]
        if not delta:
            continue
        inflow = "bank_credit" if any(e["kind"] == "settled" for e in entries) else "other"
        payload = {"inflow_type": inflow} if delta > 0 else {}
        record(
            world=card.world,
            owner_id=account.owner_id,
            account_id=account_id,
            event_key=f"credit-cash:{card.pk}:{card.revision}:{index}",
            at=card.world.clock,
            kind="cash_inflow" if delta > 0 else "cash_outflow",
            amount_minor=abs(delta),
            payload=payload,
        )


def record_cash_settlement(payment, source, target, now):
    """Ordinary cash transfers remain governed by their existing detector."""
    common = {"world": payment.world, "at": now, "amount_minor": payment.amount, "instruction_id": str(payment.pk)}
    record(
        **common,
        owner_id=source.owner_id,
        account_id=str(source.pk),
        event_key=f"cash-settle:{payment.pk}",
        kind="settle",
        payload={"operation_kind": "transfer", "recipient_id": str(target.pk)},
    )
    record(
        **common,
        owner_id=source.owner_id,
        account_id=str(source.pk),
        event_key=f"cash-out:{payment.pk}",
        kind="cash_outflow",
    )
    record(
        **common,
        owner_id=target.owner_id,
        account_id=str(target.pk),
        event_key=f"cash-in:{payment.pk}",
        kind="cash_inflow",
        payload={"inflow_type": "own_topup" if source.owner_id == target.owner_id else "other"},
    )


def record_cash_refund(refund, source, target, now):
    """Restitution moves cash, but is neither a new attempt nor a settlement."""
    common = {"world": refund.world, "at": now, "amount_minor": refund.amount, "instruction_id": str(refund.pk)}
    for kind in ("refund", "cash_outflow"):
        record(
            **common,
            owner_id=source.owner_id,
            account_id=str(source.pk),
            event_key=f"cash-refund-{kind}:{refund.pk}",
            kind=kind,
        )
    record(
        **common,
        owner_id=target.owner_id,
        account_id=str(target.pk),
        event_key=f"cash-refund-in:{refund.pk}",
        kind="cash_inflow",
        payload={"inflow_type": "other"},
    )


def record_cash_release(payment, source, state, now):
    common = {
        "world": payment.world,
        "owner_id": source.owner_id,
        "account_id": str(source.pk),
        "at": now,
        "amount_minor": payment.amount,
        "instruction_id": str(payment.pk),
    }
    record(**common, event_key=f"cash-release:{payment.pk}", kind="release")
    if state in ("declined", "expired"):
        record(**common, event_key=f"cash-decline:{payment.pk}", kind="decline")
