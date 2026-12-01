import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.phase4.event_v2_run import (
    authorize_stage,
    capture_stage_outputs,
    digest,
    load_checkpoint,
    save_json,
    validate_output_location,
    verify_outputs,
)


class StageAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.protocol = {"maximum_fit_attempts": 6, "fit_schedule": [f"{r}-{f}" for f in range(3) for r in "AB"]}

    def test_fit_requires_passed_world_controls(self):
        with self.assertRaisesRegex(ValueError, "dependencies"):
            authorize_stage("fit-A-0", self.protocol, [], {"train-data": True, "controls": False})

    def test_failed_fit_still_consumes_attempt_and_cannot_repeat(self):
        with self.assertRaisesRegex(ValueError, "already_attempted"):
            authorize_stage(
                "fit-A-0",
                self.protocol,
                [{"stage": "fit-A-0", "status": "failed"}],
                {"train-data": True, "controls": True},
            )

    def test_audit_requires_frozen_selection(self):
        with self.assertRaisesRegex(ValueError, "dependencies"):
            authorize_stage("audit", self.protocol, [], {"controls": True})

    def test_unknown_stage_does_not_open_final(self):
        with self.assertRaisesRegex(ValueError, "unknown_stage"):
            authorize_stage("final", self.protocol, [], {})

    def test_training_after_pass_and_unused_attempt_is_allowed(self):
        self.assertTrue(authorize_stage("fit-A-0", self.protocol, [], {"train-data": True, "controls": True}))

    def test_budget_counts_failed_attempts_even_for_an_unused_fit_name(self):
        ledger = [{"stage": f"fit-old-{j}", "status": "failed"} for j in range(6)]
        with self.assertRaisesRegex(ValueError, "fit_budget_exhausted"):
            authorize_stage("fit-A-0", self.protocol, ledger, {"train-data": True, "controls": True})


class OutputIntegrityTests(unittest.TestCase):
    def test_failed_stage_partial_payload_cannot_change_on_resume(self):
        for status in ("failed", "incomplete"):
            with self.subTest(status=status), TemporaryDirectory() as directory:
                output = Path(directory)
                stage = output / "fit-A-0"
                stage.mkdir()
                payload = stage / "fit-start.json"
                save_json(payload, {"rows": 116000, "features": 27})
                ledger = [{"stage": stage.name, "status": status, "manifest_sha256": capture_stage_outputs(stage)}]
                self.assertEqual(verify_outputs(output, ledger), {stage.name: False})
                save_json(payload, {"rows": 1, "features": 27})
                with self.assertRaisesRegex(ValueError, "stage_output_mismatch"):
                    verify_outputs(output, ledger)

    def test_unrecorded_stage_payload_is_rejected(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            stage = output / "controls"
            stage.mkdir()
            ledger = [{"stage": stage.name, "status": "failed", "manifest_sha256": capture_stage_outputs(stage)}]
            save_json(stage / "replacement-result.json", {"status": "scoped_pass"})
            with self.assertRaisesRegex(ValueError, "stage_payload_set_mismatch"):
                verify_outputs(output, ledger)

    def test_failed_stage_resource_evidence_cannot_change_on_resume(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            report = output / "resources-controls.json"
            save_json(report, {"elapsed_seconds": 123})
            ledger = [{"stage": "controls", "status": "incomplete", "evidence_files": {report.name: digest(report)}}]
            save_json(report, {"elapsed_seconds": 1})
            with self.assertRaisesRegex(ValueError, "resource_evidence_mismatch"):
                verify_outputs(output, ledger)

    def test_checkpoint_coedit_cannot_reset_recorded_compute(self):
        with TemporaryDirectory() as directory:
            checkpoint = Path(directory) / "attempts.json"
            save_json(
                checkpoint,
                [
                    {
                        "stage": "development",
                        "status": "failed",
                        "elapsed_seconds": 100,
                        "registration_sha256": "registered",
                    }
                ],
            )
            anchor = digest(checkpoint)
            save_json(checkpoint, [])
            with self.assertRaisesRegex(ValueError, "checkpoint_anchor_mismatch"):
                load_checkpoint(checkpoint, anchor, "registered")

    def test_copied_registration_cannot_reset_budget_in_second_directory(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "registered_output_location"):
                validate_output_location(Path(directory) / "copied", {"output": str(Path(directory) / "registered")})

    def test_data_change_is_rejected_even_when_manifest_is_unchanged(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            stage = output / "controls"
            stage.mkdir()
            data = stage / "result.json"
            save_json(data, {"status": "scoped_pass"})
            manifest = stage / "manifest.json"
            save_json(manifest, {"files": {"result.json": digest(data)}})
            ledger = [{"stage": "controls", "status": "succeeded", "manifest_sha256": digest(manifest)}]
            self.assertEqual(verify_outputs(output, ledger), {"controls": True})
            save_json(data, {"status": "invalid"})
            with self.assertRaisesRegex(ValueError, "stage_output_mismatch"):
                verify_outputs(output, ledger)
            save_json(manifest, {"files": {"result.json": digest(data)}})
            with self.assertRaisesRegex(ValueError, "stage_manifest_mismatch"):
                verify_outputs(output, ledger)

    def test_interrupted_attempt_does_not_silently_release_dependencies(self):
        with self.assertRaisesRegex(ValueError, "unresolved_attempt"):
            verify_outputs(Path("."), [{"stage": "fit-A-0", "status": "running"}])


if __name__ == "__main__":
    unittest.main()
