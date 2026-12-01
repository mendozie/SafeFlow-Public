import unittest

import numpy as np

from scripts.phase4.event_v2_reporting import aggregate_families, endpoint_table, owner_statistics, paired_bootstrap


class ReportingTests(unittest.TestCase):
    def fixture(self):
        data = dict(
            owner=np.repeat([0, 1, 2], 3),
            position=np.tile([0, 1, 2], 3),
            time_days=np.tile([1.0, 2.0, 3.0], 3),
            y=np.array([1, 1, 0, 1, 1, 0, 0, 0, 0], bool),
            case=np.array([0, 0, -1, 1, 1, -1, -1, -1, -1]),
            scenario=np.array([1, 1, 0, 2, 2, 0, 0, 0, 0]),
            eligible=np.array([1, 1, 1, 0, 1, 1, 1, 1, 0], bool),
            response=np.zeros(9, np.int8),
            delay=np.zeros(9, np.int16),
            funding=np.zeros(9, np.int8),
        )
        metadata = dict(
            owner_diagnostics=[
                dict(owner=0, private_scenario="app", app_shift=False, baseline_urgent=True, phase_slots=[0, 1, 2]),
                dict(owner=1, private_scenario="ato", app_shift=None, baseline_urgent=False, phase_slots=[0, 1, 2]),
                dict(owner=2, private_scenario="lawful", app_shift=None, baseline_urgent=True, phase_slots=[0, 1, 2]),
            ]
        )
        return data, metadata

    def test_later_only_ineligible_fraud_and_lawful_owner_denominators_are_explicit(self):
        data, metadata = self.fixture()
        action = np.array([0, 1, 0, 0, 0, 1, 1, 0, 0], np.int8)
        table = endpoint_table(data, action, metadata, np.linspace(0, 1, 9))
        self.assertEqual(table["cases"]["total"], 2)
        self.assertEqual(table["cases"]["first_detected"], 0)
        self.assertEqual(table["cases"]["later_only"], 1)
        self.assertEqual(table["cases"]["fully_missed"], 1)
        self.assertEqual(table["fraud"]["rows"], 4)
        self.assertEqual(table["fraud"]["ineligible_missed"], 1)
        urgent = table["lawful_cohorts"]["urgent"]
        self.assertEqual(urgent["eligible_rows"], 2)
        self.assertEqual(urgent["false_interventions"], 1)
        self.assertEqual(urgent["false_intervention_per1000"], 500)
        self.assertEqual(urgent["active_owners"], 1)
        self.assertEqual(table["lawful_cohorts"]["fraud_owner_lawful_rows"]["false_interventions"], 1)
        self.assertIsNone(table["lawful_cohorts"]["regular"]["false_intervention_per1000"])
        self.assertEqual(table["app_cross_cells"]["no_shift_urgent"]["fraud_rows"], 2)
        self.assertEqual(table["app_cross_cells"]["no_shift_urgent"]["detected"], 1)
        self.assertIsNone(table["app_cross_cells"]["shift_regular"]["recall"])

    def test_paired_owner_bootstrap_retains_case_dependence_and_marks_empty_denominators(self):
        data, metadata = self.fixture()
        action_a = np.array([0, 1, 0, 0, 0, 0, 0, 0, 0], np.int8)
        action_b = np.array([1, 1, 0, 0, 0, 0, 0, 0, 0], np.int8)
        weights = np.array([[3, 0, 0], [0, 0, 3], [1, 1, 1]], np.int16)
        statistics = {
            name: owner_statistics(data, action, metadata) for name, action in (("A", action_a), ("B", action_b))
        }
        result = paired_bootstrap(statistics, weights)
        delta = result["delta_B_minus_A"]["early_case_recall"]
        self.assertEqual(delta["invalid_draws"], 1)
        self.assertEqual(delta["valid_draws"], 2)
        self.assertEqual(delta["point"], 0.5)
        self.assertGreater(delta["interval"][0], 0)
        empty = result["intervals"]["A"]["lawful_regular_fp_per1000"]
        self.assertIsNone(empty["point"])
        self.assertIsNone(empty["interval"])
        self.assertEqual(empty["invalid_draws"], 3)
        np.testing.assert_array_equal(
            result["draws"]["A"][:, result["endpoint_names"].index("early_case_recall")], [0, np.nan, 0]
        )

    def test_family_macro_deltas_keep_equal_weights_and_do_not_drop_empty_families(self):
        data, metadata = self.fixture()
        weights = np.array([[1, 1, 1], [0, 0, 3]], np.int16)
        no_action = np.zeros(9, np.int8)
        detected = np.array([1, 1, 0, 0, 0, 0, 0, 0, 0], np.int8)
        result = paired_bootstrap(
            {"A": owner_statistics(data, no_action, metadata), "B": owner_statistics(data, detected, metadata)}, weights
        )
        aggregate = aggregate_families([result, result, result])
        self.assertEqual(aggregate["delta_B_minus_A"]["recall"]["point"], 0.5)
        self.assertEqual(aggregate["delta_B_minus_A"]["recall"]["invalid_draws"], 1)
        self.assertIsNone(aggregate["intervals"]["B"]["lawful_regular_fp_per1000"]["point"])
        with self.assertRaisesRegex(ValueError, "three_complete_families_required"):
            aggregate_families([result, result])

    def test_private_scenario_join_cannot_silently_mislabel_app_owner(self):
        data, metadata = self.fixture()
        metadata["owner_diagnostics"][0].update(private_scenario="ato", app_shift=None)
        with self.assertRaisesRegex(ValueError, "private_truth_alignment_required"):
            endpoint_table(data, np.zeros(9, np.int8), metadata)

    def test_bootstrap_requires_integer_multiplicities_of_all_owners(self):
        data, metadata = self.fixture()
        stats = owner_statistics(data, np.zeros(9, np.int8), metadata)
        for weights in (np.array([[0.5, 0.5, 2.0]]), np.array([[1, 1, 0]])):
            with self.subTest(weights=weights), self.assertRaisesRegex(ValueError, "owner_weights_alignment_required"):
                paired_bootstrap({"A": stats, "B": stats}, weights)

    def test_one_empty_family_is_not_dropped_from_macro_cohort_interval(self):
        data, metadata = self.fixture()
        weights = np.array([[1, 1, 1], [0, 0, 3]], np.int16)
        action = np.zeros(9, np.int8)
        empty = paired_bootstrap({name: owner_statistics(data, action, metadata) for name in ("A", "B")}, weights)
        metadata["owner_diagnostics"][2]["baseline_urgent"] = False
        valid = paired_bootstrap({name: owner_statistics(data, action, metadata) for name in ("A", "B")}, weights)
        self.assertEqual(valid["intervals"]["A"]["lawful_regular_fp_per1000"]["point"], 0)
        macro = aggregate_families([valid, valid, empty])
        endpoint = macro["intervals"]["A"]["lawful_regular_fp_per1000"]
        self.assertIsNone(endpoint["point"])
        self.assertIsNone(endpoint["interval"])
        self.assertEqual(endpoint["invalid_draws"], 2)

    def test_case_first_decision_uses_chronology_and_owner_order_must_match_for_pair(self):
        data, metadata = self.fixture()
        action = np.array([1, 0, 0, 0, 1, 0, 0, 0, 0], np.int8)
        before = endpoint_table(data, action, metadata)
        permutation = np.arange(9)[::-1]
        shuffled = {name: values[permutation] for name, values in data.items()}
        self.assertEqual(before["cases"], endpoint_table(shuffled, action[permutation], metadata)["cases"])
        stats = owner_statistics(data, action, metadata)
        different = dict(stats, owners=stats["owners"][::-1])
        with self.assertRaisesRegex(ValueError, "paired_owner_alignment_required"):
            paired_bootstrap({"A": stats, "B": different}, np.array([[1, 1, 1]], np.int16))


if __name__ == "__main__":
    unittest.main()
