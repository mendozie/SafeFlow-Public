"""Persisted credit contracts; ordinary cash accounts retain their invariants."""

import uuid

from django.conf import settings
from django.db import models


class CreditCashPosition(models.Model):
    """Physical educational cash held by one owner in one world."""

    world = models.ForeignKey("bank.World", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    balance_minor = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["world", "owner"], name="credit_cash_owner_world")]


class CreditFacility(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    world = models.ForeignKey("bank.World", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    account = models.OneToOneField("bank.Account", on_delete=models.PROTECT)
    terms_version = models.CharField(max_length=40, default="educational-credit-v1")
    state = models.JSONField()
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField()
    idempotency_key = models.CharField(max_length=80)
    body = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "world"], name="credit_one_owner_world"),
            models.UniqueConstraint(fields=["owner", "idempotency_key"], name="credit_offer_owner_key"),
        ]


class CreditCommand(models.Model):
    facility = models.ForeignKey(CreditFacility, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    idempotency_key = models.CharField(max_length=80)
    body = models.JSONField()
    at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["actor", "idempotency_key"], name="credit_command_actor_key")]


class CreditInstruction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    facility = models.ForeignKey(CreditFacility, on_delete=models.PROTECT)
    target = models.ForeignKey("bank.Account", null=True, on_delete=models.PROTECT)
    body = models.JSONField()
    event = models.JSONField(default=dict)
    assessment = models.JSONField(default=dict)
    policy = models.JSONField(default=dict)
    state = models.CharField(max_length=30)
    created_at = models.DateTimeField()
    deadline = models.DateTimeField(null=True)
    not_before = models.DateTimeField(null=True)


class CreditJournal(models.Model):
    facility = models.ForeignKey(CreditFacility, on_delete=models.PROTECT)
    revision = models.PositiveBigIntegerField()
    at = models.DateTimeField()
    kind = models.CharField(max_length=40)
    payload = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["facility", "revision"], name="credit_journal_revision")]


class CreditCaseNote(models.Model):
    instruction = models.ForeignKey(CreditInstruction, on_delete=models.PROTECT)
    analyst = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    revision = models.PositiveBigIntegerField()
    idempotency_key = models.CharField(max_length=80)
    body = models.JSONField()
    at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["instruction", "revision"], name="credit_case_revision"),
            models.UniqueConstraint(fields=["analyst", "idempotency_key"], name="credit_case_analyst_key"),
        ]
