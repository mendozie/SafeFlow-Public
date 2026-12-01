"""Start the synthetic banking demo on the loopback interface."""

import argparse
import getpass
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "serve", "worker", "check"))
    action = parser.parse_args().action
    env = dict(os.environ, DJANGO_SETTINGS_MODULE="bank.settings")
    env.setdefault("SAFEFLOW_DATABASE", "safeflow_demo")
    if not env["SAFEFLOW_DATABASE"].startswith("safeflow_"):
        parser.error("Use a dedicated database with a safeflow_ prefix.")

    if "SAFEFLOW_SECRET_KEY" not in env:
        key_file = ROOT / ".local" / "demo-secret"
        if action == "init":
            key_file.parent.mkdir(mode=0o700, exist_ok=True)
            try:
                fd = os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "w", encoding="ascii") as output:
                    output.write(secrets.token_urlsafe(64))
        if not key_file.is_file():
            parser.error("Initialize this checkout first with python -m bank.demo init.")
        env["SAFEFLOW_SECRET_KEY"] = key_file.read_text(encoding="ascii").strip()

    def run(*args):
        subprocess.run([sys.executable, "-m", *args], cwd=ROOT, env=env, check=True)

    if action == "init":
        run("django", "migrate", "--noinput")
        if not env.get("SAFEFLOW_SEED_PASSWORD") and not any(k.startswith("SAFEFLOW_SEED_PASSWORD_") for k in env):
            env["SAFEFLOW_SEED_PASSWORD"] = getpass.getpass("Password for the synthetic demo users: ")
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
