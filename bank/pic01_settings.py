"""Opt-in, isolated PIC research database; never a product activation."""

import os

from bank.base_settings import *  # noqa: F403

if os.environ.get("SAFEFLOW_PIC01_RESEARCH") != "1":
    raise ValueError("explicit_pic01_research_opt_in_required")

SECRET_KEY = os.environ.get("SAFEFLOW_PIC01_SECRET_KEY", "")
if len(SECRET_KEY) < 40 or SECRET_KEY == "local-synthetic-development-only":
    raise ValueError("private_pic01_secret_key_required")

PIC01_DATABASE = os.environ.get("SAFEFLOW_PIC01_DATABASE", "pic01_research")
if not PIC01_DATABASE.startswith("pic01_"):
    raise ValueError("isolated_pic01_database_required")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": PIC01_DATABASE,
        "USER": "safeflow",
        "HOST": "127.0.0.1",
        "PORT": os.environ.get("SAFEFLOW_PIC01_DB_PORT", "55582"),
        "TEST": {"NAME": "test_" + PIC01_DATABASE},
        "OPTIONS": {"connect_timeout": 3},
    }
}
ROOT_URLCONF = "bank.pic01_urls"
CSRF_TRUSTED_ORIGINS = ["http://127.0.0.1:8832", "http://localhost:8832"]
