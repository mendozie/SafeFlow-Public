"""Durable snapshots for hypothetical laboratory evaluations."""

import uuid

from django.db import models
from django.utils import timezone


class LabSandboxRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey("bank.ReplayRun", on_delete=models.PROTECT, related_name="sandbox_runs")
    retry_of = models.ForeignKey("self", on_delete=models.PROTECT, null=True, related_name="retries")
    idempotency_key = models.CharField(max_length=80)
    input_version = models.CharField(max_length=32, default="lab.sandbox.v1")
    source_sha256 = models.CharField(max_length=64)
    config = models.JSONField()
    state = models.CharField(max_length=24, default="queued")
    result = models.JSONField(default=dict)
    error = models.CharField(max_length=200, blank=True)
    resource_usage = models.JSONField(default=dict)
    execution_token = models.UUIDField(null=True)
    created_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        app_label = "bank"
        constraints = [models.UniqueConstraint(fields=["source", "idempotency_key"], name="lab_sandbox_source_key")]
