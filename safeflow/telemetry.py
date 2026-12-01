"""Explicit pre-payment evidence, separate from synthetic truth and event.v2.

Example: telemetry_features(payment, authentication_and_registry_observations).
No record means unknown: this boundary makes no claim that collection is complete.
Device recency means the account's last observed registration, not device age.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import field_validator, model_validator

from safeflow.contracts import Boundary, ObservedEvent, validate_timestamp_input

KINDS = ("login", "account_recovery", "device_registration", "beneficiary_registration")


class PrepaymentObservation(Boundary):
    observation_id: UUID
    source_account_id: UUID
    kind: Literal["login", "account_recovery", "device_registration", "beneficiary_registration"]
    origin: Literal["authentication", "session", "device_registry", "beneficiary_registry"]
    occurred_at: datetime
    recorded_at: datetime
    subject_id: UUID | None = None

    @field_validator("occurred_at", "recorded_at", mode="before")
    @classmethod
    def explicit_timestamp(cls, value: object):
        return validate_timestamp_input(value)

    @field_validator("occurred_at", "recorded_at")
    @classmethod
    def utc_timestamp(cls, value: datetime):
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def consistent_provenance(self):
        origins = {
            "login": {"authentication", "session"},
            "account_recovery": {"authentication"},
            "device_registration": {"device_registry"},
            "beneficiary_registration": {"beneficiary_registry"},
        }
        if self.origin not in origins[self.kind]:
            raise ValueError("origin is inconsistent with observation kind")
        if self.kind == "beneficiary_registration" and self.subject_id is None:
            raise ValueError("beneficiary registration requires the beneficiary account subject_id")
        if self.recorded_at < self.occurred_at:
            raise ValueError("recorded_at cannot precede occurred_at")
        return self


def prepayment_features(
    source_account_id: UUID,
    payment_at: datetime,
    observations: Iterable[PrepaymentObservation | dict],
    *,
    target_account_id: UUID | None = None,
) -> dict[str, float | None]:
    """Compute observed pre-payment recency without inventing missing evidence."""
    if not isinstance(payment_at, datetime):
        raise ValueError("payment_at must be an aware datetime")
    validate_timestamp_input(payment_at)
    if not isinstance(source_account_id, UUID) or (
        target_account_id is not None and not isinstance(target_account_id, UUID)
    ):
        raise ValueError("account identifiers must be UUID instances")
    row = {}
    for kind in KINDS:
        row[f"seconds_since_{kind}"] = None
        row[f"{kind}_unknown"] = 1.0
    seen = set()
    for value in observations:
        evidence = PrepaymentObservation.model_validate(value)
        if evidence.observation_id in seen:
            raise ValueError("duplicate observation_id")
        seen.add(evidence.observation_id)
        if evidence.source_account_id != source_account_id:
            raise ValueError("observation belongs to another source account")
        if evidence.occurred_at >= payment_at or evidence.recorded_at >= payment_at:
            raise ValueError("observation must have occurred and been recorded strictly before payment")
        if evidence.kind == "beneficiary_registration" and (
            target_account_id is None or evidence.subject_id != target_account_id
        ):
            continue
        key = f"seconds_since_{evidence.kind}"
        age = (payment_at - evidence.occurred_at).total_seconds()
        row[key] = age if row[key] is None else min(row[key], age)
        row[f"{evidence.kind}_unknown"] = 0.0
    return row


def telemetry_features(
    payment: ObservedEvent, observations: Iterable[PrepaymentObservation | dict]
) -> dict[str, float | None]:
    payment = ObservedEvent.model_validate(payment)
    return prepayment_features(
        payment.source_account_id, payment.occurred_at, observations, target_account_id=payment.target_account_id
    )
