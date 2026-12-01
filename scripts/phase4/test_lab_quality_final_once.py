"""Synthetic checks for the reserved one-time final boundary."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from scripts.phase4.lab_quality_final_once import (
    REQUIRED_STRESS,
    _candidate_gate,
    check_development_controls,
    cycle10_expected_stages,
    overlay_protocol,
    persist_and_guard_ranker_raw,
    register_final,
    reserve_once,
    reserved_specs,
    score_candidate,
    validate_cycle10_supervision,
    validate_resource_report,
    whole_case_final_split,
)


class WholeCaseFinalSplitTest(unittest.TestCase):
    def test_history_guard_and_crossing_case_are_not_scored(self):
        events = [SimpleNamespace(event_id=f"e{seq}", event_seq=seq) for seq in range(1, 9)]
        groups = ["a", "a", "b", "c", "c", "d", "d", "d"]
        dataset = SimpleNamespace(
            events=events, event_case_ids={event.event_id: case for event, case in zip(events, groups, strict=True)}
        )
        result = whole_case_final_split(
            dataset,
            history_rows=2,
            guard_rows=2,
            minimum_scored_rows=3,
            expected_rows=8,
        )
        self.assertEqual(result["parts"]["test"], ["e6", "e7", "e8"])
        self.assertEqual([row["event_id"] for row in result["excluded"]], ["e1", "e2", "e3", "e4", "e5"])
        self.assertEqual(result["first_scored_event_seq_exclusive"], 4)
        self.assertTrue(result["whole_case"])
        with self.assertRaisesRegex(ValueError, "minimum"):
            whole_case_final_split(dataset, history_rows=2, guard_rows=2, minimum_scored_rows=4, expected_rows=8)


class ReservedWorldTest(unittest.TestCase):
    def test_all_ten_specs_and_world_overlay_are_fixed(self):
        from scripts.phase4.lab_quality_cycle5 import PROTOCOL, read_json

        protocol = read_json(PROTOCOL)
        specs = reserved_specs(protocol, {"generator_version": "generator.v5", "n": 30000})
        self.assertEqual(len(specs), 10)
        self.assertEqual({spec["seed"] for spec in specs}, {125001, 125002, 125003, 125004, 125005})
        self.assertEqual({spec["prevalence"] for spec in specs}, {"0.01", "0.05"})
        self.assertTrue(all(spec["generator"]["n"] == 42000 for spec in specs))
        stronger = next(spec for spec in specs if spec["world"] == "stronger_attacker" and spec["prevalence"] == "0.01")
        self.assertEqual(stronger["generator"]["attacker_resource_budget"], 2)
        runtime = overlay_protocol(protocol, stronger["overlay"])
        self.assertEqual(runtime["mixed_use"]["primary_seed"], 6203)
        self.assertEqual(runtime["transaction_confirmation"]["seed"], 6303)
        self.assertEqual(runtime["transaction_confirmation"]["attacker_key_possession_per_source"], 0.6)
        self.assertEqual(runtime["receiver_telemetry"]["seed"], 6403)
        self.assertEqual(runtime["receiver_telemetry"]["manager_rotation_fraction"], 0.25)
        self.assertEqual(runtime["receiver_telemetry"]["manager_rotation_seed"], 0)
        self.assertEqual(runtime["receiver_telemetry"]["minimum_report_delay_hours"], 24)
        self.assertEqual(runtime["receiver_telemetry"]["maximum_report_delay_hours"], 168)


class DevelopmentGateTest(unittest.TestCase):
    def test_one_failed_required_group_closes_final_even_if_nominal_passes(self):

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "controls.npz"
            values = {}
            for kind in ("nominal", *REQUIRED_STRESS):
                groups = ("g1", "g2") if kind == "single_use_recipients" else ("g1", "g2", "g3", "g4", "g5", "g6")
                scores, labels, truth, names, ids = [], [], [], [], []
                for group in groups:
                    scores.extend([0.9, 0.1, 0.1])
                    labels.extend([1, 0, 0])
                    truth.extend([1, 0, 0])
                    names.extend([group] * 3)
                    ids.extend([f"{kind}:{group}:{i}" for i in range(3)])
                for key, value in (
                    ("scores", scores),
                    ("labels", labels),
                    ("truth", truth),
                    ("groups", names),
                    ("event_ids", ids),
                ):
                    values[f"{kind}_{key}"] = np.asarray(value)
            np.savez_compressed(path, **values)
            result = check_development_controls(path, 0.9)
            self.assertEqual(
                result["group_counts"],
                {"nominal": 6, **{kind: 2 if kind == "single_use_recipients" else 6 for kind in REQUIRED_STRESS}},
            )
            self.assertTrue(result["all_passed"])
            values["delayed_noisy_reports_scores"][0] = 0.1
            np.savez_compressed(path, **values)
            with self.assertRaisesRegex(ValueError, "development gate"):
                check_development_controls(path, 0.9)


class OnceOnlyReservationTest(unittest.TestCase):
    def test_second_output_cannot_reuse_reserved_final(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / "reserved.lock"
            first = root / "first"
            reserve_once(first, lock, {"candidate": "fixed"})
            self.assertTrue(first.is_dir())
            self.assertTrue(lock.is_file())
            with self.assertRaises(FileExistsError):
                reserve_once(root / "another", lock, {"candidate": "changed"})
            self.assertFalse((root / "another").exists())


class ResourceGateTest(unittest.TestCase):
    def test_cycle10_normalized_history_cannot_replace_original_exception(self):
        from safeflow.experiment import digest, write_json
        from scripts.phase4.issue9_supervisor import ResourceLimits
        from scripts.phase4.lab_quality_cycle5 import PROTOCOL, ROOT, read_json
        from scripts.phase4.lab_quality_cycle10 import PROTOCOL as CYCLE10_PROTOCOL

        limits = ResourceLimits.from_protocol(read_json(PROTOCOL)["resources"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_json(output / "registration.json", {"cycle7_path": "saved-cycle7"})
            write_json(
                output / "supervision-registration.json",
                {
                    "status": "registered_before_any_cycle10_generation_or_fit",
                    "wrapper_sha256": digest(ROOT / "scripts/phase4/lab_quality_cycle10_supervise.py"),
                    "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
                    "registration_sha256": digest(output / "registration.json"),
                    "protocol_sha256": digest(CYCLE10_PROTOCOL),
                    "old_cycle7_path": "saved-cycle7",
                    "maximum_new_outer_fit_attempts": 1,
                    "maximum_new_inner_classifier_fits": 2,
                },
            )
            reports = []
            for stage in cycle10_expected_stages():
                report = {
                    "status": "succeeded",
                    "stage": stage,
                    "returncode": 0,
                    "reason": None,
                    "limit_exceeded": None,
                    "monitor_error": None,
                    "descendants_after_worker_exit": False,
                    "descendants_after_cleanup": False,
                    "cpu_affinity": [0, 1, 2, 3],
                    "peak_rss_bytes": 1000,
                    "job_commit_limit_bytes": limits.windows_job_commit_bytes,
                    "sampling_interval_seconds": limits.sampling_interval_seconds,
                    "elapsed_seconds": 1.0,
                }
                reports.append(report)
                write_json(output / f"resources-{stage}.json", report)
            write_json(
                output / "supervision-summary.json",
                {
                    "reports": reports,
                    "stages_consumed": len(reports),
                    "fit_attempts_consumed": 1,
                    "elapsed_total_seconds": 100.0,
                    "maximum_new_outer_fit_attempts": 1,
                    "maximum_new_inner_classifier_fits": 2,
                },
            )
            with self.assertRaisesRegex(ValueError, "original metadata exception must remain immutable"):
                validate_cycle10_supervision(output, limits)

    def test_cycle10_exact_metadata_recovery_requires_three_succeeded_jobs(self):
        import os
        import time
        from datetime import datetime, timezone

        from safeflow.experiment import digest, write_json
        from scripts.phase4.issue9_supervisor import ResourceLimits
        from scripts.phase4.lab_quality_cycle5 import PROTOCOL, ROOT, read_json
        from scripts.phase4.lab_quality_cycle10 import PROTOCOL as CYCLE10_PROTOCOL

        limits = ResourceLimits.from_protocol(read_json(PROTOCOL)["resources"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_json(output / "registration.json", {"cycle7_path": "saved-cycle7"})
            write_json(output / "fit-preregistration.json", {"status": "frozen"})
            write_json(
                output / "supervision-registration.json",
                {
                    "status": "registered_before_any_cycle10_generation_or_fit",
                    "wrapper_sha256": digest(ROOT / "scripts/phase4/lab_quality_cycle10_supervise.py"),
                    "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
                    "registration_sha256": digest(output / "registration.json"),
                    "protocol_sha256": digest(CYCLE10_PROTOCOL),
                    "old_cycle7_path": "saved-cycle7",
                    "maximum_new_outer_fit_attempts": 1,
                    "maximum_new_inner_classifier_fits": 2,
                },
            )
            anchor_file = output / "supervision-registration.json"
            os.utime(anchor_file, (time.time() - 100, time.time() - 100))
            anchor = datetime.fromtimestamp(anchor_file.stat().st_mtime, timezone.utc).isoformat()

            def report(stage):
                return {
                    "status": "succeeded",
                    "stage": stage,
                    "returncode": 0,
                    "reason": None,
                    "limit_exceeded": None,
                    "monitor_error": None,
                    "descendants_after_worker_exit": False,
                    "descendants_after_cleanup": False,
                    "cpu_affinity": [0, 1, 2, 3],
                    "peak_rss_bytes": 1000,
                    "job_commit_limit_bytes": limits.windows_job_commit_bytes,
                    "sampling_interval_seconds": limits.sampling_interval_seconds,
                    "elapsed_seconds": 1.0,
                }

            original = []
            for stage in cycle10_expected_stages()[:27]:
                value = report(stage)
                if stage == "freeze-fit":
                    value.update(
                        status="incomplete", reason="descendants_after_worker_exit", descendants_after_worker_exit=True
                    )
                original.append(value)
                write_json(output / f"resources-{stage}.json", value)
            write_json(
                output / "supervision-summary.json",
                {
                    "reports": original,
                    "stages_consumed": 27,
                    "fit_attempts_consumed": 0,
                    "elapsed_total_seconds": 50.0,
                    "maximum_new_outer_fit_attempts": 1,
                    "maximum_new_inner_classifier_fits": 2,
                },
            )
            script = output / "procedural-continuation.py"
            script.write_text("# frozen synthetic helper\n", encoding="utf-8")
            addendum = {
                "status": "registered_before_first_cycle10_fit",
                "reason": "unidentified_job_pids_after_freeze_fit_worker_exit",
                "original_freeze_fit_report_sha256": digest(output / "resources-freeze-fit.json"),
                "original_supervision_summary_sha256": digest(output / "supervision-summary.json"),
                "fit_preregistration_sha256": digest(output / "fit-preregistration.json"),
                "registration_sha256": digest(output / "registration.json"),
                "supervision_registration_sha256": digest(anchor_file),
                "continuation_script_sha256": digest(script),
                "original_wall_anchor_utc": anchor,
                "original_wall_anchor_source": "supervision-registration.json filesystem mtime",
                "elapsed_at_addendum_seconds": 60.0,
                "max_total_wall_seconds": limits.total_wall_seconds,
                "max_per_fit_wall_seconds": limits.per_fit_wall_seconds,
                "prior_stages": 27,
                "prior_fit_attempts": 0,
                "required_recovery_stage": "verify-frozen-registration",
                "fit_command_module": "scripts.phase4.lab_quality_cycle10_fit",
                "fit_command_arguments": ["--fit", str(output)],
                "original_incomplete_report_preserved": True,
                "no_dataset_model_parameter_or_gate_change": True,
            }
            write_json(output / "procedural-continuation.json", addendum)
            continued = [report(stage) for stage in ("verify-frozen-registration", "fit", "selection")]
            for row in continued:
                write_json(output / f"resources-{row['stage']}.json", row)
            continuation = {
                "status": "complete",
                "addendum_sha256": digest(output / "procedural-continuation.json"),
                "original_supervision_summary_sha256": digest(output / "supervision-summary.json"),
                "original_freeze_fit_report_sha256": digest(output / "resources-freeze-fit.json"),
                "report_sha256": {row["stage"]: digest(output / f"resources-{row['stage']}.json") for row in continued},
                "resource_statuses": {row["stage"]: row["status"] for row in continued},
                "fit_attempts_consumed": 1,
                "original_wall_anchor_utc": anchor,
                "completed_at_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_total_seconds": 100.0,
                "remaining_total_wall_seconds": limits.total_wall_seconds - 100.0,
                "maximum_total_wall_seconds": limits.total_wall_seconds,
                "fit_exploratory_only": False,
            }
            write_json(output / "continuation-summary.json", continuation)
            pinned = {
                "original_freeze_fit_report_sha256": addendum["original_freeze_fit_report_sha256"],
                "original_supervision_summary_sha256": addendum["original_supervision_summary_sha256"],
                "fit_preregistration_sha256": addendum["fit_preregistration_sha256"],
                "registration_sha256": addendum["registration_sha256"],
                "supervision_registration_sha256": addendum["supervision_registration_sha256"],
                "continuation_script_sha256": addendum["continuation_script_sha256"],
                "addendum_sha256": digest(output / "procedural-continuation.json"),
            }
            with patch.dict("scripts.phase4.lab_quality_final_once.CYCLE10_RECOVERY_HASHES", pinned, clear=True):
                validate_cycle10_supervision(output, limits)
                continued[1]["status"] = "incomplete"
                continued[1]["reason"] = "descendants_after_worker_exit"
                continued[1]["descendants_after_worker_exit"] = True
                write_json(output / "resources-fit.json", continued[1])
                continuation["report_sha256"]["fit"] = digest(output / "resources-fit.json")
                continuation["resource_statuses"]["fit"] = "incomplete"
                write_json(output / "continuation-summary.json", continuation)
                with self.assertRaises(ValueError):
                    validate_cycle10_supervision(output, limits)

    def test_cycle10_requires_all_generation_projection_fit_and_selection_stages(self):
        stages = cycle10_expected_stages()
        self.assertEqual(len(stages), 29)
        self.assertEqual(stages[:5], ["generate-0", "generate-1", "generate-2", "generate-3", "freeze-generation"])
        self.assertEqual(stages[-4:], ["freeze-preparation", "freeze-fit", "fit", "selection"])
        self.assertEqual(len([stage for stage in stages if stage.startswith("project-")]), 20)

    def test_unregistered_candidate_run_cannot_enter_final(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "registered cycle8 or cycle9 run"):
                _candidate_gate(Path(directory), "cycle8", None)

    def test_zero_exit_with_incomplete_job_is_not_eligible(self):
        from scripts.phase4.issue9_supervisor import ResourceLimits
        from scripts.phase4.lab_quality_cycle5 import PROTOCOL, read_json

        limits = ResourceLimits.from_protocol(read_json(PROTOCOL)["resources"])
        report = {
            "status": "succeeded",
            "stage": "fit-candidate",
            "returncode": 0,
            "reason": None,
            "limit_exceeded": None,
            "monitor_error": None,
            "descendants_after_worker_exit": False,
            "descendants_after_cleanup": False,
            "cpu_affinity": [0, 1, 2, 3],
            "peak_rss_bytes": 1000,
            "job_commit_limit_bytes": limits.windows_job_commit_bytes,
            "sampling_interval_seconds": limits.sampling_interval_seconds,
            "elapsed_seconds": 10.0,
        }
        validate_resource_report(report, limits, "fit-candidate")
        report["status"] = "incomplete"
        report["reason"] = "descendants_after_worker_exit"
        report["descendants_after_worker_exit"] = True
        with self.assertRaisesRegex(ValueError, "resource gate"):
            validate_resource_report(report, limits, "fit-candidate")

    def test_failed_candidate_gate_leaves_no_final_attempt_or_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fresh"
            lock = Path(directory) / "reserved.lock"
            with patch(
                "scripts.phase4.lab_quality_final_once._candidate_gate",
                side_effect=ValueError("development gate failed"),
            ):
                with self.assertRaisesRegex(ValueError, "development gate failed"):
                    register_final(Path(directory) / "candidate", "cycle9", "a" * 64, output, lock)
            self.assertFalse(output.exists())
            self.assertFalse(lock.exists())


class CandidateScoreTest(unittest.TestCase):
    def test_ranker_raw_survives_cross_group_sigmoid_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [
                ("group-a", ["a"], np.asarray([40.0])),
                ("group-b", ["b"], np.asarray([41.0])),
            ]
            with self.assertRaisesRegex(ValueError, "collide"):
                persist_and_guard_ranker_raw(root, rows, raw_boundary=0.0, threshold=0.5)
            self.assertTrue((root / "raw-index.json").exists())
            with np.load(root / "raw" / "group-b.npz", allow_pickle=False) as saved:
                np.testing.assert_array_equal(saved["raw_scores"], [41.0])

    def test_ranker_raw_guard_preserves_frozen_boundary_decisions(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = [
                ("group-a", ["a", "b"], np.asarray([-1.0, 0.0])),
                ("group-b", ["c", "d"], np.asarray([0.0, 1.0])),
            ]
            result = persist_and_guard_ranker_raw(Path(directory), rows, raw_boundary=0.0, threshold=0.5)
            self.assertEqual(len(result["groups"]), 2)

    def test_classifier_and_ranker_keep_one_shared_uncalibrated_score_axis(self):
        class Classifier:
            def predict_proba(self, values):
                return np.asarray([[0.8, 0.2], [0.1, 0.9]])

        class Identity:
            def transform(self, values):
                return values

        class Ranker:
            def predict(self, values):
                return np.asarray([-2.0, 2.0])

        rows = np.zeros((2, 85))
        raw, unit = score_candidate("cycle8", Classifier(), rows)
        self.assertIsNone(raw)
        np.testing.assert_array_equal(unit, [0.2, 0.9])
        raw, unit = score_candidate("cycle10", Classifier(), rows)
        self.assertIsNone(raw)
        np.testing.assert_array_equal(unit, [0.2, 0.9])
        raw, unit = score_candidate(
            "cycle9",
            {
                "observed_columns": Identity(),
                "ranker": Ranker(),
                "score_semantics": "fixed_sigmoid_of_raw_uncalibrated_ranking_score",
            },
            rows,
        )
        np.testing.assert_array_equal(raw, [-2.0, 2.0])
        np.testing.assert_allclose(unit, [0.11920292202211755, 0.8807970779778823])


if __name__ == "__main__":
    unittest.main()
