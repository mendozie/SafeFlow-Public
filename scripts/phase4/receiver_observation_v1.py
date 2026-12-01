"""Pure as-of receiver observations; input identifiers are joining keys only."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

WINDOWS = (("1h", timedelta(hours=1)), ("24h", timedelta(days=1)), ("30d", timedelta(days=30)))
DIRECTION_FIELDS = (
    "observed_count",
    "observed_minor",
    "distinct_counterparties_lower_bound",
    "counterparty_missing_count",
    "complete",
    "total_count",
    "total_minor",
    "total_distinct_counterparties",
)
FEATURE_NAMES = (
    ("source_available", "receiver_missing", "onward_available")
    + tuple(
        f"{direction}_{field}_{window}"
        for window, _delta in WINDOWS
        for direction in ("incoming", "outgoing")
        for field in DIRECTION_FIELDS
    )
    + tuple(
        f"unresolved_{endpoint}_count_{window}" for window, _delta in WINDOWS for endpoint in ("receiver", "sender")
    )
)


def _identifier(value, *, optional=False):
    if optional and value is None:
        return
    if type(value) is not str or not value.strip():
        raise ValueError("nonempty_identifier_required")


def _aware(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone_aware_datetime_required")
    return value.astimezone(timezone.utc)


def _sequence(value):
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative_sequence_required")


@dataclass(frozen=True, slots=True)
class ObservationCutoff:
    """UTC-normalized observation boundary; records at this exact key are excluded."""

    at: datetime
    ingestion_sequence: int

    def __post_init__(self):
        object.__setattr__(self, "at", _aware(self.at))
        _sequence(self.ingestion_sequence)


@dataclass(frozen=True, slots=True)
class SettledTransferObservation:
    """One immutable observed settlement, not an instruction attempt or label."""

    event_id: str
    instruction_id: str
    sender_account_id: str | None
    receiver_account_id: str | None
    amount_minor: int
    occurred_at: datetime
    observed_at: datetime
    ingestion_sequence: int
    source_id: str
    observing_bank_id: str
    revision: int = 0

    def __post_init__(self):
        for value in (self.event_id, self.instruction_id, self.source_id, self.observing_bank_id):
            _identifier(value)
        for value in (self.sender_account_id, self.receiver_account_id):
            _identifier(value, optional=True)
        object.__setattr__(self, "occurred_at", _aware(self.occurred_at))
        object.__setattr__(self, "observed_at", _aware(self.observed_at))
        if self.observed_at < self.occurred_at:
            raise ValueError("observation_precedes_settlement")
        if type(self.amount_minor) is not int or self.amount_minor <= 0:
            raise ValueError("positive_minor_units_required")
        _sequence(self.ingestion_sequence)
        if type(self.revision) is not int or self.revision != 0:
            raise ValueError("unsupported_revision")


@dataclass(frozen=True, slots=True)
class ReceiverSourceSnapshot:
    """Adapter assertions about one receiver's source visibility at a saved cutoff."""

    source_id: str
    observing_bank_id: str
    receiver_account_id: str | None
    as_of: ObservationCutoff
    coverage_from: datetime | None = None
    incoming_complete: bool = False
    onward_visibility: Literal["none", "bank_account", "established_feed"] = "none"
    onward_complete: bool = False
    receiver_bank_id: str | None = None
    immutable_settlements: bool = True

    def __post_init__(self):
        for value in (self.source_id, self.observing_bank_id):
            _identifier(value)
        for value in (self.receiver_account_id, self.receiver_bank_id):
            _identifier(value, optional=True)
        if type(self.as_of) is not ObservationCutoff:
            raise ValueError("typed_cutoff_required")
        if self.coverage_from is not None:
            object.__setattr__(self, "coverage_from", _aware(self.coverage_from))
            if self.coverage_from > self.as_of.at:
                raise ValueError("coverage_starts_after_snapshot")
        if any(
            type(value) is not bool
            for value in (self.incoming_complete, self.onward_complete, self.immutable_settlements)
        ):
            raise ValueError("boolean_source_flags_required")
        if not self.immutable_settlements:
            raise ValueError("unsupported_mutable_source")
        if type(self.onward_visibility) is not str or self.onward_visibility not in (
            "none",
            "bank_account",
            "established_feed",
        ):
            raise ValueError("unknown_onward_visibility")
        if self.onward_visibility == "bank_account" and self.receiver_bank_id != self.observing_bank_id:
            raise ValueError("bank_visibility_mismatch")
        if self.onward_complete and self.onward_visibility == "none":
            raise ValueError("onward_completeness_requires_visibility")
        if (self.incoming_complete or self.onward_complete) and self.coverage_from is None:
            raise ValueError("coverage_start_required")


