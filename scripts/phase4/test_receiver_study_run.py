"""Small technical runner fixtures; no study seeds, rows, inference or fits."""

import os
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

from scripts.phase4.event_v2_run import digest, read_json, save_json
from scripts.phase4.issue9_supervisor import check_preflight
from scripts.phase4.receiver_study_run import (
    DEPENDENCIES,
    STAGES,
    authorize_stage,
    execute_stage,
    validate_protocol,
    validate_registered_run,
    worker_lock,
)
from scripts.phase4.receiver_study_worker import dispatch_stage, run_worker


def fixture_protocol():
    return {
        "version": "receiver-source-study.v1",
        "fit_budget": 0,
        "final_allowed": False,
        "activation_allowed": False,
        "stages": list(STAGES),
        "stage_dependencies": DEPENDENCIES,
        "resources": {
            "logical_cpu_affinity": 4,
            "numerical_library_threads": 1,
            "sampled_total_rss_bytes": 5 * 1024**3,
            "windows_job_commit_bytes": 6 * 1024**3,
            "minimum_free_ram_before_start_bytes": 2 * 1024**3,
            "minimum_free_disk_before_start_bytes": 20 * 1024**3,
            "maximum_new_output_bytes": 512 * 1024**2,
            "sampling_interval_seconds": 0.25,
            "per_fit_wall_seconds": 1800,
            "total_wall_seconds": 1800,
            "max_simultaneous_fit_workers": 1,
        },
    }


