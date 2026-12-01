"""Literal mathematical fixtures; no scientific worlds or fits."""

import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import numpy as np

from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES
from scripts.phase4.receiver_study_diagnostics import (
    FrontierBudget,
    conditional_frontier,
    controls_stage,
    diagnostic_panels,
    dispersed_owner_cost,
    frontier_stage,
    frontier_tables,
    monte_carlo_p,
    position_statistics,
    save_control_results,
    source_statistics,
    validate_source_inputs,
)

CHECKS = Path(tempfile.gettempdir()) / "safeflow-receiver-diagnostics"


def fixture_protocol():
    return {
        "world": {
            "roots": [26059951, 26059952, 26059953],
            "families": [
                "ordinary",
                "merchant",
                "collections",
                "family_remittance",
                "lawful_rapid",
                "reused_fast",
                "reused_slow",
                "quiet",
            ],
            "components_per_family": 24,
            "probes_per_component": 20,
        },
        "regimes": [{"name": f"literal_{i}"} for i in range(14)],
        "controls": {
            "draws": 999,
            "alpha": 0.01,
            "seed": 26051901,
            "positive_seed": 26051911,
            "batch_size": 16,
            "tie_relative_tolerance": 1e-12,
        },
        "frontier": {
            "information": "receiver57_first_probe",
            "prevalences": [0.01, 0.05],
            "app_fractions": [0.25, 0.5, 0.75],
            "ato_fractions": [0.25, 0.5, 0.75],
            "lawful_fractions": [0.005, 0.05, 0.2],
            "owner_exposures": ["concentrated", "dispersed"],
            "max_cuts_per_cell": 64,
            "max_lp_calls": 4096,
            "soft_wall_seconds": 720,
            "solver_tolerance": 1e-9,
            "targets": {"recall": 0.6, "APP": 0.5, "ATO": 0.5, "FP": 0.01, "hard": 0.001, "owners": 0.05},
        },
    }


def fixture_index(protocol):
    return {
        "feature_names": list(FEATURE_NAMES),
        "roots": protocol["world"]["roots"],
        "regime_names": [row["name"] for row in protocol["regimes"]],
        "components": [[{"family_index": int(family)} for family in np.repeat(np.arange(8), 24)] for _ in range(3)],
    }


class DiagnosticStatisticsTests(unittest.TestCase):
    def test_balanced_component_positive_has_literal_maximum(self):
        families = np.tile(np.repeat(np.arange(8), 24), (3, 1))
        groups = np.tile(np.tile(np.r_[np.ones(12), -np.ones(12)], 8), (3, 1))
        features = np.broadcast_to((groups > 0)[:, None, :, None, None], (3, 1, 192, 20, 1)).astype(np.int64)
        self.assertAlmostEqual(source_statistics(features, families, groups), 13.564659966250536, places=12)

    def test_position_positive_has_literal_maximum(self):
        labels = np.broadcast_to(np.r_[np.zeros(16), np.ones(4)], (3, 192, 20))
        features = labels[:, None, :, :, None].astype(np.int64)
        self.assertAlmostEqual(position_statistics(features, labels), 60.398675482166, places=12)

    def test_probability_boundaries_and_ties_are_conservative(self):
        self.assertEqual(monte_carlo_p(1, np.r_[np.ones(9), np.zeros(990)]), 0.01)
        self.assertEqual(monte_carlo_p(1, np.r_[np.ones(10), np.zeros(989)]), 0.011)
        self.assertEqual(monte_carlo_p(0, np.zeros(999)), 1)
        self.assertEqual(monte_carlo_p(1, np.r_[1 - 5e-13, np.zeros(998)]), 0.002)

    def test_large_integer_centering_retains_one_minor_unit(self):
        families = np.tile(np.repeat(np.arange(8), 24), (3, 1))
        groups = np.tile(np.tile(np.r_[np.ones(12), -np.ones(12)], 8), (3, 1))
        features = np.broadcast_to(
            (2**62 + (groups > 0).astype(np.int64))[:, None, :, None, None], (3, 1, 192, 20, 1)
        ).copy()
        self.assertAlmostEqual(source_statistics(features, families, groups), 13.564659966250536, places=12)

    def test_invalid_missing_values_and_unbalanced_groups_fail(self):
        families = np.tile(np.repeat(np.arange(8), 24), (3, 1))
        features = np.zeros((3, 1, 192, 20, 1), dtype=np.int64)
        with self.assertRaisesRegex(ValueError, "balanced"):
            source_statistics(features, families, np.ones((3, 192)))
        features[0, 0, 0, 0, 0] = -2
        with self.assertRaisesRegex(ValueError, "minus_one"):
            position_statistics(features, np.zeros((3, 192, 20)))

    def test_randomization_preserves_exchangeability_and_detects_fixed_positive_controls(self):
        families = np.repeat(np.arange(8), 24)[None, :]
        features = np.zeros((1, 1, 192, 20, 1), dtype=np.int64)
        settings = {
            "draws": 999,
            "alpha": 0.01,
            "seed": 26059901,
            "positive_seed": 26059911,
            "batch_size": 16,
            "tie_relative_tolerance": 1e-12,
        }
        summary, arrays = diagnostic_panels(features, families, settings)
        self.assertEqual(summary["panels"]["null_source"]["p"], 1)
        self.assertLessEqual(summary["panels"]["positive_source"]["p"], 0.01)
        self.assertLessEqual(summary["panels"]["positive_position"]["p"], 0.01)
        self.assertAlmostEqual(summary["panels"]["positive_source"]["observed"], 13.564659966250536, places=12)
        self.assertAlmostEqual(summary["panels"]["positive_position"]["observed"], 60.398675482166, places=12)
        self.assertTrue(np.all(arrays["null_source_assignments"].reshape(1000, 1, 8, 24).sum(axis=-1) == 0))
        self.assertTrue(np.all(arrays["null_position_assignments"].sum(axis=-1) == 4))
        repeated, again = diagnostic_panels(features, families, settings)
        self.assertEqual(summary, repeated)
        for name in arrays:
            np.testing.assert_array_equal(arrays[name], again[name])


