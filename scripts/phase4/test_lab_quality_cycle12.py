"""The new observation arm must retain exact paired historical inputs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts.phase4.lab_quality_cycle12 import _plan_record, _plan_source, _reconcile_case_targets, append_payee_93
from scripts.phase4.lab_quality_report_density import project_report_density


class PairedPayeeProjectionTest(unittest.TestCase):
    def test_observation_only_world_inherits_exact_nominal_case_plan(self):
        nominal = {"dataset_id": "shared", "source_path": "datasets/shared", "source_hashes": {"world.json": "hash"}}
        stress = {"dataset_id": "shared", "matrix_sha256": "stress"}
        with patch("scripts.phase4.lab_quality_cycle12.read_json", return_value=[nominal]):
            self.assertIs(_plan_record(Path("cycle5"), "quarter_manager_device_rotation", stress), nominal)
            with self.assertRaisesRegex(ValueError, "not observation-only"):
                _plan_record(Path("cycle5"), "single_use_recipients", stress)

    def test_single_use_plan_source_is_the_cycle5_stress_world(self):
        cycle5 = Path("cycle5")
        stress = cycle5 / "development-stress" / "single_use_recipients"
        row = {"source_path": "datasets/cycle5-single-use-p001"}
        self.assertEqual(_plan_source(cycle5, stress, "single_use_recipients", row), stress / row["source_path"])

    def test_reconciles_retarged_public_case_without_changing_original_plan(self):
        events = [{"event_id": "p1", "target_account_id": "new-payee"}]
        original = [
            {
                "public": {
                    "case_id": "c1",
                    "target_account_id": "old-payee",
                    "actions": [{"kind": "beneficiary_registration", "subject_id": "old-payee"}],
                }
            }
        ]
        revised, count = _reconcile_case_targets(events, {"p1": "c1"}, original)
        self.assertEqual(count, 1)
        self.assertEqual(revised[0]["public"]["target_account_id"], "new-payee")
        self.assertEqual(revised[0]["public"]["actions"][0]["subject_id"], "new-payee")
        self.assertEqual(original[0]["public"]["target_account_id"], "old-payee")

    def test_new_arm_preserves_old_columns_labels_and_ids(self):
        event = {
            "event_id": "payment-1",
            "occurred_at": "2026-01-02T00:02:00Z",
            "source_account_id": "payer",
            "target_account_id": "payee",
            "money": {"amount_minor": "100", "currency": "RUB"},
        }
        check = {
            "check_id": "check-1",
            "source_account_id": "payer",
            "target_account_id": "payee",
            "checked_at": "2026-01-02T00:00:00Z",
            "available_at": "2026-01-02T00:00:02Z",
            "status": "no_match",
            "name_edited_since_previous": False,
        }
        old = np.zeros((1, 85), dtype=np.float64)
        old[:, 71:85] = project_report_density([event], [], [])
        with tempfile.TemporaryDirectory() as temporary:
            original = Path(temporary) / "old.npz"
            projected = Path(temporary) / "new.npz"
            np.savez_compressed(
                original,
                X=old,
                observed_labels=np.array([1]),
                is_fraud=np.array([1]),
                part=np.array(["validation"]),
                event_ids=np.array(["payment-1"]),
                case_ids=np.array(["case-1"]),
            )
            audit = append_payee_93(original, [event], [], [], [check], projected)
            with np.load(projected, allow_pickle=False) as saved:
                self.assertEqual(saved["X"].shape, (1, 93))
                np.testing.assert_array_equal(saved["X"][:, :85], old)
                np.testing.assert_array_equal(saved["X"][0, 85:], [0, 0, 1, 0, 0, 1, 0, 120])
                for field in ("observed_labels", "is_fraud", "part", "event_ids", "case_ids"):
                    with np.load(original, allow_pickle=False) as source:
                        np.testing.assert_array_equal(saved[field], source[field])
            self.assertTrue(audit["old_85_preserved"])

    def test_rejects_an_unpaired_payment(self):
        event = {
            "event_id": "other-payment",
            "occurred_at": "2026-01-02T00:02:00Z",
            "source_account_id": "payer",
            "target_account_id": "payee",
            "money": {"amount_minor": "100", "currency": "RUB"},
        }
        with tempfile.TemporaryDirectory() as temporary:
            original = Path(temporary) / "old.npz"
            projected = Path(temporary) / "new.npz"
            np.savez_compressed(original, X=np.zeros((1, 85)), event_ids=np.array(["payment-1"]))
            with self.assertRaisesRegex(AssertionError, "parity"):
                append_payee_93(original, [event], [], [], [], projected)


if __name__ == "__main__":
    unittest.main()
