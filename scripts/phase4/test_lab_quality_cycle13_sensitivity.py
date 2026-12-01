import unittest

from scripts.phase4.lab_quality_cycle13_sensitivity import frozen_flags, paired_case_recall, verified_manifest


class PairedCaseRecallTests(unittest.TestCase):
    def test_saved_selection_rejects_changed_manifest_and_scores(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from safeflow.experiment import digest

        with TemporaryDirectory() as name:
            root = Path(name)
            (root / "pipeline.joblib").write_bytes(b"fixture-model")
            (root / "validation-controls.npz").write_bytes(b"fixture-scores")
            manifest = {
                "pipeline_sha256": digest(root / "pipeline.joblib"),
                "controls_sha256": digest(root / "validation-controls.npz"),
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            pinned = digest(root / "manifest.json")
            self.assertEqual(verified_manifest(root, pinned), manifest)
            (root / "validation-controls.npz").write_bytes(b"changed-scores")
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                verified_manifest(root, pinned)
            (root / "manifest.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "manifest differs"):
                verified_manifest(root, pinned)

    def test_infeasible_null_threshold_yields_no_alerts(self):
        self.assertEqual(frozen_flags({"feasible": False, "threshold": None}, [0.1, 0.9]).tolist(), [False, False])

    def test_feasible_threshold_is_applied_without_retuning(self):
        self.assertEqual(
            frozen_flags({"feasible": True, "threshold": 0.8}, [0.1, 0.8, 0.9]).tolist(), [False, True, True]
        )

    def test_case_resampling_preserves_a_known_half_recall_gain(self):
        result = paired_case_recall(
            [1, 1, 1, 1, 0],
            ["a", "a", "b", "b", "lawful"],
            [1, 0, 1, 0, 0],
            [1, 1, 1, 1, 0],
            replicates=100,
            seed=42,
        )
        self.assertEqual(result["fraud_cases"], 2)
        self.assertEqual(result["recall_difference"], 0.5)
        self.assertEqual(result["percentile_95"], [0.5, 0.5])

    def test_identical_predictions_have_zero_paired_difference(self):
        result = paired_case_recall([1, 1, 1], ["a", "a", "b"], [0, 1, 1], [0, 1, 1], replicates=30, seed=7)
        self.assertEqual(result["percentile_95"], [0.0, 0.0])

    def test_invalid_or_unaligned_case_evidence_is_rejected(self):
        for args in (
            ([1], [], [1], [1]),
            ([0], ["a"], [0], [0]),
            ([1], [""], [0], [1]),
            ([1], ["a"], [2], [1]),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                paired_case_recall(*args, replicates=20, seed=1)
