"""Local synthetic bank settings."""

import os

from bank.base_settings import *  # noqa: F403
from bank.local_secrets import validate_signing_key

SECRET_KEY = validate_signing_key(os.environ.get("SAFEFLOW_SECRET_KEY", ""))
