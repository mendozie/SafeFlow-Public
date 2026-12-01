import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class ReplayRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    idempotency_key = models.CharField(max_length=80)
    config = models.JSONField()
    state = models.CharField(max_length=24, default="queued")
    position = models.PositiveIntegerField(default=0)
    generation = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    world = models.ForeignKey("bank.World", null=True, on_delete=models.PROTECT)
    events = models.JSONField(default=list)
    manifest = models.JSONField(default=dict)
    metrics = models.JSONField(default=dict)
    error = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(null=True, default=timezone.now)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "idempotency_key"], name="replay_owner_key")]


class ReplayTruth(models.Model):
    run = models.OneToOneField(ReplayRun, on_delete=models.PROTECT)
    rows = models.JSONField()


class ReplayResult(models.Model):
    run = models.ForeignKey(ReplayRun, on_delete=models.PROTECT)
    position = models.PositiveIntegerField()
    event_id = models.UUIDField()
    assessment = models.JSONField()
    payment = models.ForeignKey("bank.Payment", null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "position"], name="replay_result_once")]
