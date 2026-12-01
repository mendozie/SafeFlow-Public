"""Small executable event boundary; money and synthetic truth stay distinct."""

from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

EVENT_VERSION = "event.v1"
FEATURE_VERSION = "features.v1"
FEATURE_NAMES = ("amount_rub", "count_1h", "sum_1h_rub", "recipient_new", "device_changed", "night")


class Boundary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Money(Boundary):
    # Decimal digits in JSON avoid floating-point conversion in browser clients.
    amount_minor: str = Field(pattern=r"^[1-9][0-9]{0,12}$")
    currency: Literal["RUB"] = "RUB"

    @property
    def minor(self) -> int:
        return int(self.amount_minor)


class ObservedEvent(Boundary):
    contract_version: Literal["event.v1"] = EVENT_VERSION
    stream_id: UUID
    event_id: UUID
    event_seq: int = Field(strict=True, ge=1)
    occurred_at: datetime
    source_account_id: UUID
    target_account_id: UUID
    money: Money
    transfer_kind: Literal["own", "peer", "external_synthetic"] = "peer"
    recipient_new: StrictBool = False
    device_changed: StrictBool = False

    @field_validator("occurred_at")
    @classmethod
    def aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timezone is required")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def different_accounts(self):
        if self.source_account_id == self.target_account_id:
            raise ValueError("source and target must differ")
        return self


class Truth(Boundary):
    event_id: UUID
    is_fraud: StrictBool
    scenario: Literal["legitimate", "ato", "smurfing", "night"]
    episode_id: UUID | None = None
    observed_label: StrictBool | None = None


class TransferCommand(Boundary):
    source_account_id: UUID
    target_account_id: UUID
    money: Money

    @model_validator(mode="after")
    def different_accounts(self):
        if self.source_account_id == self.target_account_id:
            raise ValueError("source and target must differ")
        return self


class FeatureState:
    """One ordered stream; compute from prior attempts, then append current event."""

    def __init__(self):
        self.history = defaultdict(deque)
        self.last_key = None
        self.stream_id = None
        self.seen = set()

    def observe(self, event: ObservedEvent) -> list[float]:
        key = (event.occurred_at, event.event_seq)
        if self.stream_id is not None and self.stream_id != event.stream_id:
            raise ValueError("a state belongs to one stream")
        if self.last_key is not None and key <= self.last_key:
            raise ValueError("late or unordered event")
        if self.last_key is not None and event.event_seq <= self.last_key[1]:
            raise ValueError("event sequence must increase")
        if event.event_id in self.seen:
            raise ValueError("duplicate event")
        history = self.history[event.source_account_id]
        cutoff = event.occurred_at - timedelta(hours=1)
        while history and history[0][0] < cutoff:
            history.popleft()
        local_hour = (event.occurred_at + timedelta(hours=3)).hour
        row = [
            event.money.minor / 100,
            len(history),
            sum(x[1] for x in history) / 100,
            int(event.recipient_new),
            int(event.device_changed),
            int(local_hour < 6 or local_hour >= 22),
        ]
        history.append((event.occurred_at, event.money.minor))
        self.last_key, self.stream_id = key, event.stream_id
        self.seen.add(event.event_id)
        return row


def feature_rows(events: list[ObservedEvent]) -> list[list[float]]:
    state = FeatureState()
    return [state.observe(event) for event in events]


def rule_decision(row: list[float]) -> dict:
    # Technical probe only. Versioned conditions, not a trained or accepted policy.
    reasons = []
    if row[0] >= 5000:
        reasons.append("amount_review.v1")
    if row[3] and row[4]:
        reasons.append("new_recipient_device.v1")
    return {"rules_version": "rules.probe.v1", "action": "confirm" if reasons else "allow", "reasons": reasons}