def project_receiver_observations(
    records: Iterable[SettledTransferObservation],
    *,
    receiver_account_id: str | None,
    candidate_instruction_id: str,
    cutoff: ObservationCutoff,
    source: ReceiverSourceSnapshot | None,
) -> dict[str, int | None]:
    """Return fixed named numeric features, with None for unestablished quantities.

    Coverage flags are caller assertions, not discovered access guarantees. Only
    records before BOTH the candidate and the source snapshot are projected.
    Complete totals additionally require a matching snapshot and full-window
    coverage. Version 1 rejects revisions; it never resolves them by last-write.
    """
    _identifier(receiver_account_id, optional=True)
    _identifier(candidate_instruction_id)
    if type(cutoff) is not ObservationCutoff:
        raise ValueError("typed_cutoff_required")
    records = list(records)
    if any(type(row) is not SettledTransferObservation for row in records):
        raise ValueError("typed_settled_transfer_required")
    if source is None and records:
        raise ValueError("source_required_for_records")
    if source is not None:
        if type(source) is not ReceiverSourceSnapshot:
            raise ValueError("typed_source_snapshot_required")
        if (source.as_of.at, source.as_of.ingestion_sequence) > (cutoff.at, cutoff.ingestion_sequence):
            raise ValueError("future_source_snapshot")
        if receiver_account_id is not None and source.receiver_account_id != receiver_account_id:
            raise ValueError("source_receiver_mismatch")
    known = source is not None and receiver_account_id is not None
    onward = known and source.onward_visibility != "none"
    result = dict(
        source_available=int(source is not None),
        receiver_missing=int(receiver_account_id is None),
        onward_available=int(bool(onward)),
    )
    rows = (
        [
            row
            for row in records
            if row.occurred_at <= cutoff.at
            and (row.observed_at, row.ingestion_sequence) < (cutoff.at, cutoff.ingestion_sequence)
            and (row.observed_at, row.ingestion_sequence) < (source.as_of.at, source.as_of.ingestion_sequence)
            and row.instruction_id != candidate_instruction_id
        ]
        if known
        else []
    )
    by_event, by_instruction = {}, {}
    for row in rows:
        if (row.source_id, row.observing_bank_id) != (source.source_id, source.observing_bank_id):
            raise ValueError("record_source_mismatch")
        if row.sender_account_id == receiver_account_id and not onward:
            raise ValueError("onward_record_without_visibility")
        previous = by_event.get(row.event_id)
        if previous is not None:
            if previous != row:
                raise ValueError("conflicting_event_requires_source_repair")
            continue
        if row.instruction_id in by_instruction:
            raise ValueError("repeated_instruction_requires_source_repair")
        by_event[row.event_id] = row
        by_instruction[row.instruction_id] = row
    rows = list(by_event.values())
    for name, delta in WINDOWS:
        window = [row for row in rows if row.occurred_at >= cutoff.at - delta]
        incoming = [row for row in window if row.receiver_account_id == receiver_account_id]
        outgoing = [row for row in window if row.sender_account_id == receiver_account_id] if onward else []
        covers_window = (
            known
            and source.coverage_from is not None
            and source.coverage_from <= cutoff.at - delta
            and source.as_of == cutoff
        )
        unresolved_receivers = sum(row.receiver_account_id is None for row in window)
        incoming_complete = bool(covers_window and source.incoming_complete and not unresolved_receivers)
        outgoing_complete = bool(
            covers_window
            and onward
            and source.onward_complete
            and not any(row.sender_account_id is None for row in window)
        )
        for direction, edges, available, complete, endpoint in (
            ("incoming", incoming, known, incoming_complete, "sender_account_id"),
            ("outgoing", outgoing, onward, outgoing_complete, "receiver_account_id"),
        ):
            count = len(edges) if available else None
            amount = sum(row.amount_minor for row in edges) if available else None
            missing = sum(getattr(row, endpoint) is None for row in edges) if available else None
            distinct = len({getattr(row, endpoint) for row in edges if getattr(row, endpoint) is not None})
            result[f"{direction}_observed_count_{name}"] = count
            result[f"{direction}_observed_minor_{name}"] = amount
            result[f"{direction}_distinct_counterparties_lower_bound_{name}"] = distinct if available else None
            result[f"{direction}_counterparty_missing_count_{name}"] = missing
            result[f"{direction}_complete_{name}"] = int(complete)
            result[f"{direction}_total_count_{name}"] = count if complete else None
            result[f"{direction}_total_minor_{name}"] = amount if complete else None
            result[f"{direction}_total_distinct_counterparties_{name}"] = distinct if complete and not missing else None
        result[f"unresolved_receiver_count_{name}"] = unresolved_receivers if known else None
        result[f"unresolved_sender_count_{name}"] = (
            sum(row.sender_account_id is None for row in window) if known else None
        )
    return {name: result[name] for name in FEATURE_NAMES}
