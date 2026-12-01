import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.event_v2_models import run_model_stage, select_representation
from scripts.phase4.event_v2_run import digest, read_json


class FakeLearner:
    """Dependency seam: exercises persistence/masking, never trains a real learner."""

    calls = []

    def __init__(self, **params):
        self.params = params

    def fit(self, x, y):
        self.calls.append((x.copy(), y.copy()))
        return self

    def predict_proba(self, x):
        score = np.where(x[:, 0] > 1, 0.8, 0.2)
        return np.column_stack((1 - score, score))

    def save_model(self, path):
        Path(path).write_bytes(b"fake-native-boundary-fixture")

    def load_model(self, path):
        if Path(path).read_bytes() != b"fake-native-boundary-fixture":
            raise ValueError("fake_reload_error")

    def get_params(self):
        return dict(self.params, missing=np.float32(np.nan))


class ModelStageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.protocol = read_json(Path(__file__).resolve().parents[2] / "docs/phase4/NR03_EVENT_WORLD_V2_PROTOCOL.json")
        self.protocol.update(rows_per_group=4, owners_per_group=2)
        FakeLearner.calls = []

    def arrays(self):
        x = np.zeros((4, 27), dtype=np.float64)
        x[:, 0] = [1, 2, 3, 4]
        return dict(
            X=x,
            X_prefix179=np.column_stack((x, np.zeros((4, 152)))),
            y=np.array([0, 1, 0, 1], np.int8),
            observed=np.array([1, -1, 0, 1], np.int8),
            owner=np.array(["o0", "o0", "o1", "o1"]),
            case=np.array(["", "c0", "", "c1"]),
            scenario=np.array([0, 1, 0, 2], np.int8),
            eligible=np.ones(4, bool),
            response=np.zeros(4, np.int8),
            delay=np.zeros(4, np.int16),
            instruction=np.array(["i0", "i1", "i2", "i3"]),
            position=np.array([0, 1, 0, 1], np.int8),
            time_days=np.array([1.0, 2.0, 1.0, 2.0]),
            funding=np.zeros(4, np.int8),
        )

    def metadata(self):
        return dict(
            owner_diagnostics=[
                dict(owner="o0", private_scenario="app", baseline_urgent=True, app_shift=False, phase_slots=[0, 1]),
                dict(owner="o1", private_scenario="ato", baseline_urgent=False, app_shift=None, phase_slots=[0, 1]),
            ]
        )

    def training_files(self):
        target = self.output / "train-data"
        target.mkdir()
        for family in range(3):
            for stress in ("primary", "S2"):
                np.savez_compressed(target / f"{family}-{stress}.npz", **self.arrays())
        manifest = {path.name: digest(path) for path in target.iterdir()}
        (target / "manifest.json").write_text(json.dumps(dict(files=manifest)), encoding="utf-8")

    def finish(self, stage):
        target = self.output / stage
        manifest = {path.name: digest(path) for path in target.iterdir() if path.name != "manifest.json"}
        (target / "manifest.json").write_text(json.dumps(dict(files=manifest)), encoding="utf-8")

    def fitted_models(self):
        self.training_files()
        for name in self.protocol["fit_schedule"]:
            stage = f"fit-{name}"
            run_model_stage(self.output, self.protocol, stage, learner_factory=FakeLearner)
            self.finish(stage)

    def test_registered_fit_uses_observed_labels_fixed_params_and_native_reload_parity(self):
        self.training_files()
        self.assertTrue(run_model_stage(self.output, self.protocol, "fit-B-0", learner_factory=FakeLearner))
        self.assertEqual(len(FakeLearner.calls), 1)
        x, y = FakeLearner.calls[0]
        self.assertEqual(x.shape, (6, 179))
        np.testing.assert_array_equal(y, [1, 0, 1, 1, 0, 1])
        metadata = read_json(self.output / "fit-B-0/model.json")
        self.assertEqual(metadata["registered_params"], self.protocol["xgboost"])
        self.assertEqual(metadata["actual_params"]["missing"], {"nonfinite": "NaN"})
        self.assertEqual(metadata["fit_rows"], 6)
        self.assertEqual(metadata["dropped_unobserved_rows"], 2)
        self.assertTrue(metadata["reload_prediction_exact_parity"])
        self.assertTrue((self.output / "fit-B-0/model.ubj").is_file())

    def test_changed_registered_training_input_is_rejected_before_learner_fit(self):
        self.training_files()
        path = self.output / "train-data/0-primary.npz"
        path.write_bytes(path.read_bytes() + b"tampered")
        with self.assertRaisesRegex(ValueError, "stage_dependency_mismatch"):
            run_model_stage(self.output, self.protocol, "fit-A-0", learner_factory=FakeLearner)
        self.assertEqual(FakeLearner.calls, [])

    def test_malformed_observed_vector_is_rejected_before_learner_fit(self):
        self.training_files()
        data = self.arrays()
        data["observed"] = data["observed"].reshape(4, 1)
        np.savez_compressed(self.output / "train-data/0-primary.npz", **data)
        self.finish("train-data")
        with self.assertRaisesRegex(ValueError, "misaligned_or_unsafe_array:observed"):
            run_model_stage(self.output, self.protocol, "fit-A-0", learner_factory=FakeLearner)
        self.assertEqual(FakeLearner.calls, [])

    def test_reload_prediction_mismatch_fails_and_preserves_attempt_without_retry(self):
        class ReloadMismatchLearner(FakeLearner):
            def load_model(self, path):
                super().load_model(path)
                self.restored = True

            def predict_proba(self, x):
                prediction = super().predict_proba(x)
                if getattr(self, "restored", False):
                    prediction[:, 0] += 0.125
                    prediction[:, 1] -= 0.125
                return prediction

        self.training_files()
        with self.assertRaisesRegex(ValueError, "native_reload_prediction_parity_failed"):
            run_model_stage(self.output, self.protocol, "fit-A-0", learner_factory=ReloadMismatchLearner)
        self.assertEqual(len(FakeLearner.calls), 1)
        self.assertFalse((self.output / "fit-A-0/model.json").exists())
        with np.load(self.output / "fit-A-0/reload-parity.npz", allow_pickle=False) as archive:
            self.assertFalse(np.array_equal(archive["before"], archive["after"]))
        with self.assertRaisesRegex(ValueError, "existing_stage_artifacts_preserved"):
            run_model_stage(self.output, self.protocol, "fit-A-0", learner_factory=ReloadMismatchLearner)
        self.assertEqual(len(FakeLearner.calls), 1)

    def test_unregistered_stages_do_not_create_output_or_invoke_learner(self):
        for stage in ("final", "fit-A-3", "fit-C-0", "fit-A-0/elsewhere"):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "unregistered_model_stage"):
                run_model_stage(self.output, self.protocol, stage, learner_factory=FakeLearner)
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(FakeLearner.calls, [])

    def test_fit_inputs_and_parameters_are_recorded_before_a_learner_failure(self):
        class FailedLearner(FakeLearner):
            def fit(self, x, y):
                super().fit(x, y)
                raise RuntimeError("fixture_learner_failed")

        self.training_files()
        with self.assertRaisesRegex(RuntimeError, "fixture_learner_failed"):
            run_model_stage(self.output, self.protocol, "fit-A-0", learner_factory=FailedLearner)
        checkpoint = read_json(self.output / "fit-A-0/fit-start.json")
        self.assertEqual(checkpoint["event"], "fit_about_to_start")
        self.assertEqual(checkpoint["stage"], "fit-A-0")
        self.assertEqual(checkpoint["fit_rows"], 6)
        self.assertEqual(len(checkpoint["input_arrays"]), 2)
        self.assertEqual(checkpoint["registered_params"], self.protocol["xgboost"])
        self.assertEqual(checkpoint["actual_params_before_fit"]["missing"], {"nonfinite": "NaN"})
        self.assertFalse((self.output / "fit-A-0/model.json").exists())

    def test_representation_selection_requires_all_families_and_feasibility_before_recall(self):
        selections = {
            f"{representation}-{family}": dict(
                metrics=[
                    dict(
                        inconvenience_passed=representation == "A",
                        recall=0.1 if representation == "A" else 0.9,
                        false_intervention_per1000=0.5 if representation == "A" else 11,
                    )
                    for _ in range(4)
                ]
            )
            for representation in ("A", "B")
            for family in range(3)
        }
        result = select_representation(selections)
        self.assertEqual(result["selected"], "A")
        self.assertAlmostEqual(result["representations"]["A"]["macro_recall"], 0.1)
        for name in selections:
            selections[name] = selections["A-0"]
        self.assertEqual(select_representation(selections)["selected"], "A")
        del selections["B-2"]
        with self.assertRaisesRegex(ValueError, "complete_tuning_coverage_required"):
            select_representation(selections)

    def test_tuning_generates_each_group_once_and_freezes_all_six_thresholds(self):
        self.fitted_models()
        generated = []

        def fixture_world(protocol, split, family, prevalence, stress):
            generated.append((split, family, prevalence, stress))
            return self.arrays(), self.metadata()

        self.assertTrue(
            run_model_stage(
                self.output, self.protocol, "tuning", learner_factory=FakeLearner, world_generator=fixture_world
            )
        )
        self.assertEqual(len(generated), 12)
        self.assertEqual(len(set(generated)), 12)
        selection = read_json(self.output / "tuning/selection.json")
        self.assertEqual(selection["selected"], "A")
        self.assertEqual(set(selection["models"]), set(self.protocol["fit_schedule"]))
        for row in selection["models"].values():
            self.assertGreater(row["config"]["threshold"], 0.8)
        groups = read_json(self.output / "tuning/groups.json")["groups"]
        self.assertEqual(len(groups), 12)
        with np.load(self.output / "tuning" / groups[0]["arrays"], allow_pickle=False) as archive:
            np.testing.assert_array_equal(archive["instruction"], self.arrays()["instruction"])
            self.assertIn("score_A", archive.files)
            self.assertIn("score_B", archive.files)

    def test_audit_scores_thirty_shared_groups_without_changing_selection_or_refitting(self):
        self.fitted_models()
        generated = []

        def fixture_world(protocol, split, family, prevalence, stress):
            generated.append((split, family, prevalence, stress))
            return self.arrays(), self.metadata()

        run_model_stage(
            self.output, self.protocol, "tuning", learner_factory=FakeLearner, world_generator=fixture_world
        )
        self.finish("tuning")
        frozen_hash = digest(self.output / "tuning/selection.json")
        generated.clear()
        self.assertTrue(
            run_model_stage(
                self.output, self.protocol, "audit", learner_factory=FakeLearner, world_generator=fixture_world
            )
        )
        self.assertEqual(len(generated), 30)
        self.assertEqual(len(set(generated)), 30)
        self.assertEqual(len(FakeLearner.calls), 6)
        self.assertEqual(digest(self.output / "tuning/selection.json"), frozen_hash)
        groups = read_json(self.output / "audit/groups.json")["groups"]
        self.assertEqual(len(groups), 30)
        self.assertFalse(read_json(self.output / "audit/result.json")["selected_quality_gates_passed"])
        with np.load(self.output / "audit" / groups[0]["arrays"], allow_pickle=False) as archive:
            for name in ("score_A", "score_B", "action_A", "action_B", "action_rules", "instruction", "owner"):
                self.assertIn(name, archive.files)
        self.finish("audit")
        generated.clear()
        self.assertTrue(
            run_model_stage(
                self.output, self.protocol, "report", learner_factory=FakeLearner, world_generator=fixture_world
            )
        )
        self.assertEqual(generated, [])
        self.assertEqual(len(FakeLearner.calls), 6)
        report = read_json(self.output / "report/result.json")
        self.assertEqual(report["old32"]["status"], "not_applicable")
        self.assertFalse(report["final_allowed"])
        self.assertFalse(report["validated_30_day_bank_horizon"])
        intervals = read_json(self.output / "report/intervals.json")
        self.assertEqual(len(intervals["groups"]), 30)
        self.assertEqual(len(intervals["equal_family_macro"]), 10)


if __name__ == "__main__":
    unittest.main()
