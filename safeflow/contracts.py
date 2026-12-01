"""Small executable event boundary; money and synthetic truth stay distinct."""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

EVENT_VERSION = "event.v2"


def validate_timestamp_input(value: object) -> str | datetime:
    """Accept explicit timezone-bearing RFC3339 text or an internal datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timezone is required")
        return value
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})", value
    ):
        return value
    raise ValueError("expected an aware datetime or RFC3339 timestamp with timezone")


class Boundary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class Money(Boundary):
    # Decimal digits in JSON avoid floating-point conversion in browser clients.
    amount_minor: str = Field(pattern=r"^[1-9][0-9]{0,12}$")
    currency: Literal["RUB"] = "RUB"

    @property
    def minor(self) -> int:
        return int(self.amount_minor)


class ObservedEvent(Boundary):
    contract_version: Literal["event.v2"] = EVENT_VERSION
    stream_id: UUID
    event_id: UUID
    event_seq: int = Field(strict=True, ge=1)
    occurred_at: datetime
    source_account_id: UUID
    target_account_id: UUID
    money: Money
    transfer_kind: Literal["own", "peer", "external_synthetic"] = "peer"
    recipient_new: StrictBool | None = None
    device_changed: StrictBool | None = None

    @field_validator("occurred_at", mode="before")
    @classmethod
    def explicit_timestamp(cls, value: object) -> str | datetime:
        return validate_timestamp_input(value)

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
    contract_version: Literal["truth.v2"] = "truth.v2"
    event_id: UUID
    is_fraud: StrictBool
    scenario: Literal["legitimate", "ato", "social_engineering"]
    episode_id: UUID | None = None
    observed_label: StrictBool | None = None

    legitimate_kind: str | None = None

    @model_validator(mode="after")
    def consistent_episode(self):
        if self.is_fraud:
            if self.scenario == "legitimate" or self.episode_id is None:
                raise ValueError("fraud requires a scenario and episode")
            if self.legitimate_kind is not None:
                raise ValueError("fraud cannot have a legitimate kind")
        elif self.scenario != "legitimate" or self.episode_id is not None:
            raise ValueError("legitimate events cannot have a fraud episode")
        return self
