"""Permanent HTTP observations, independent of deletable Django session rows."""

import uuid

from django.conf import settings
from django.db import models


class NativeLoginContext(models.Model):
    binding = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    observed_at = models.DateTimeField()
    context = models.JSONField()
    history = models.JSONField(default=dict)


class PaymentLoginContext(models.Model):
    payment = models.OneToOneField("bank.Payment", primary_key=True, on_delete=models.PROTECT)
    origin = models.ForeignKey(NativeLoginContext, null=True, on_delete=models.PROTECT)
    snapshot = models.JSONField()
