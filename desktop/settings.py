"""Django settings for the launcher-owned loopback origin."""

import os
from pathlib import Path

from bank.settings import *  # noqa: F403

ALLOWED_HOSTS = ["127.0.0.1"]
CSRF_TRUSTED_ORIGINS = []
CSRF_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_NAME = "safeflow_desktop_session"
SAFEFLOW_EXPLANATION_DIR = Path(os.environ["SAFEFLOW_DESKTOP_DATA"]) / "explanations"
