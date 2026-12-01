"""Public authentication observations; secrets and actor roles are forbidden."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from safeflow.contracts import Boundary, validate_timestamp_input


class AuthLog(Boundary):
    log_id: UUID
    auth_seq: int = Field(strict=True, ge=1)
    source_account_id: UUID
    device_id: UUID | None = None
    kind: Literal["coverage", "login", "recovery", "session_created"]
    success: bool = Field(strict=True)
    occurred_at: datetime
    recorded_at: datetime
    session_id: UUID | None = None
    session_expires_at: datetime | None = None
    session_recovered: bool | None = Field(default=None, strict=True)

    @field_validator("occurred_at", "recorded_at", "session_expires_at", mode="before")
    @classmethod
    def aware(cls, value):
        return None if value is None else validate_timestamp_input(value)

    @field_validator("occurred_at", "recorded_at", "session_expires_at")
    @classmethod
    def utc(cls, value):
        return None if value is None else value.astimezone(UTC)

    @model_validator(mode="after")
    def coherent(self):
        if self.recorded_at < self.occurred_at:
            raise ValueError("recording cannot precede action")
        if self.kind == "coverage" and not self.success:
            raise ValueError("coverage requires explicit available collection")
        if self.kind == "session_created" and (
            not self.success
            or self.session_id is None
            or self.device_id is None
            or self.session_expires_at is None
            or self.session_expires_at <= self.occurred_at
            or self.session_recovered is None
        ):
            raise ValueError("session creation requires successful bounded public session")
        return self


class PaymentAccessLink(Boundary):
    event_id: UUID
    source_account_id: UUID
    device_id: UUID
    session_id: UUID
    authenticated_at: datetime

    @field_validator("authenticated_at", mode="before")
    @classmethod
    def aware(cls, value):
        return validate_timestamp_input(value)

    @field_validator("authenticated_at")
    @classmethod
    def utc(cls, value):
        return value.astimezone(UTC)
