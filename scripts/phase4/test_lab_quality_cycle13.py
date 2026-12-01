"""Cycle13 preserves frozen public inputs and fails closed on provenance changes."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from scripts.phase4.lab_quality_cycle13 import (
    DATA_FILES,
    FEATURE_WIDTH,
    append_instruction_features,
    candidate_plan,
    load_saved_85,
)
from scripts.phase4.lab_quality_report_density import project_report_density


class PairedInstructionTest(unittest.TestCase):
    def test_absolute_deadline_keeps_cleanup_reserve(self):
        from scripts.phase4.lab_quality_cycle5 import PROTOCOL, read_json
        from scripts.phase4.lab_quality_cycle13_supervise import deadline_limits

        limits = deadline_limits(
            read_json(PROTOCOL)["resources"],
            "2026-09-28T22:25:39+00:00",
            now=datetime(2026, 9, 28, 22, 5, 39, tzinfo=timezone.utc),
        )
        self.assertEqual(limits.total_wall_seconds, 600)
        self.assertLessEqual(limits.per_fit_wall_seconds, 600)
        with self.assertRaisesRegex(ValueError, "deadline"):
            deadline_limits(
                read_json(PROTOCOL)["resources"],
                "2026-09-28T22:25:39+00:00",
                now=datetime(2026, 9, 28, 22, 16, 0, tzinfo=timezone.utc),
            )

    def test_projection_preserves_all_frozen_columns_labels_and_ids(self):
        event = {
            "event_id": "payment-1",
            "occurred_at": "2026-01-02T00:02:00Z",
            "source_account_id": "payer",
            "target_account_id": "payee",
            "money": {"amount_minor": "100", "currency": "RUB"},
        }
        original = np.arange(85, dtype=np.float64).reshape(1, 85)
        original[:, 71:85] = project_report_density([event], [], [])
        arrays = {
            "X": original,
            "observed_labels": np.array([-1]),
            "is_fraud": np.array([1]),
            "part": np.array(["validation"]),
            "event_ids": np.array(["payment-1"]),
            "case_ids": np.array(["case-1"]),
        }
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / "source.npz", Path(directory) / "projected.npz"
            np.savez_compressed(source, **arrays)
            before = source.read_bytes()
            audit = append_instruction_features(source, [event], [], [], [], output)
            self.assertEqual(source.read_bytes(), before)
            with np.load(output, allow_pickle=False) as saved:
                self.assertEqual(saved["X"].shape, (1, FEATURE_WIDTH))
                np.testing.assert_array_equal(saved["X"][:, :85], original)
                for name in DATA_FILES[1:]:
                    np.testing.assert_array_equal(saved[name], arrays[name])
                self.assertEqual(saved["X"][0, 90], 1)  # Missing independent instruction evidence.
            self.assertTrue(audit["old_85_preserved"])

    def test_changed_public_density_is_rejected(self):
        event = {
            "event_id": "payment-1",
            "occurred_at": "2026-01-02T00:02:00Z",
            "source_account_id": "payer",
            "target_account_id": "payee",
            "money": {"amount_minor": "100", "currency": "RUB"},
        }
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.npz"
            np.savez_compressed(source, X=np.full((1, 85), 999.0), event_ids=np.array(["payment-1"]))
            with self.assertRaisesRegex(ValueError, "density parity"):
                load_saved_85(source, [event], [], [])

    def test_fixed_channel_arms_retain_original_head_routing_and_bound_fits(self):
        base = {"paired_baseline": "heads_85_xgb", "maximum_outer_fit_attempts": 1, "maximum_inner_classifier_fits": 2}
        combined = base | {"name": "instruction_heads_xgb", "selected_indices": list(range(FEATURE_WIDTH))}
        response = base | {"name": "response", "selected_indices": [*range(85), 90, 91, 92, 93, 94, 95, 96]}
        protocol = {"candidates": [combined, response], "primary_candidate": "instruction_heads_xgb"}
        self.assertEqual(candidate_plan(protocol)["response"]["selected_indices"][61], 61)
        for bad in (
            protocol | {"candidates": [combined, combined]},
            protocol
            | {
                "candidates": [
                    combined,
                    response,
                    base | {"name": "third", "selected_indices": list(range(FEATURE_WIDTH))},
                    base | {"name": "fourth", "selected_indices": list(range(FEATURE_WIDTH))},
                ]
            },
            protocol | {"candidates": [combined | {"selected_indices": [*range(61), *range(62, FEATURE_WIDTH)]}]},
            protocol | {"candidates": [combined | {"maximum_outer_fit_attempts": 2}]},
            protocol | {"primary_candidate": "response"},
        ):
            with self.assertRaises(ValueError):
                candidate_plan(bad)

    def test_diagnostic_success_never_promotes_over_failed_primary(self):
        from scripts.phase4.lab_quality_cycle13_fit import primary_selection

        candidates = {
            "combined": {"globally_eligible": False, "threshold": 0.7},
            "diagnostic": {"globally_eligible": True, "threshold": 0.5},
        }
        self.assertEqual(primary_selection(candidates, "combined"), (None, None))
        candidates["combined"]["globally_eligible"] = True
        self.assertEqual(primary_selection(candidates, "combined"), ("combined", 0.7))
        candidates["combined"]["threshold"] = None
        with self.assertRaisesRegex(ValueError, "threshold"):
            primary_selection(candidates, "combined")

    def test_rejects_unpaired_event_before_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.npz"
            np.savez_compressed(source, X=np.zeros((1, 85)), event_ids=np.array(["original"]))
            with self.assertRaisesRegex(ValueError, "event parity"):
                load_saved_85(source, [{"event_id": "replacement"}], [], [])


if __name__ == "__main__":
    unittest.main()
