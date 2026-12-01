import os
import subprocess
import sys


def test_research_settings_refuse_a_missing_private_signing_key():
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("SAFEFLOW_SECRET_KEY", "SAFEFLOW_PIC01_SECRET_KEY")
    }
    environment["SAFEFLOW_PIC01_RESEARCH"] = "1"
    result = subprocess.run(
        [sys.executable, "-c", "import bank.pic01_settings"], env=environment, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "private_pic01_secret_key_required" in result.stderr
