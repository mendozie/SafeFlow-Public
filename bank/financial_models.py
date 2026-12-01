"""Append-only public financial observations shared with the research projector."""

from django.conf import settings
from django.db import models


class FinancialEvent(models.Model):
    world = models.ForeignKey("bank.World", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    account_id = models.CharField(max_length=80)
    event_key = models.CharField(max_length=180)
    at = models.DateTimeField()
    kind = models.CharField(max_length=30)
    amount_minor = models.PositiveBigIntegerField(default=0)
    instruction_id = models.CharField(max_length=80, null=True)
    payload = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["world", "event_key"], name="financial_event_once")]
        indexes = [models.Index(fields=["world", "owner", "at"], name="financial_owner_history")]


class FinancialSandboxRun(models.Model):
    import uuid

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    world = models.OneToOneField("bank.World", on_delete=models.PROTECT)
    idempotency_key = models.CharField(max_length=80)
    body = models.JSONField()
    report = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "idempotency_key"], name="financial_sandbox_owner_key")]
