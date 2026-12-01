"""Explicit isolated prototype settings; requires its own database and port."""

import os

from bank.settings import *  # noqa: F403

AUTHORIZATION_DATABASE = os.environ.get("SAFEFLOW_AUTHORIZATION_DATABASE", "authorization_demo")
if not AUTHORIZATION_DATABASE.startswith("authorization_demo"):
    raise ValueError("isolated authorization demo database name required")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": AUTHORIZATION_DATABASE,
        "USER": "safeflow",
        "HOST": "127.0.0.1",
        "PORT": os.environ.get("SAFEFLOW_AUTHORIZATION_DB_PORT", "55506"),
        "TEST": {"NAME": "test_authorization_demo"},
    }
}
AUTHORIZATION_RP_ID = "localhost"
AUTHORIZATION_ORIGIN = "http://localhost:8806"
ROOT_URLCONF = "bank.authorization_demo_urls"
