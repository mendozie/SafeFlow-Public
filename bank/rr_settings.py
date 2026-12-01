"""RR01 opt-in qualification settings confined to its own PostgreSQL database."""

import os
import re

from bank.settings import *  # noqa: F403

RR01_DATABASE = os.environ.get("SAFEFLOW_RR01_DATABASE", "rr01_risk_checks")
if not re.fullmatch(r"rr01_[a-z0-9_]+", RR01_DATABASE):
    raise ValueError("RR01 requires an isolated rr01_ database")
if os.environ.get("SAFEFLOW_RR01_DB_PORT", "55516") != "55516":
    raise ValueError("RR01 requires its own PostgreSQL port 55516")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": RR01_DATABASE,
        "USER": "safeflow",
        "HOST": "127.0.0.1",
        "PORT": "55516",
        "OPTIONS": {"connect_timeout": 5},
        "TEST": {"NAME": "rr01_test_risk_checks"},
    }
}
SAFEFLOW_RR01_ENABLED = True
AUTHORIZATION_RP_ID = "localhost"
AUTHORIZATION_ORIGIN = "http://localhost:8816"
ROOT_URLCONF = "bank.authorization_demo_urls"
