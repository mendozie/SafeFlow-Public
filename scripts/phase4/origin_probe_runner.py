"""Run existing guarded probe cases with the current browser session contract."""

import sys
from contextlib import ExitStack
from unittest.mock import patch

from bank.origin_test_client import OriginAPIClient
from scripts.phase4.bank_probe_runner import BankProbeRunner


class OriginProbeRunner(BankProbeRunner):
    def run_suite(self, suite, **kwargs):
        # The registered probe sources stay byte-identical to their archived measurements.
        with ExitStack() as patches:
            for name in ("bank.test_login_context", "bank.test_ato_manual_contract"):
                module = sys.modules.get(name)
                if module is not None and hasattr(module, "APIClient"):
                    patches.enter_context(patch.object(module, "APIClient", OriginAPIClient))
            return super().run_suite(suite, **kwargs)
