"""Persistent attempt windows shared by all processes of the local bank."""

from datetime import timedelta
from math import ceil

from django.db import models, transaction
from django.http import JsonResponse
from django.utils import timezone


class AuthAttemptWindow(models.Model):
    endpoint = models.CharField(max_length=16, primary_key=True)
    expires_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveIntegerField(default=0)


@transaction.atomic
def limit_auth_attempts(endpoint, limit, seconds):
    # Each endpoint has one window across all users, sessions and server processes of this local bank.
    window, created = AuthAttemptWindow.objects.select_for_update().get_or_create(endpoint=endpoint)
    now = timezone.now()
    if created or window.expires_at <= now:
        window.expires_at = now + timedelta(seconds=seconds)
        window.attempts = 0
    if window.attempts >= limit:
        retry = ceil((window.expires_at - now).total_seconds())
        return JsonResponse(
            {"error": "too_many_attempts", "detail": f"Слишком много попыток. Попробуйте снова через {retry} с."},
            status=429,
            headers={"Retry-After": str(retry)},
        )
    window.attempts += 1
    window.save(update_fields=["expires_at", "attempts"])
