import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from bank.login_context_models import NativeLoginContext, PaymentLoginContext  # noqa: F401
from bank.replay_models import ReplayResult, ReplayRun, ReplayTruth  # noqa: F401


class World(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    clock = models.DateTimeField(default=timezone.now)
    sequence = models.PositiveBigIntegerField(default=0)
    rule_config = models.JSONField(default=dict)
    flagged_action = models.CharField(max_length=12, default="confirm")
    cooling_confirmation = models.BooleanField(default=True)
    artifact_id = models.CharField(max_length=64, null=True, blank=True)
    detector_mode = models.CharField(max_length=10, default="rules")
    financial_policy = models.JSONField(default=dict)


class Account(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    world = models.ForeignKey(World, on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=8, choices=[("primary", "Primary"), ("savings", "Savings")], default="primary")
    balance = models.BigIntegerField(default=0)
    reserved = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(kind__in=["primary", "savings"]), name="account_valid_kind"),
            models.CheckConstraint(condition=models.Q(balance__gte=0), name="account_nonnegative"),
            models.CheckConstraint(
                condition=models.Q(reserved__gte=0, reserved__lte=models.F("balance")), name="account_reserve_valid"
            ),
        ]


class Payment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    world = models.ForeignKey(World, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="outgoing")
    target = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="incoming")
    amount = models.BigIntegerField()
    idempotency_key = models.CharField(max_length=80)
    body = models.JSONField()
    event = models.JSONField()
    assessment = models.JSONField()
    state = models.CharField(max_length=30, default="screening")
    created_at = models.DateTimeField()
    deadline = models.DateTimeField(null=True)
    not_before = models.DateTimeField(null=True)
    confirmed_at = models.DateTimeField(null=True)
    policy = models.JSONField(default=dict)
    refund_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="refunds")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor", "idempotency_key"], name="payment_actor_key"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_positive"),
            models.CheckConstraint(condition=~models.Q(source=models.F("target")), name="payment_different_accounts"),
        ]


class Ledger(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT)
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    delta = models.BigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["payment", "account"], name="ledger_once")]


class Journal(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT)
    kind = models.CharField(max_length=40)
    at = models.DateTimeField()
    payload = models.JSONField(default=dict)


class Case(models.Model):
    payment = models.OneToOneField(Payment, on_delete=models.PROTECT, related_name="analyst_case")
    analyst = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    conclusion = models.CharField(max_length=20, default="unreviewed")
    note = models.TextField(blank=True)
    revision = models.PositiveIntegerField(default=1)
    last_change_id = models.UUIDField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class AuditEntry(models.Model):
    world = models.ForeignKey(World, on_delete=models.PROTECT)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=40)
    at = models.DateTimeField(default=timezone.now)
    payload = models.JSONField(default=dict)


class LabPreset(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    config = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)


from bank.authorization_models import AuthorizationCredential, EnrollmentGrant, PaymentAuthorization  # noqa: E402, F401
from bank.credit_models import (  # noqa: E402, F401
    CreditCaseNote,
    CreditCashPosition,
    CreditCommand,
    CreditFacility,
    CreditInstruction,
    CreditJournal,
)
from bank.financial_models import FinancialEvent, FinancialSandboxRun  # noqa: E402, F401
from bank.lab_sandbox_models import LabSandboxRun  # noqa: E402, F401
