import os
import subprocess
import sys
import unittest


class DemoSettingsTests(unittest.TestCase):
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
