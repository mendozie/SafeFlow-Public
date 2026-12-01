import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import psutil

from scripts.phase4.event_v2_run import digest, save_json
from scripts.phase4.event_v2_worker import generate


@unittest.skipUnless(sys.platform == "win32", "Windows venv launcher regression")
class NativeSupervisorTests(unittest.TestCase):
    def run_probe(self, supervisor_pid, creation_time=None):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            save_json(output / "registration.json", {})
            save_json(output / "protocol.json", {})
            save_json(
                output / "attempts.json",
                [
                    dict(
                        stage="development",
                        status="running",
                        supervisor_pid=supervisor_pid,
                        supervisor_create_time=psutil.Process().create_time()
                        if creation_time is None
                        else creation_time,
                        registration_sha256=digest(output / "registration.json"),
                    )
                ],
            )
            program = """
import json, os, psutil
from unittest.mock import patch
from scripts.phase4.event_v2_worker import main
print(json.dumps(dict(pid=os.getpid(), parent=os.getppid(), ancestors=[p.pid for p in psutil.Process().parents()])), flush=True)
with patch('scripts.phase4.event_v2_worker.validate_registration'), patch('scripts.phase4.event_v2_worker.development', return_value=True), patch('scripts.phase4.event_v2_worker.finish_stage'):
    raise SystemExit(main())
"""
            return subprocess.run(
                [sys.executable, "-B", "-c", program, "--output", str(output), "--stage", "development"],
                cwd=Path(__file__).resolve().parents[2],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

    def test_registered_supervisor_can_have_venv_launcher_between_it_and_worker(self):
        result = self.run_probe(os.getpid())
        identity = json.loads(result.stdout.splitlines()[0])
        self.assertIn(os.getpid(), identity["ancestors"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unrelated_process_cannot_authorize_worker(self):
        result = self.run_probe(-1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registered_supervisor_ancestor_required", result.stderr)

    def test_pid_with_wrong_creation_time_cannot_authorize_worker(self):
        result = self.run_probe(os.getpid(), psutil.Process().create_time() - 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registered_supervisor_ancestor_required", result.stderr)


class GeneratedContractTests(unittest.TestCase):
    def setUp(self):
        self.protocol = {"owners_per_group": 1, "rows_per_group": 20, "seeds": {"development": [1]}}
        self.arrays = {
            "X": np.zeros((20, 27)),
            "X_prefix179": np.zeros((20, 179)),
            "instruction": np.array([f"p-{j}" for j in range(20)]),
        }

    def generate_fake(self):
        with patch("scripts.phase4.event_world_v2.world_v2", return_value=(self.arrays, {})):
            return generate(self.protocol, "development", 0, 0.05, "primary")

    def test_aggregate_mismatch_rejects_generated_group(self):
        self.arrays["X_prefix179"][1, 2] = 5
        with self.assertRaisesRegex(ValueError, "aggregate_prefix_parity_failed"):
            self.generate_fake()

    def test_duplicate_instruction_rejects_group(self):
        self.arrays["instruction"][1] = self.arrays["instruction"][0]
        with self.assertRaisesRegex(ValueError, "identity_collision"):
            self.generate_fake()

    def test_object_payload_cannot_be_persisted_as_pickle(self):
        self.arrays["private"] = np.array([{} for _ in range(20)], dtype=object)
        with self.assertRaisesRegex(ValueError, "unsafe_or_misaligned"):
            self.generate_fake()

    def test_matching_missing_values_are_permitted(self):
        self.arrays["X"][0, 1] = self.arrays["X_prefix179"][0, 1] = np.nan
        self.assertIs(self.generate_fake()[0], self.arrays)


if __name__ == "__main__":
    unittest.main()