class FrontierArithmeticTests(unittest.TestCase):
    def test_shared_owner_randomness_is_not_independent_actions(self):
        self.assertEqual(
            dispersed_owner_cost([Fraction(1, 200), Fraction(199, 200)], [Fraction(1, 100), Fraction(1, 100)]),
            Fraction(1, 100),
        )
        self.assertEqual(
            dispersed_owner_cost([Fraction(1, 200), Fraction(199, 200)], [Fraction(1, 2), 0]),
            (1 - Fraction(199, 200) ** 20) / 2,
        )
        self.assertAlmostEqual(
            float(dispersed_owner_cost([Fraction(1, 200), Fraction(199, 200)], [1, 0])), 0.09538951972538245, places=14
        )

    def test_one_public_class_has_one_over_sixty_quality_ceiling(self):
        result = conditional_frontier([[1]], [[1]], [[1]], "concentrated")
        self.assertEqual(result["status"], "ruled_out")
        self.assertAlmostEqual(float(Fraction(result["upper"])), 1 / 60, places=12)
        self.assertEqual(result["verification"]["hard"], ["0"])

    def test_exact_false_intervention_boundary_and_perturbation(self):
        fraud = [[Fraction(3, 5), Fraction(2, 5)]]
        boundary = conditional_frontier(fraud, fraud, [[Fraction(1, 100), Fraction(99, 100)]], "concentrated")
        self.assertEqual(boundary["status"], "not_ruled_out")
        self.assertEqual(boundary["verification"]["recall"], ["3/5"])
        self.assertEqual(boundary["verification"]["FP"], ["1/100"])
        failed = conditional_frontier(fraud, fraud, [[Fraction(101, 10000), Fraction(9899, 10000)]], "concentrated")
        self.assertEqual(failed["status"], "ruled_out")
        self.assertAlmostEqual(float(Fraction(failed["upper"])), 100 / 101, places=12)

    def test_owner_exposure_changes_the_conditional_bound(self):
        fraud = [[Fraction(3, 4), Fraction(1, 4)]]
        lawful = [[Fraction(1, 200), Fraction(199, 200)]]
        self.assertEqual(conditional_frontier(fraud, fraud, lawful, "concentrated")["status"], "not_ruled_out")
        result = conditional_frontier(fraud, fraud, lawful, "dispersed")
        self.assertEqual(result["status"], "ruled_out")
        self.assertAlmostEqual(float(Fraction(result["upper"])) * 0.6, 0.39312494819094396, places=11)

    def test_saved_witness_reconstructs_exact_disperse_dual_certificate(self):
        fraud = [[Fraction(3, 4), Fraction(1, 4)]]
        lawful = [[Fraction(1, 200), Fraction(199, 200)]]
        result = conditional_frontier(fraud, fraud, lawful, "dispersed")
        actions = list(map(Fraction, result["verification"]["actions"]))
        self.assertEqual(dispersed_owner_cost(lawful[0], actions), Fraction(result["verification"]["owners"][0]))
        rows = [
            [-Fraction(3, 4), -Fraction(1, 4), target] for target in (Fraction(3, 5), Fraction(1, 2), Fraction(1, 2))
        ]
        rhs = [Fraction(), Fraction(), Fraction(), Fraction(1, 100)]
        rows.append([Fraction(1, 200), Fraction(199, 200), Fraction()])
        for cut in result["owner_cuts"]:
            self.assertEqual(cut["root"], 0)
            self.assertEqual(sorted(cut["order"]), [0, 1])
            gradient, cumulative = [Fraction(), Fraction()], Fraction()
            previous = Fraction()
            for index in cut["order"]:
                cumulative += lawful[0][index]
                gradient[index] = cumulative**20 - previous
                previous = cumulative**20
            rows.append(gradient + [Fraction()])
            rhs.append(Fraction(1, 20))
        dual = list(map(Fraction, result["dual_multipliers"]))
        self.assertEqual(len(dual), len(rows))
        residual = [Fraction(), Fraction(), Fraction(1)]
        bound = Fraction()
        for row, right, multiplier in zip(rows, rhs, dual, strict=True):
            self.assertGreaterEqual(multiplier, 0)
            bound += right * multiplier
            residual = [left - coefficient * multiplier for left, coefficient in zip(residual, row, strict=True)]
        bound += sum(max(Fraction(), value) * upper for value, upper in zip(residual, (1, 1, 2), strict=True))
        self.assertEqual(bound, Fraction(result["upper"]))
        self.assertLess(bound, 1)

    def test_prevalence_does_not_change_conditional_targets_and_limit_is_unresolved(self):
        first = conditional_frontier([[1]], [[1]], [[1]], "concentrated", prevalence=0.01)
        second = conditional_frontier([[1]], [[1]], [[1]], "concentrated", prevalence=0.05)
        self.assertEqual((first["status"], first["upper"]), (second["status"], second["upper"]))
        budget = FrontierBudget(max_lp_calls=0)
        limited = conditional_frontier([[1]], [[1]], [[1]], "concentrated", budget=budget)
        self.assertEqual((limited["status"], limited["reason"], budget.lp_calls), ("unresolved", "max_lp_calls", 0))

    def test_identical_public_classes_share_actions_across_roots(self):
        result = conditional_frontier([[1, 0], [0, 1]], [[1, 0], [0, 1]], [[0, 1], [1, 0]], "concentrated")
        self.assertEqual(result["status"], "ruled_out")
        self.assertAlmostEqual(float(Fraction(result["upper"])), 1 / 60, places=12)

    def test_cut_and_soft_time_limits_remain_unresolved(self):
        fraud, lawful = [[Fraction(3, 4), Fraction(1, 4)]], [[Fraction(1, 200), Fraction(199, 200)]]
        cut = conditional_frontier(fraud, fraud, lawful, "dispersed", max_cuts=0)
        self.assertEqual((cut["status"], cut["reason"]), ("unresolved", "max_cuts_per_cell"))
        timed = conditional_frontier(fraud, fraud, lawful, "concentrated", budget=FrontierBudget(soft_wall_seconds=0))
        self.assertEqual(
            (timed["status"], timed["reason"], timed["solver_calls"]), ("unresolved", "soft_wall_seconds", 0)
        )

    def test_limit_keeps_last_dual_separate_from_unsolved_new_owner_cuts(self):
        result = conditional_frontier(
            [[Fraction(3, 4), Fraction(1, 4)]],
            [[Fraction(3, 4), Fraction(1, 4)]],
            [[Fraction(1, 200), Fraction(199, 200)]],
            "dispersed",
            budget=FrontierBudget(max_lp_calls=1),
        )
        self.assertEqual((result["status"], result["reason"]), ("unresolved", "max_lp_calls"))
        self.assertGreater(len(result["owner_cuts"]), 0)
        self.assertEqual(result["dual_owner_cut_count"], 0)
        self.assertEqual(len(result["dual_multipliers"]), 4)


