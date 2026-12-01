"""Research-only admission of account-scoped bank receiver observations."""

from datetime import datetime, timedelta, timezone

ROW_FIELDS = frozenset({"pk", "world_id", "account_id", "at", "kind", "amount_minor", "instruction_id", "payload"})
REF_FIELDS = frozenset({"world_id", "source_account_id", "target_account_id", "amount_minor", "created_at"})
PAYLOAD_FIELDS = frozenset(
    {"inflow_type", "operation_kind", "recipient_id", "device_changed", "available_minor", "recipient_new"}
)


def _identifier(value):
    if type(value) is not str or not value.strip():
        raise ValueError("public_identifier_required")


def _aware(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware_datetime_required")
    return value.astimezone(timezone.utc)


def _minor(value):
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative_minor_required")


def bank_receiver_snapshot(
    rows,
    payment_refs,
    *,
    world_id,
    receiver_account_id,
    candidate_instruction_id,
    cutoff_at,
    cutoff_pk,
    lookback=timedelta(days=1),
):
    """Summarize observed cash edges before both event-time and ingestion cutoffs.

    Input rows are explicit public FinancialEvent fields; references contain only
    immutable Payment metadata, never mutable state, assessments or labels.
    PK is a saved ingestion boundary, not an invented observed_at timestamp.
    Counterparty counts are observed lower bounds, not full-history guarantees.
    """
    for value in (world_id, receiver_account_id, candidate_instruction_id):
        _identifier(value)
    cutoff_at = _aware(cutoff_at)
    if type(cutoff_pk) is not int or cutoff_pk < 1:
        raise ValueError("positive_cutoff_pk_required")
    if type(lookback) is not timedelta or lookback <= timedelta(0):
        raise ValueError("positive_lookback_required")
    if type(payment_refs) is not dict:
        raise ValueError("public_payment_refs_required")
    for instruction, ref in payment_refs.items():
        _identifier(instruction)
        if type(ref) is not dict or set(ref) != REF_FIELDS:
            raise ValueError("nonpublic_payment_reference")
        for field in ("world_id", "source_account_id", "target_account_id"):
            _identifier(ref[field])
        _minor(ref["amount_minor"])
        _aware(ref["created_at"])
    directions = {
        name: {
            "observed_count": 0,
            "observed_minor": 0,
            "linked_transfer_count": 0,
            "linked_transfer_minor": 0,
            "unresolved_count": 0,
        }
        for name in ("incoming", "outgoing")
    }
    counterparties = {name: set() for name in directions}
    seen_rows, seen_edges = {}, set()
    for row in rows:
        if type(row) is not dict or set(row) != ROW_FIELDS:
            raise ValueError("nonpublic_financial_row")
        if type(row["pk"]) is not int or row["pk"] < 1:
            raise ValueError("positive_event_pk_required")
        for field in ("world_id", "account_id", "kind"):
            _identifier(row[field])
        if row["instruction_id"] is not None:
            _identifier(row["instruction_id"])
        _minor(row["amount_minor"])
        at = _aware(row["at"])
        if type(row["payload"]) is not dict or set(row["payload"]) - PAYLOAD_FIELDS:
            raise ValueError("nonpublic_financial_payload")
        if any(type(value) not in (str, int, bool, type(None)) for value in row["payload"].values()):
            raise ValueError("nonpublic_financial_payload")
        if (
            row["world_id"] != world_id
            or row["account_id"] != receiver_account_id
            or row["pk"] >= cutoff_pk
            or not cutoff_at - lookback <= at <= cutoff_at
            or row["instruction_id"] == candidate_instruction_id
            or row["kind"] not in ("cash_inflow", "cash_outflow")
        ):
            continue
        previous = seen_rows.get(row["pk"])
        if previous is not None:
            if previous != row:
                raise ValueError("conflicting_financial_row")
            continue
        seen_rows[row["pk"]] = row
        direction = "incoming" if row["kind"] == "cash_inflow" else "outgoing"
        aggregate = directions[direction]
        aggregate["observed_count"] += 1
        aggregate["observed_minor"] += row["amount_minor"]
        ref = payment_refs.get(row["instruction_id"])
        supported = direction == "outgoing" or row["payload"].get("inflow_type") in ("other", "own_topup")
        if ref is None or not supported:
            aggregate["unresolved_count"] += 1
            continue
        endpoint = "target_account_id" if direction == "incoming" else "source_account_id"
        counterparty = "source_account_id" if direction == "incoming" else "target_account_id"
        if (
            ref["world_id"] != world_id
            or ref[endpoint] != receiver_account_id
            or ref["amount_minor"] != row["amount_minor"]
            or _aware(ref["created_at"]) > at
        ):
            raise ValueError("settlement_payment_reference_mismatch")
        edge = (direction, row["instruction_id"])
        if edge in seen_edges:
            raise ValueError("duplicate_settlement_edge")
        seen_edges.add(edge)
        aggregate["linked_transfer_count"] += 1
        aggregate["linked_transfer_minor"] += row["amount_minor"]
        counterparties[direction].add(ref[counterparty])
    for direction, aggregate in directions.items():
        distinct = len(counterparties[direction])
        aggregate["distinct_counterparties_lower_bound"] = distinct
        aggregate["distinct_counterparties_observed"] = None if aggregate["unresolved_count"] else distinct
    return {
        "schema_version": "bank-receiver-source-snapshot.v1",
        "coverage": "observed_rows_only",
        "cutoff_mode": "event_time_and_strict_ingestion_pk",
        **directions,
    }
