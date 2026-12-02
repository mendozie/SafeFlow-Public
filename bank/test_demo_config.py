import hashlib
import os
import secrets
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured

from bank import demo, local_secrets


class DemoSettingsTests(unittest.TestCase):
    def test_upgraded_cli_ignores_the_checkout_key_and_reuses_the_private_key(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            checkout = home / "checkout"
            legacy = checkout / ".local" / "demo-secret"
            legacy.parent.mkdir(parents=True)
            previous = secrets.token_urlsafe(64)
            legacy.write_text(previous, encoding="ascii")
            fingerprints = []

            def observe_child(*args, env, **kwargs):
                fingerprints.append(hashlib.sha256(env["SAFEFLOW_SECRET_KEY"].encode()).hexdigest())

            with (
                patch.object(demo, "ROOT", checkout),
                patch.dict(os.environ, LOCALAPPDATA=str(home), XDG_DATA_HOME=str(home)),
                patch.object(demo, "subprocess") as launcher,
            ):
                launcher.run.side_effect = observe_child
                os.environ.pop("SAFEFLOW_SECRET_KEY", None)
                for action in ("serve", "worker"):
                    with patch.object(sys, "argv", ["bank.demo", action]):
                        demo.main()
            self.assertEqual(len(fingerprints), 2)
            self.assertEqual(fingerprints[0], fingerprints[1])
            self.assertNotEqual(fingerprints[0], hashlib.sha256(previous.encode()).hexdigest())
            self.assertTrue(legacy.read_text(encoding="ascii") == previous)

    def test_source_launcher_refuses_an_explicit_retired_key_before_starting_a_child(self):
        retired = secrets.token_urlsafe(64)
        digest = hashlib.sha256(retired.encode()).hexdigest()
        with (
            patch.dict(os.environ, SAFEFLOW_SECRET_KEY=retired),
            patch.object(local_secrets, "RETIRED_KEY_SHA256", digest),
            patch.object(sys, "argv", ["bank.demo", "serve"]),
            patch.object(demo, "subprocess") as launcher,
            self.assertRaisesRegex(ImproperlyConfigured, "retired signing key"),
        ):
            demo.main()
        launcher.run.assert_not_called()

    def test_direct_django_rejects_an_explicit_short_key(self):
        with patch.dict(os.environ, SAFEFLOW_SECRET_KEY="x" * 49):
            result = subprocess.run([sys.executable, "-c", "import bank.settings"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("50 characters", result.stderr)

    def test_isolated_pic01_starts_with_its_own_signing_key(self):
        env = dict(os.environ, SAFEFLOW_PIC01_RESEARCH="1", SAFEFLOW_PIC01_SECRET_KEY="p" * 48)
        env.pop("SAFEFLOW_SECRET_KEY", None)
        result = subprocess.run(
            [sys.executable, "-c", "import bank.pic01_settings as s; assert len(s.SECRET_KEY) == 48"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_explicit_secret_required_when_starting_django_directly(self):
        env = os.environ.copy()
        env.pop("SAFEFLOW_SECRET_KEY", None)
        p = subprocess.run([sys.executable, "-c", "import bank.settings"], env=env, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("SAFEFLOW_SECRET_KEY", p.stderr)

    def test_custom_local_postgres_port_and_user(self):
        env = dict(os.environ, SAFEFLOW_SECRET_KEY="x" * 50, PGPORT="55439", PGUSER="demo_owner")
        p = subprocess.run(
            [
                sys.executable,
                "-c",
                "from bank.settings import DATABASES; "
                "db = DATABASES['default']; print(db['HOST'], db['PORT'], db['USER'])",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(p.stdout.strip(), "127.0.0.1 55439 demo_owner")
