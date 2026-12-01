"""Explicit RR-B source-qualification database; no product settings mutation."""

import os

from bank.settings import *  # noqa: F403

if os.environ.get("SAFEFLOW_RR_B_QUALIFICATION") != "1":
    raise ValueError("explicit_receiver_qualification_opt_in_required")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "rr_receiver_information",
        "USER": "safeflow",
        "HOST": "127.0.0.1",
        "PORT": "55526",
        "TEST": {"NAME": "test_rr_receiver_information"},
        "OPTIONS": {"connect_timeout": 5},
    }
}
