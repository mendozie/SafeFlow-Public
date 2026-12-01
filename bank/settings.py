"""Local synthetic bank settings."""

import os

from django.core.exceptions import ImproperlyConfigured

from bank.base_settings import *  # noqa: F403

SECRET_KEY = os.environ.get("SAFEFLOW_SECRET_KEY", "")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("Set a random SAFEFLOW_SECRET_KEY of at least 50 characters or use python -m bank.demo.")
