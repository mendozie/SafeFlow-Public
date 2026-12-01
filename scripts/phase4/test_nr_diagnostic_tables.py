import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.nr_diagnostic_tables import cohort_tables, digest, lawful_cohort, validate_alignment, verify_hashes


class DiagnosticTableTests(unittest.TestCase):
    def test_input_hash_tampering_and_manifest_escape_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "saved.npz"
            source.write_bytes(b"saved fixture")
            expected = {"saved.npz": digest(source)}
            verify_hashes(directory, expected)
            source.write_bytes(b"changed fixture")
            with self.assertRaisesRegex(ValueError, "input_hash_mismatch:saved.npz"):
                verify_hashes(directory, expected)
            with self.assertRaisesRegex(ValueError, "manifest_path_escape"):
                verify_hashes(directory, {"../outside": "irrelevant"})

    def test_empty_eligible_cohort_has_undefined_rates_and_fraud_is_not_a_lawful_analogue(self):
        data = dict(y=np.array([0, 1]), eligible=np.array([False, True]), owner=np.array([0, 1]))
        result = lawful_cohort(data, np.array([0.99, 0.9]), np.array([0, 1]), np.array([True, False]))
        self.assertIsNone(result["fp_per1000"])
        self.assertIsNone(result["affected_owners_per1000"])
        self.assertIsNone(result["scores"]["median"])
        with self.assertRaisesRegex(ValueError, "lawful_cohort_contains_fraud"):
            lawful_cohort(data, np.array([0.99, 0.9]), np.array([0, 1]), np.array([True, True]))

    def test_lawful_analogue_categories_exclude_but_report_fraud_owner_lawful_rows(self):
        data = dict(
            y=np.array([0, 0, 0, 1, 0]),
            eligible=np.array([True, False, True, True, True]),
            owner=np.array([0, 0, 1, 2, 2]),
            case=np.array([-1, -1, -1, 2, -1]),
            instruction=np.array(["1-0-10", "1-0-19", "1-1-10", "1-2-10", "1-2-9"]),
        )
        categories = {
            0: dict(scenario=0, urgent=True, app_no_shift=None),
            1: dict(scenario=0, urgent=False, app_no_shift=None),
            2: dict(scenario=1, urgent=False, app_no_shift=True),
        }
        tables = cohort_tables(
            data, np.array([0.9, 0.99, 0.1, 0.9, 0.8]), np.array([1, 0, 0, 1, 1]), categories, "fixture"
        )
        all_rows = {row["cohort"]: row for row in tables["lawful"] if row["phase"] == "all20"}
        self.assertEqual(all_rows["lawful_owner_urgent"]["lawful_rows"], 2)
        self.assertEqual(all_rows["lawful_owner_urgent"]["false_interventions"], 1)
        self.assertEqual(all_rows["lawful_owner_regular"]["lawful_rows"], 1)
        self.assertEqual(all_rows["fraud_owner_lawful_rows"]["lawful_rows"], 1)
        self.assertEqual(all_rows["all_lawful"]["eligible_rows"], 3)
        self.assertEqual(all_rows["all_lawful"]["false_interventions"], 2)
        target = {row["cohort"]: row for row in tables["lawful"] if row["phase"] == "target_j10_12"}
        self.assertEqual(target["fraud_owner_lawful_rows"]["lawful_rows"], 0)
        self.assertEqual(tables["fraud"][0]["cohort"], "app_no_shift")
        self.assertEqual(tables["fraud"][0]["fraud_rows"], 1)
        fraud = {row["cohort"]: row for row in tables["fraud"]}
        self.assertEqual(fraud["app_no_shift_regular"]["fraud_rows"], 1)
        self.assertEqual(fraud["app_no_shift_urgent"]["fraud_rows"], 0)
        self.assertEqual(fraud["app_no_shift_regular"]["detected"], 1)

    def test_equal_row_counts_do_not_accept_reordered_instruction_or_owner_alignment(self):
        data = dict(
            y=np.array([0, 1]),
            owner=np.array([0, 1]),
            instruction=np.array(["a", "b"]),
            eligible=np.array([True, True]),
        )
        scores = dict(score=np.array([0.1, 0.9]), owner=data["owner"].copy(), instruction=np.array(["b", "a"]))
        with self.assertRaisesRegex(ValueError, "saved_score_instruction_alignment_mismatch"):
            validate_alignment(data, scores, np.array([0, 1]))
        scores["instruction"] = data["instruction"].copy()
        scores["owner"] = np.array([1, 0])
        with self.assertRaisesRegex(ValueError, "saved_score_owner_alignment_mismatch"):
            validate_alignment(data, scores, np.array([0, 1]))

    def test_false_interventions_use_only_eligible_rows_and_owners(self):
        data = dict(
            y=np.array([0, 0, 0, 1]), eligible=np.array([True, False, True, True]), owner=np.array([1, 1, 2, 3])
        )
        result = lawful_cohort(
            data, np.array([0.9, 0.99, 0.1, 0.9]), np.array([1, 0, 0, 1]), np.array([True, True, True, False])
        )
        self.assertEqual(result["eligible_rows"], 2)
        self.assertEqual(result["lawful_rows"], 3)
        self.assertEqual(result["false_interventions"], 1)
        self.assertEqual(result["fp_per1000"], 500.0)
        self.assertEqual(result["eligible_owners"], 2)
        self.assertEqual(result["affected_owners"], 1)
        self.assertEqual(result["scores"]["median"], 0.5)


if __name__ == "__main__":
    unittest.main()