class StageContractTests(unittest.TestCase):
    def test_frozen_schema_rejects_order_dtype_shape_unknown_and_private_array_keys(self):
        protocol = fixture_protocol()
        features = np.broadcast_to(np.int64(0), (3, 14, 192, 20, 57))
        index = fixture_index(protocol)
        self.assertEqual(validate_source_inputs(features, index, protocol).shape, (3, 192))
        with self.assertRaises(ValueError):
            validate_source_inputs(features, index | {"feature_names": list(reversed(FEATURE_NAMES))}, protocol)
        with self.assertRaises(ValueError):
            validate_source_inputs(np.zeros((1, 1, 1, 1, 1)), index, protocol)
        with self.assertRaises(ValueError):
            validate_source_inputs(np.zeros((1, 1, 1, 1, 1), dtype=np.int64), index, protocol)
        with self.assertRaises(ValueError):
            validate_source_inputs(np.broadcast_to(np.int64(-2), features.shape), index, protocol)
        bad = fixture_index(protocol)
        bad["components"][0][0]["family_index"] = True
        with self.assertRaises(ValueError):
            validate_source_inputs(features, bad, protocol)

    def test_control_save_readback_and_failed_input_never_report_passed(self):
        CHECKS.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix="literal-controls-", dir=CHECKS))
        saved = save_control_results(
            output,
            {"passed": True, "panels": {"literal": {"p": 0.5}}},
            {"literal": np.array([0, 1], dtype=np.int8)},
            {},
        )
        self.assertEqual(saved["status"], "passed")
        self.assertEqual(json.loads((output / "controls/summary.json").read_text(encoding="utf-8")), saved)
        with np.load(output / "controls/panels.npz", allow_pickle=False) as arrays:
            np.testing.assert_array_equal(arrays["literal"], [0, 1])
        before = (output / "controls/panels.npz").read_bytes()
        with self.assertRaises(FileExistsError):
            save_control_results(output, {"passed": False}, {"literal": np.array([99])}, {})
        self.assertEqual((output / "controls/panels.npz").read_bytes(), before)
        failed = Path(tempfile.mkdtemp(prefix="literal-input-failure-", dir=CHECKS))
        result = controls_stage(failed, fixture_protocol())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(json.loads((failed / "controls/summary.json").read_text(encoding="utf-8"))["status"], "failed")

    def test_extra_archive_metadata_is_rejected_and_frontier_failure_is_saved(self):
        CHECKS.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix="literal-private-array-", dir=CHECKS))
        sources = output / "sources"
        sources.mkdir()
        protocol = fixture_protocol()
        (sources / "source_index.json").write_text(json.dumps(fixture_index(protocol)), encoding="utf-8")
        np.savez_compressed(sources / "features.npz", features=np.zeros((1,), dtype=np.int64), fraud=np.array([1]))
        rejected = controls_stage(output, protocol)
        self.assertEqual(rejected["status"], "failed")
        self.assertIn("features_archive_keys_required", rejected["reason"])
        frontier = frontier_stage(output, protocol)
        self.assertEqual(frontier["status"], "failed")
        self.assertEqual(json.loads((output / "frontier/result.json").read_text(encoding="utf-8"))["status"], "failed")

    def test_all_756_cells_are_retained_when_budget_is_closed(self):
        protocol = fixture_protocol()
        features = np.broadcast_to(np.int64(0), (3, 14, 192, 57))
        families = np.tile(np.repeat(np.arange(8), 24), (3, 1))
        result = frontier_tables(features, families, protocol, budget=FrontierBudget(max_lp_calls=0))
        self.assertEqual(len(result["cells"]), 756)
        self.assertTrue(
            all(row["status"] == "unresolved" and row["reason"] == "max_lp_calls" for row in result["cells"])
        )
        self.assertTrue(all(row["prevalences"] == [0.01, 0.05] for row in result["cells"]))
        self.assertEqual(result["solver_calls"], 0)
        self.assertEqual(result["class_counts"], [1] * 14)

    def test_unknown_and_zero_are_distinct_first_probe_signatures(self):
        features = np.zeros((3, 14, 192, 57), dtype=np.int64)
        features[:, :, 0, 3] = -1
        result = frontier_tables(
            features,
            np.tile(np.repeat(np.arange(8), 24), (3, 1)),
            fixture_protocol(),
            budget=FrontierBudget(max_lp_calls=0),
        )
        self.assertEqual(result["class_counts"], [2] * 14)


if __name__ == "__main__":
    unittest.main()
