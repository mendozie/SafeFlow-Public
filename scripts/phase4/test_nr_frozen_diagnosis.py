import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.nr_frozen_diagnosis import (
    ARCHIVE_ANCHORS,
    POLICY,
    diagnose_group,
    digest,
    frozen_modules,
    null_position_summary,
    reconstruct_group,
    verify_array_parity,
    verify_decisions,
    verify_sources,
)


class FrozenDiagnosisTests(unittest.TestCase):
    def test_cli_entrypoint_has_all_helpers_before_starting_the_diagnostic_runner(self):
        source = Path(__file__).with_name("nr_frozen_diagnosis.py")
        startup = []

        def fake_runner(archive, output, protocol):
            self.assertEqual((str(archive), str(output), str(protocol)), ("archive", "output", "protocol"))
            for name in ("diagnose_group", "score_summary", "verify_array_parity"):
                self.assertTrue(callable(startup[0].get(name)), name + " must exist at CLI startup")

        def replace_heavy_runner_at_entrypoint(frame, event, _argument):
            if event == "call" and frame.f_code.co_name == "main" and frame.f_code.co_filename == str(source):
                startup.append(frame.f_globals)
                frame.f_globals["run"] = fake_runner

        original_argv, original_profile = sys.argv, sys.getprofile()
        try:
            sys.argv = [str(source), "--archive", "archive", "--output", "output", "--protocol", "protocol"]
            sys.setprofile(replace_heavy_runner_at_entrypoint)
            runpy.run_path(str(source), run_name="__main__")
        finally:
            sys.argv = original_argv
            sys.setprofile(original_profile)
        self.assertEqual(len(startup), 1)

    def test_historical_null_exposes_position_label_support_without_a_probe(self):
        data = dict(
            instruction=np.array(["1-0-9", "1-0-10", "1-0-11", "1-0-12", "1-1-10", "1-1-19"]),
            y=np.array([0, 1, 1, 1, 0, 0]),
            eligible=np.array([True] * 6),
            X=np.array([[20], [40], [41], [42], [41], [60]], dtype=float),
        )
        result = null_position_summary(data, ["history_count_30d"])
        self.assertEqual(result["positive_positions"], [10, 11, 12])
        self.assertTrue(result["all_positives_confined_to_j10_12"])
        self.assertEqual(result["position_counts"]["10"], {"rows": 2, "fraud": 1, "lawful": 1})
        self.assertEqual(result["history_proxy"]["lawful_in_fraud_range"], 1)

    def test_cli_rejects_existing_artifacts_before_any_model_or_archive_access(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            task = Path(directory)
            output = task / "output"
            output.mkdir()
            artifact = output / "keep.txt"
            artifact.write_text("preserve", encoding="utf-8")
            hashes = {name: ARCHIVE_ANCHORS[name] for name in ("registration.json", "results.json", "selection.json")}
            hashes["native-deployment/model.ubj"] = "49985548e9ac6a2cf98efe26316cd586cc7569c38dfe80bdd5625de5598255ae"
            protocol = task / "protocol.json"
            protocol.write_text(
                json.dumps(
                    {
                        "nr02": dict(
                            selected="M3-0",
                            audit_groups=30,
                            reconstruction_stresses=["primary", "S2"],
                            reconstruction_groups=12,
                            maximum_case_examples=60,
                            archive_hashes=hashes,
                        )
                    }
                ),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "scripts.phase4.nr_frozen_diagnosis",
                    "--archive",
                    str(task / "archive-that-does-not-exist"),
                    "--output",
                    str(output),
                    "--protocol",
                    str(protocol),
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertNotEqual(completed.returncode, 0)
            status = json.loads(completed.stdout.splitlines()[0])
            self.assertEqual(status["detail"], "output_not_empty")
            self.assertEqual(artifact.read_text(encoding="utf-8"), "preserve")

    def test_exact_action_parity_rejects_financing_and_count_disagreements(self):
        from scripts.phase4 import event_policy_metrics as metrics

        data = dict(
            X=np.zeros((3, 27), dtype=np.float64),
            y=np.array([1, 1, 0], dtype=np.int8),
            scenario=np.array([1, 2, 0], dtype=np.int8),
            case=np.array([0, 1, -1]),
            owner=np.array([0, 1, 2]),
            eligible=np.array([True, False, True]),
            response=np.array([0, 0, 0]),
            delay=np.array([60, 60, 60]),
        )
        scores = np.array([0.9, 0.99, 0.1])
        expected = np.array([1, 0, 0], dtype=np.int8)
        saved = metrics.metrics(data, expected)
        action, measured = verify_decisions(data, scores, expected, metrics, saved, POLICY)
        self.assertEqual(measured["tp"], 1)
        self.assertEqual(measured["fn"], 1)
        self.assertEqual(measured["early_case_recall"], 0.5)
        self.assertEqual(action.tolist(), [1, 0, 0])
        with self.assertRaisesRegex(ValueError, "audit_action_parity_failed"):
            verify_decisions(data, scores, np.array([1, 1, 0], dtype=np.int8), metrics, saved, POLICY)
        saved["fn"] = 0
        with self.assertRaisesRegex(ValueError, "audit_metric_parity_failed:fn"):
            verify_decisions(data, scores, expected, metrics, saved, POLICY)

    def test_probability_and_fixed_policy_disagreement_are_errors(self):
        data = dict(
            y=np.array([1], dtype=np.int8),
            eligible=np.array([True]),
            scenario=np.array([1]),
            case=np.array([1]),
            owner=np.array([1]),
            observed=np.array([1]),
        )
        with self.assertRaisesRegex(ValueError, "invalid_probability_scores"):
            diagnose_group(data, np.array([np.nan]), np.array([0]), np.array([False]), 0.8)
        with self.assertRaisesRegex(ValueError, "fixed_policy_action_mismatch"):
            diagnose_group(data, np.array([0.9]), np.array([0]), np.array([False]), 0.8)

    def test_frozen_imports_do_not_reuse_current_bank_and_restore_callers(self):
        from bank import credit_engine
        from scripts.phase4 import event_policy_world

        root = Path(__file__).resolve().parents[2] / ".local/phase4/credit-event-policy-20260929-r3"
        sources = json.loads((root / "registration.json").read_text(encoding="utf-8"))["sources"]
        before_pyc = set((root / "source-snapshot").rglob("*.pyc"))
        original_flag = sys.dont_write_bytecode
        try:
            sys.dont_write_bytecode = False
            with frozen_modules(root / "source-snapshot", sources) as (world, _, projector):
                self.assertTrue(sys.dont_write_bytecode)
                self.assertIsNot(world, event_policy_world)
                self.assertTrue(Path(world.__file__).is_relative_to(root / "source-snapshot"))
                self.assertTrue(Path(projector.__file__).is_relative_to(root / "source-snapshot"))
                self.assertIsNot(sys.modules["bank.credit_engine"], credit_engine)
                self.assertTrue(
                    Path(sys.modules["bank.credit_engine"].__file__).is_relative_to(root / "source-snapshot")
                )
            self.assertFalse(sys.dont_write_bytecode)
        finally:
            sys.dont_write_bytecode = original_flag
        self.assertEqual(set((root / "source-snapshot").rglob("*.pyc")), before_pyc)
        self.assertIs(sys.modules["bank.credit_engine"], credit_engine)
        self.assertIs(sys.modules["scripts.phase4.event_policy_world"], event_policy_world)

    def test_tiny_frozen_reconstruction_preserves_arrays_and_predecision_examples(self):
        root = Path(__file__).resolve().parents[2] / ".local/phase4/credit-event-policy-20260929-r3"
        sources = json.loads((root / "registration.json").read_text(encoding="utf-8"))["sources"]
        with frozen_modules(root / "source-snapshot", sources) as (world, _, _):
            for stress in ("primary", "S2"):
                with self.subTest(stress=stress):
                    saved, metadata = world.world(93001, 0.05, n=600, stress=stress)
                    result, examples = reconstruct_group(
                        world,
                        saved,
                        metadata,
                        np.full(600, 0.1),
                        np.zeros(600, dtype=np.int8),
                        "tiny-" + stress,
                    )
                    self.assertTrue(result["array_parity"])
                    self.assertEqual(len(result["arrays_compared"]), 11)
                    self.assertLessEqual(len(examples), 5)
                    self.assertGreater(len(examples), 2)
                    for example in examples:
                        self.assertTrue(
                            all(event["at"] <= example["timestamp"] for event in example["pre_decision_prefix"])
                        )
                        self.assertFalse(
                            any(
                                event["instruction_id"] == example["instruction"]
                                for event in example["pre_decision_prefix"]
                            )
                        )

    def test_source_tampering_or_manifest_escape_stops_before_import(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "world.py"
            source.write_text("# frozen\n", encoding="utf-8")
            expected = {"world.py": digest(source)}
            self.assertTrue(verify_sources(directory, expected))
            source.write_text("# changed\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source_changed:world.py"):
                verify_sources(directory, expected)
            with self.assertRaisesRegex(ValueError, "manifest_path_escape"):
                verify_sources(directory, {"../outside.py": "irrelevant"})

    def test_reconstruction_rejects_changed_nan_mask_and_instruction_order(self):
        saved = {"X": np.array([[np.nan, 2.0], [1.0, 3.0]]), "instruction": np.array(["a", "b"])}
        self.assertTrue(verify_array_parity(saved, {key: value.copy() for key, value in saved.items()}))
        changed = {key: value.copy() for key, value in saved.items()}
        changed["X"][0, 0] = 0.0
        with self.assertRaisesRegex(ValueError, "reconstruction_array_mismatch:X"):
            verify_array_parity(saved, changed)
        changed = {key: value.copy() for key, value in saved.items()}
        changed["instruction"] = changed["instruction"][::-1]
        with self.assertRaisesRegex(ValueError, "reconstruction_array_mismatch:instruction"):
            verify_array_parity(saved, changed)

    def test_financing_refusal_remains_missed_and_first_case_is_not_later_detection(self):
        data = dict(
            y=np.array([1, 1, 1, 1, 0, 0], dtype=np.int8),
            scenario=np.array([1, 1, 2, 2, 0, 0], dtype=np.int8),
            case=np.array([7, 7, 8, 8, -1, -1]),
            owner=np.array([7, 7, 8, 8, 9, 9]),
            eligible=np.array([True, True, False, True, True, True]),
            observed=np.array([1, 1, -1, 1, 0, 0]),
        )
        result = diagnose_group(
            data,
            np.array([0.2, 0.9, 0.95, 0.1, 0.8, 0.1]),
            np.array([0, 1, 0, 0, 1, 0]),
            np.zeros(6, dtype=bool),
            0.8,
        )
        self.assertEqual(result["fraud_misses"].get("eligible_below_threshold_without_rule"), 2)
        self.assertEqual(result["fraud_misses"].get("financing_ineligible"), 1)
        self.assertEqual(result["fraud_misses"]["ineligible_score_at_or_above_threshold"], 1)
        self.assertEqual(result["cases"]["first_detected"], 0)
        self.assertEqual(result["cases"]["later_only_detected"], 1)
        self.assertEqual(result["cases"]["wholly_missed"], 1)
        self.assertEqual(result["cohorts"]["fraud"]["recall"], 0.25)


if __name__ == "__main__":
    unittest.main()
