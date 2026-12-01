import json
import random
import unittest

import numpy as np

from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES
from scripts.phase4.event_v2_control import (
    panel_contract,
    position_leakage_fixture,
    random_assignment,
    run_control,
    run_position_control,
)


def public_fixture(owners=80):
    rows = owners * 20
    return {
        "X_prefix179": np.zeros((rows, len(PREFIX_FEATURE_NAMES))),
        "owner": np.repeat(np.arange(owners), 20),
        "position": np.tile(np.arange(20), owners),
        "time_days": np.tile(np.arange(20), owners).astype(float),
        "account": np.zeros(rows),
        "eligible": np.ones(rows),
        "response": np.zeros(rows),
        "delay": np.ones(rows),
        "funding": np.zeros(rows),
    }


class ControlTests(unittest.TestCase):
    def test_assignment_has_exact_owner_cases_and_three_uniform_slot_draws(self):
        labels = random_assignment(400, 0.05, 149001)
        self.assertEqual(labels.dtype, np.dtype(bool))
        self.assertEqual(labels.shape, (400, 20))
        self.assertEqual(int(labels.sum()), 399)  # round(400*20*.05/3) cases, three each.
        self.assertTrue(np.isin(labels.sum(axis=1), (0, 3)).all())
        self.assertTrue(labels.any(axis=0).all())
        np.testing.assert_array_equal(labels, random_assignment(400, 0.05, 149001))
        self.assertFalse(np.array_equal(labels, random_assignment(400, 0.05, 149002)))

    def test_fixed_position_positive_fixture_cannot_pass(self):
        public = public_fixture()
        labels = np.zeros((80, 20), bool)
        labels[:, 10:13] = True
        result = run_control({1: public}, {(1, 0.15): labels}, draws=99)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["p_value"], 0.01)
        self.assertEqual(result["exceedances"], 0)
        self.assertTrue(result["position_coverage_issues"])

    def test_fixed_schema_rejects_unknown_account_code(self):
        public = public_fixture()
        public["account"][0] = 9
        with self.assertRaisesRegex(ValueError, "ancillary_domain_contract_mismatch"):
            run_control({1: public}, {(1, 0.15): random_assignment(80, 0.15, 1)}, draws=99)

    def test_joint_panel_uses_all_prefix_columns_and_never_world_truth(self):
        worlds = {1: public_fixture(), 2: public_fixture()}
        assignments = {(seed, 0.15): random_assignment(80, 0.15, seed) for seed in worlds}
        labels = assignments[(2, 0.15)]
        worlds[2]["X_prefix179"][:, -1] = labels.reshape(-1)
        # Field agrees perfectly with supplied diagnostic labels: scaled KS=sqrt(240*1360/1600).
        # Other group/position statistics are bounded above by that same row count scale.
        progress = []
        result = run_control(worlds, assignments, draws=99, callback=progress.append)
        self.assertEqual(result["status"], "invalid")
        self.assertAlmostEqual(result["observed_global_max"], np.sqrt(204))
        self.assertEqual(result["p_value"], 0.01)
        self.assertEqual(len(result["groups"]), 2)
        self.assertEqual(len(result["panel_contract"]["entries"]), 365)
        self.assertEqual(len({entry["name"] for entry in panel_contract()["entries"]}), 365)
        self.assertEqual(progress[-1]["draws_done"], 99)
        self.assertEqual(result["fits"], 0)
        json.dumps(result, allow_nan=False)
        for public in worlds.values():
            public["y"] = np.ones(1600)
            public["scenario"] = np.full(1600, 2)
        again = run_control(worlds, assignments, draws=99)
        self.assertEqual(result["reference_global_maxima"], again["reference_global_maxima"])
        self.assertEqual(result["observed_global_max"], again["observed_global_max"])

    def test_missing_class_in_numeric_field_is_inconclusive_not_pass(self):
        public = public_fixture()
        labels = random_assignment(80, 0.15, 1)
        negative = np.flatnonzero(~labels.reshape(-1))[:2]
        public["X_prefix179"][:, -1] = np.nan
        public["X_prefix179"][negative, -1] = [0, 1]
        result = run_control({1: public}, {(1, 0.15): labels}, draws=99, alpha=0.001)
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(result["unsupported_entries"])
        self.assertTrue(result["reference_unsupported_entries"])

    def test_all_missing_constant_field_is_reported_without_unsupported_issue(self):
        public = public_fixture()
        public["X_prefix179"][:, -1] = np.nan
        result = run_control({1: public}, {(1, 0.15): random_assignment(80, 0.15, 1)}, draws=99, alpha=0.001)
        self.assertEqual(result["status"], "scoped_pass")
        field = result["groups"][0]["statistics"][f"feature/{PREFIX_FEATURE_NAMES[-1]}"]
        self.assertEqual(field["finite_count"], 0)
        self.assertTrue(field["constant"])
        self.assertFalse(result["unsupported_entries"])

    def test_assignment_rng_isolated_and_invalid_inputs_rejected(self):
        python_before, numpy_before = random.getstate(), np.random.get_state()
        random_assignment(80, 0.15, 1)
        self.assertEqual(python_before, random.getstate())
        numpy_after = np.random.get_state()
        self.assertEqual(numpy_before[0], numpy_after[0])
        np.testing.assert_array_equal(numpy_before[1], numpy_after[1])
        self.assertEqual(numpy_before[2:], numpy_after[2:])
        for owners, prevalence, seed in ((0, 0.01, 1), (10, 0.16, 1), (10, np.nan, 1), (10, True, 1), (10, 0.01, True)):
            with self.subTest(owners=owners, prevalence=prevalence, seed=seed), self.assertRaises(ValueError):
                random_assignment(owners, prevalence, seed)

    def test_distinct_prevalence_groups_have_separate_private_rng_streams(self):
        # These prevalences round to the same 21-case count; distinct group streams
        # still must not share the complete private assignment when seed is reused.
        left = random_assignment(80, 0.04, 1)
        right = random_assignment(80, 0.0401, 1)
        self.assertEqual(int(left.sum()), 63)
        self.assertEqual(int(right.sum()), 63)
        self.assertFalse(np.array_equal(left, right))

    def test_public_order_and_assignment_counts_are_checked(self):
        labels = random_assignment(80, 0.15, 1)
        for field in ("position", "owner"):
            public = public_fixture()
            public[field][0] = 99
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "owner_position_order_required"):
                run_control({1: public}, {(1, 0.15): labels}, draws=99)
        public = public_fixture()
        labels[0, :] = False
        labels[0, :2] = True
        with self.assertRaisesRegex(ValueError, "assignment_world_contract_mismatch"):
            run_control({1: public}, {(1, 0.15): labels}, draws=99)
        with self.assertRaisesRegex(ValueError, "boolean_owner_position_assignment_required"):
            run_control({1: public}, {(1, 0.15): labels.astype(int)}, draws=99)

    def test_registered_positive_control_helper_is_invalid(self):
        result = position_leakage_fixture(draws=99)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["p_value"], 0.01)

    def test_actual_truth_phase_leak_is_rejected_separately_from_null(self):
        public = public_fixture()
        truth = np.zeros((80, 20), bool)
        truth[:, 10:13] = True
        public["y"] = truth.reshape(-1).astype(np.int8)
        null = run_control({1: public}, {(1, 0.15): random_assignment(80, 0.15, 1)}, draws=99, alpha=0.001)
        self.assertEqual(null["status"], "scoped_pass")
        phase = run_position_control({1: public}, draws=99)
        self.assertEqual(phase["status"], "invalid")

    def test_observed_unknown_funding_is_a_valid_public_category(self):
        public = public_fixture()
        public["funding"][:] = 3
        result = run_control({1: public}, {(1, 0.15): random_assignment(80, 0.15, 1)}, draws=99, alpha=0.001)
        self.assertEqual(result["status"], "scoped_pass")

    def test_position_control_conditions_on_case_count_and_ignores_behavioral_time(self):
        labels = random_assignment(80, 0.15, 1)
        worlds = {seed: {"y": labels.copy(), "position": public_fixture()["position"]} for seed in (1, 2)}
        before = run_position_control(worlds, draws=99, alpha=0.001)
        for public in worlds.values():
            public["time_days"] = np.where(labels.reshape(-1), 0.0, 100.0)
        after = run_position_control(worlds, draws=99, alpha=0.001)
        self.assertEqual(before["status"], "scoped_pass")
        self.assertEqual(before["reference_global_maxima"], after["reference_global_maxima"])
        self.assertEqual(len(before["groups"]), 2)
        self.assertEqual(before["groups"][0]["cases"], 80)
        self.assertEqual(before["groups"][0]["positive_rows"], 240)
        json.dumps(before, allow_nan=False)
        worlds[1]["y"][0, :] = False
        worlds[1]["y"][0, :2] = True
        with self.assertRaisesRegex(ValueError, "informative_three_target_case_required"):
            run_position_control(worlds, draws=99)

    def test_report_serializes_numpy_registration_scalars(self):
        seed, prevalence = np.int64(1), np.float32(0.05)
        public = public_fixture()
        labels = random_assignment(80, prevalence, 1)
        report = run_control({seed: public}, {(seed, prevalence): labels}, draws=99, alpha=np.float32(0.01))
        json.dumps(report, allow_nan=False)
        public["y"] = labels
        phase = run_position_control({seed: public}, draws=99, alpha=np.float32(0.01))
        json.dumps(phase, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
