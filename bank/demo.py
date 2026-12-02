"""Start the synthetic banking demo on the loopback interface."""

import argparse
import getpass
import os
import subprocess
import sys
from pathlib import Path

from bank.local_secrets import installation_key

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "serve", "worker", "check"))
    action = parser.parse_args().action
    env = dict(os.environ, DJANGO_SETTINGS_MODULE="bank.settings")
    env.setdefault("SAFEFLOW_DATABASE", "safeflow_demo")
    if not env["SAFEFLOW_DATABASE"].startswith("safeflow_"):
        parser.error("Use a dedicated database with a safeflow_ prefix.")

    env["SAFEFLOW_SECRET_KEY"] = installation_key()

    def run(*args):
        subprocess.run([sys.executable, "-m", *args], cwd=ROOT, env=env, check=True)

    if action == "init":
        run("django", "migrate", "--noinput")
        if not any(
            env.get(key)
            for key in ("SAFEFLOW_SEED_PASSWORD", "SAFEFLOW_SEED_PASSWORD_DEMO", "SAFEFLOW_LEGACY_SEED_PASSWORD")
        ):
            env["SAFEFLOW_SEED_PASSWORD"] = getpass.getpass(
                "New demo password, or old shared password for an existing bank: "
            )
        run("django", "seed_demo")
    elif action == "serve":
        run("django", "runserver", "127.0.0.1:8000", "--noreload")
    elif action == "worker":
        run("bank.worker")
    else:
        test_name = env.get("SAFEFLOW_TEST_DATABASE") or "test_" + env["SAFEFLOW_DATABASE"]
        if not test_name.startswith("test_safeflow_"):
            parser.error("Use a disposable test database with a test_safeflow_ prefix.")
        run("django", "test", "bank")
        run("pytest", "-q", "bank/test_detector.py")
        run("django", "makemigrations", "--check", "--dry-run")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
