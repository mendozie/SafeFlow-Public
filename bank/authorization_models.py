"""Prototype authorization records; private keys never enter the database."""

from django.conf import settings
from django.db import models


class AuthorizationCredential(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    credential_id = models.TextField(unique=True)
    credential_data = models.TextField()
    sign_count = models.PositiveBigIntegerField(default=0)
    enrolled_at = models.DateTimeField()


class EnrollmentGrant(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    state = models.JSONField(default=dict)
    consumed_at = models.DateTimeField(null=True)


class PaymentAuthorization(models.Model):
    payment = models.OneToOneField("bank.Payment", on_delete=models.PROTECT)
    state = models.JSONField()
    binding = models.JSONField()
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True)
    assertion_hash = models.CharField(max_length=64, blank=True)
    credential = models.ForeignKey(AuthorizationCredential, null=True, on_delete=models.PROTECT)