class ProtocolTests(unittest.TestCase):
    def test_start_with_three_gib_keeps_lower_reserve_and_kernel_caps(self):
        limits = validate_protocol(fixture_protocol())
        self.assertEqual(limits.sampled_total_rss_bytes, 5 * 1024**3)
        self.assertEqual(limits.windows_job_commit_bytes, 6 * 1024**3)
        with tempfile.TemporaryDirectory() as temporary:
            with patch(
                "scripts.phase4.issue9_supervisor.shutil.disk_usage", return_value=SimpleNamespace(free=21 * 1024**3)
            ):
                with patch(
                    "scripts.phase4.issue9_supervisor.psutil.virtual_memory",
                    return_value=SimpleNamespace(available=3 * 1024**3),
                ):
                    check_preflight(Path(temporary), limits)
                with patch(
                    "scripts.phase4.issue9_supervisor.psutil.virtual_memory",
                    return_value=SimpleNamespace(available=2 * 1024**3 - 1),
                ):
                    with self.assertRaisesRegex(ValueError, "free_ram_below_minimum"):
                        check_preflight(Path(temporary), limits)

    def test_fit_final_and_activation_stay_closed_before_resources_are_used(self):
        for field, value in (
            ("fit_budget", 1),
            ("fit_budget", False),
            ("final_allowed", True),
            ("activation_allowed", True),
        ):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "zero_fit_closed"):
                validate_protocol(fixture_protocol() | {field: value})

    def test_order_retry_and_all_attempt_budget(self):
        for stage, ledger, completed, reason in (
            ("sources", [], {}, "dependencies_not_satisfied"),
            ("development", [{"stage": "development", "elapsed_seconds": 3}], {}, "already_attempted"),
            (
                "sources",
                [{"stage": "development", "elapsed_seconds": 1800}],
                {"development": True},
                "total_compute_exhausted",
            ),
            ("fit-A", [], {}, "unknown_stage"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                authorize_stage(stage, fixture_protocol(), ledger, completed)
        self.assertTrue(
            authorize_stage(
                "sources", fixture_protocol(), [{"stage": "development", "elapsed_seconds": 12}], {"development": True}
            )
        )

    def test_nonfinite_and_boolean_sampling_cannot_disable_supervision(self):
        for value in (float("nan"), float("inf"), True, 1801.0):
            protocol = fixture_protocol()
            protocol["resources"]["sampling_interval_seconds"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_protocol(protocol)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2] / ".local")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.output = self.root / "output"
        self.output.mkdir()
        (self.root / "fixture.py").write_text("# Technical receipt fixture only\n", encoding="utf-8")
        save_json(self.output / "protocol.json", fixture_protocol())
        save_json(
            self.output / "local-config.json",
            {
                "output": str(self.output),
                "python": sys.executable,
                "temporary": str(self.output / "tmp"),
                "historical_archives": [str(self.root / "historical")],
            },
        )
        save_json(
            self.output / "registration.json",
            {
                "protocol_sha256": digest(self.output / "protocol.json"),
                "local_config_sha256": digest(self.output / "local-config.json"),
                "sources": {"fixture.py": digest(self.root / "fixture.py")},
                "runtime_versions": {"python": platform.python_version()},
            },
        )
        save_json(self.output / "attempts.json", [])
        self.registration_sha = digest(self.output / "registration.json")
        self.checkpoint_sha = digest(self.output / "attempts.json")

    def run_stage(self, stage="development"):
        return execute_stage(self.output, stage, self.registration_sha, self.checkpoint_sha, root=self.root)

    def repin_config(self, **changes):
        config = read_json(self.output / "local-config.json") | changes
        save_json(self.output / "local-config.json", config)
        registration = read_json(self.output / "registration.json")
        registration["local_config_sha256"] = digest(self.output / "local-config.json")
        save_json(self.output / "registration.json", registration)
        self.registration_sha = digest(self.output / "registration.json")

    def success_fixture(self, output, command, **kwargs):
        attempt = read_json(output / "attempts.json")[-1]
        self.assertEqual(attempt["status"], "running")
        self.assertEqual(attempt["supervisor_pid"], os.getpid())
        self.assertFalse(kwargs["is_fit"])
        self.assertEqual(command[-1], digest(output / "attempts.json"))
        self.assertIn(self.registration_sha, command)
        save_json(output / kwargs["stage"] / "fixture.json", {"status": "passed", "literal": 7})
        report = {"status": "succeeded", "elapsed_seconds": 2.0, "reason": None}
        save_json(output / f"resources-{kwargs['stage']}.json", report)
        return report

    def test_success_pins_payload_and_forbids_retry_and_prior_tamper(self):
        with (
            patch("scripts.phase4.receiver_study_run.check_preflight"),
            patch("scripts.phase4.receiver_study_run.supervise_stage", side_effect=self.success_fixture),
        ):
            self.assertEqual(self.run_stage(), 0)
            self.checkpoint_sha = digest(self.output / "attempts.json")
            ledger = read_json(self.output / "attempts.json")
            self.assertEqual(ledger[0]["elapsed_seconds"], 2.0)
            with self.assertRaisesRegex(ValueError, "already_attempted"):
                self.run_stage()
            save_json(self.output / "development" / "fixture.json", {"literal": 8})
            with self.assertRaisesRegex(ValueError, "stage_output_mismatch"):
                self.run_stage("sources")
        self.assertEqual(len(read_json(self.output / "attempts.json")), 1)

    def test_protocol_source_config_and_runtime_tamper_rejected(self):
        cases = (
            ("protocol.json", "protocol hash mismatch"),
            ("local-config.json", "local_config_mismatch"),
            ("fixture.py", "source hash mismatch"),
        )
        for name, reason in cases:
            path = self.root / name if name == "fixture.py" else self.output / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                self.run_stage()
            path.write_bytes(original)
        registration = read_json(self.output / "registration.json")
        registration["runtime_versions"]["python"] = "0.0.0"
        save_json(self.output / "registration.json", registration)
        with self.assertRaisesRegex(ValueError, "registered_runtime_versions_required"):
            validate_registered_run(self.output, digest(self.output / "registration.json"), root=self.root)

    def test_pinned_config_still_requires_interpreter_output_temp_and_history_boundaries(self):
        for changes, reason in (
            ({"python": str(self.root / "another-python.exe")}, "registered_interpreter_required"),
            ({"output": str(self.root / "other-output")}, "registered_output_location_required"),
            ({"temporary": str(self.root / "tmp")}, "registered_temporary_location_required"),
            ({"historical_archives": [str(self.output / "historical")]}, "overlaps historical archive"),
        ):
            with self.subTest(changes=changes):
                original = read_json(self.output / "local-config.json")
                self.repin_config(**changes)
                with self.assertRaisesRegex(ValueError, reason):
                    self.run_stage()
                self.repin_config(**original)
        self.assertEqual(read_json(self.output / "attempts.json"), [])

    def test_os_lock_rejects_second_owner(self):
        with worker_lock(self.output), self.assertRaises(OSError):
            self.run_stage()
        self.assertEqual(read_json(self.output / "attempts.json"), [])

    def test_nonfinite_supervisor_report_is_failed_and_reloadable(self):
        with (
            patch("scripts.phase4.receiver_study_run.check_preflight"),
            patch(
                "scripts.phase4.receiver_study_run.supervise_stage",
                return_value={"status": "succeeded", "elapsed_seconds": float("nan")},
            ),
        ):
            self.assertEqual(self.run_stage(), 1)
        ledger = read_json(self.output / "attempts.json")
        self.assertEqual(ledger[0]["status"], "failed")
        self.assertIn("nonfinite", ledger[0]["reason"])
        self.checkpoint_sha = digest(self.output / "attempts.json")
        with self.assertRaisesRegex(ValueError, "already_attempted"):
            self.run_stage()

    def test_post_launch_source_mutation_fails_without_retry(self):
        def mutate(*args, **kwargs):
            report = self.success_fixture(*args, **kwargs)
            (self.root / "fixture.py").write_text("# Changed during technical launch\n", encoding="utf-8")
            return report

        with (
            patch("scripts.phase4.receiver_study_run.check_preflight"),
            patch("scripts.phase4.receiver_study_run.supervise_stage", side_effect=mutate),
        ):
            self.assertEqual(self.run_stage(), 1)
        self.assertIn("source hash mismatch", read_json(self.output / "attempts.json")[0]["reason"])

    def test_manifest_failure_preserves_payload_and_saves_failed_checkpoint(self):
        with (
            patch("scripts.phase4.receiver_study_run.check_preflight"),
            patch("scripts.phase4.receiver_study_run.supervise_stage", side_effect=self.success_fixture),
            patch(
                "scripts.phase4.receiver_study_run.capture_stage_outputs",
                side_effect=ValueError("stage_output_outside_directory"),
            ),
        ):
            self.assertEqual(self.run_stage(), 1)
        attempt = read_json(self.output / "attempts.json")[0]
        self.assertEqual(attempt["status"], "failed")
        self.assertIn("stage_output_outside_directory", attempt["reason"])
        self.assertEqual(read_json(self.output / "development" / "fixture.json"), {"status": "passed", "literal": 7})
        terminal = self.output / "runner-terminal-development.json"
        self.assertEqual(attempt["evidence_files"][terminal.name], digest(terminal))
        self.assertEqual(read_json(terminal)["status"], "failed")

    def test_worker_failed_controls_result_never_counts_as_passed(self):
        target = self.output / "controls"
        target.mkdir()
        for result in (None, True, {"status": "failed"}, {"status": "scoped_pass"}):
            module = SimpleNamespace(controls_stage=lambda *_: result)
            with (
                self.subTest(result=result),
                patch("scripts.phase4.receiver_study_worker.importlib.import_module", return_value=module),
                self.assertRaisesRegex(ValueError, "stage_result_passed_required"),
            ):
                dispatch_stage(self.output, "controls", fixture_protocol())
        module = SimpleNamespace(controls_stage=lambda *_: {"status": "passed", "literal": 11})
        with patch("scripts.phase4.receiver_study_worker.importlib.import_module", return_value=module):
            self.assertEqual(dispatch_stage(self.output, "controls", fixture_protocol()), 0)
        self.assertEqual(read_json(target / "worker-result.json"), {"status": "passed", "literal": 11})

    def test_registration_and_checkpoint_tamper_rejected_before_any_attempt(self):
        for anchor in ("registration", "checkpoint"):
            with self.subTest(anchor=anchor):
                good = getattr(self, anchor + "_sha")
                setattr(self, anchor + "_sha", "0" * 64)
                with self.assertRaisesRegex(ValueError, anchor + "_anchor_mismatch"):
                    self.run_stage()
                setattr(self, anchor + "_sha", good)
                self.assertEqual(read_json(self.output / "attempts.json"), [])

    def test_supervisor_exception_consumes_attempt_with_terminal_evidence(self):
        with (
            patch(
                "scripts.phase4.receiver_study_run.validate_registered_run",
                return_value=(fixture_protocol(), {}, validate_protocol(fixture_protocol())),
                create=True,
            ),
            patch("scripts.phase4.receiver_study_run.check_preflight", create=True),
            patch(
                "scripts.phase4.receiver_study_run.supervise_stage",
                side_effect=RuntimeError("fixture launch refused"),
                create=True,
            ),
        ):
            self.assertEqual(self.run_stage(), 1)
        ledger = read_json(self.output / "attempts.json")
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["status"], "failed")
        self.assertIn("fixture launch refused", ledger[0]["reason"])
        self.assertTrue(ledger[0]["evidence_files"])
        self.assertTrue(ledger[0]["manifest_sha256"])
        self.assertGreaterEqual(ledger[0]["elapsed_seconds"], 0)

    def test_worker_direct_launch_rejected_before_scientific_import(self):
        save_json(
            self.output / "attempts.json",
            [
                {
                    "stage": "development",
                    "status": "running",
                    "elapsed_seconds": 0,
                    "registration_sha256": self.registration_sha,
                    "supervisor_pid": -1,
                    "supervisor_create_time": 0,
                }
            ],
        )
        with self.assertRaisesRegex(ValueError, "registered_supervisor_ancestor_required"):
            run_worker(self.output, "development", self.registration_sha, digest(self.output / "attempts.json"))

    def test_native_child_accepts_registered_live_ancestor_before_dispatch(self):
        save_json(
            self.output / "attempts.json",
            [
                {
                    "stage": "development",
                    "status": "running",
                    "elapsed_seconds": 0,
                    "registration_sha256": self.registration_sha,
                    "supervisor_pid": os.getpid(),
                    "supervisor_create_time": psutil.Process().create_time(),
                }
            ],
        )
        # Only the science/environment seams are replaced; actual checkpoint and live ancestor checks run.
        harness = "\n".join(
            [
                "import sys",
                "from unittest.mock import patch",
                "from scripts.phase4.test_receiver_study_run import fixture_protocol",
                "from scripts.phase4.receiver_study_worker import run_worker",
                "with patch('scripts.phase4.receiver_study_worker.validate_registered_run', return_value=(fixture_protocol(), {}, None)), patch('scripts.phase4.receiver_study_worker.dispatch_stage', return_value=0) as dispatch:",
                "    assert run_worker(sys.argv[1], 'development', sys.argv[2], sys.argv[3]) == 0",
                "    assert dispatch.call_count == 1",
                "print('owned technical worker accepted')",
            ]
        )
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                harness,
                str(self.output),
                self.registration_sha,
                digest(self.output / "attempts.json"),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=Path(__file__).resolve().parents[2],
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "owned technical worker accepted")

    def test_checkpoint_nonfinite_and_preflight_failure_preserve_no_attempt(self):
        path = self.output / "attempts.json"
        path.write_text(
            '[{"stage":"development","status":"running","elapsed_seconds":NaN,"registration_sha256":"'
            + self.registration_sha
            + '"}]',
            encoding="utf-8",
        )
        self.checkpoint_sha = digest(path)
        with self.assertRaisesRegex(ValueError, "invalid_checkpoint_schema"):
            self.run_stage()
        save_json(path, [])
        self.checkpoint_sha = digest(path)
        with (
            patch(
                "scripts.phase4.receiver_study_run.check_preflight", side_effect=ValueError("free_ram_below_minimum")
            ),
            self.assertRaisesRegex(ValueError, "free_ram"),
        ):
            self.run_stage()
        self.assertEqual(read_json(path), [])
        self.assertFalse((self.output / "development").exists())


if __name__ == "__main__":
    unittest.main()
