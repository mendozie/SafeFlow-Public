"""Software fixtures only: no project datasets and no research candidate fits."""

import unittest
from io import BytesIO

import joblib
import numpy as np
from sklearn.base import clone

from scripts.phase4.lab_quality_cycle14_pauc import LinearTailClassifier, linear_value_gradient


class TailObjectiveTests(unittest.TestCase):
    def test_train_only_weighted_imputation_and_reload_are_deterministic(self):
        x = np.array([[1, np.nan, np.nan], [3, 4, np.nan], [5, 6, np.nan], [999, 999, 999]])
        y, weights = [0, 1, 1, 0], [1, 1, 2, 0]
        template = LinearTailClassifier(steps=7)
        model = clone(template).fit(x, y, sample_weight=weights)
        repeated = clone(template).fit(x, y, sample_weight=weights)
        np.testing.assert_allclose(model.mean_, [3.5, 16 / 3, 0])
        np.testing.assert_allclose(model.scale_, [np.sqrt(2.75), np.sqrt(2 / 3), 1])
        before = model.mean_.copy()
        query = [[2, np.nan, 123], [3, 5, -456]]
        probabilities = model.predict_proba(query)
        np.testing.assert_array_equal(probabilities, repeated.predict_proba(query))
        np.testing.assert_array_equal(model.mean_, before)
        np.testing.assert_array_equal(probabilities.sum(axis=1), [1, 1])
        buffer = BytesIO()
        joblib.dump(model, buffer)
        buffer.seek(0)
        reloaded = joblib.load(buffer)
        np.testing.assert_array_equal(probabilities, reloaded.predict_proba(query))
        np.testing.assert_array_equal(model.decision_function(query), reloaded.decision_function(query))
        self.assertEqual(model.get_params(), template.get_params())

    def test_full_tail_matches_explicit_pair_reference_with_zero_weight_rows(self):
        x = np.array([[2, 1], [1, 3], [0, 2], [3, 0], [999, 999]])
        y, weights = np.array([1, 1, 0, 0, 0]), np.array([2, 1, 3, 1, 0])
        coef = np.array([0.2, -0.1, 0.9])
        expected_value, expected_gradient = 0.0, np.zeros(3)
        for p in (0, 1):
            for n in (2, 3):
                mass = weights[p] / 3 * weights[n] / 4
                residual = max(0, 1 + (x[n] - x[p]) @ coef[:-1])
                expected_value += mass * residual**2
                expected_gradient[:-1] += 2 * mass * residual * (x[n] - x[p])
        value, gradient = linear_value_gradient(coef, x, y, weights, alpha=1, l2=0)
        self.assertAlmostEqual(value, expected_value)
        np.testing.assert_allclose(gradient, expected_gradient, atol=1e-12)

    def test_invalid_objective_shapes_labels_and_weights_fail_closed(self):
        valid = dict(parameters=[0, 0], X=[[1], [2]], y=[0, 1])
        for override in (
            {"parameters": [0]},
            {"parameters": [np.inf, 0]},
            {"X": [[np.nan], [2]]},
            {"X": [1, 2]},
            {"y": [0, 2]},
            {"y": [0]},
            {"sample_weight": [-1, 1]},
            {"sample_weight": [0, 1]},
            {"sample_weight": [1, np.inf]},
            {"alpha": 0},
            {"alpha": np.nan},
            {"l2": -1},
            {"objective": "pairlogit"},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                linear_value_gradient(**(valid | override))
        for kwargs in ({"steps": 0}, {"learning_rate": np.inf}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                LinearTailClassifier(**kwargs).fit([[1], [2]], [0, 1])
        with self.assertRaises(ValueError):
            LinearTailClassifier().fit([[np.inf], [2]], [0, 1])

    def test_prediction_rejects_infinity_width_and_preserves_large_margin_order(self):
        model = LinearTailClassifier(steps=3).fit([[-1], [1]], [0, 1])
        for query in ([[np.inf]], [[1, 2]]):
            with self.assertRaises(ValueError):
                model.predict_proba(query)
        scores = model.predict_proba([[100000], [200000]])[:, 1]
        self.assertGreater(scores[1], scores[0])
        np.testing.assert_allclose(scores, np.arctan(model.decision_function([[100000], [200000]])) / np.pi + 0.5)

    def test_tiny_software_fit_learns_order_without_mutating_data(self):
        x = np.array([[-2.0, np.nan], [-1.0, np.nan], [1.0, np.nan], [2.0, np.nan]])
        original = x.copy()
        for objective in ("pauc", "logistic"):
            model = LinearTailClassifier(objective=objective, steps=12).fit(x, [0, 0, 1, 1])
            scores = model.decision_function(x)
            self.assertGreater(scores[2], scores[1])
            self.assertLess(model.training_objective_, model.objective_history_[0])
            np.testing.assert_array_equal(x, original)

    def test_fractional_weighted_tail_matches_hand_calculation(self):
        value, gradient = linear_value_gradient(
            [0.5, 0], [[2], [3], [0], [1]], [1, 1, 0, 0], [1, 3, 1, 3], alpha=0.875, l2=0
        )
        self.assertAlmostEqual(value, 3 / 56)
        np.testing.assert_allclose(gradient, [-3 / 14, 0], atol=1e-14)

    def test_numerical_gradient_of_both_objectives_away_from_rank_ties(self):
        x = np.array([[1.2, 0.3], [2.1, -0.4], [-0.3, 0.9], [0.7, 1.1], [0.9, -0.8]])
        y, weights = [1, 1, 0, 0, 0], [2, 1, 1, 3, 2]
        parameters = np.array([0.3, -0.2, 0.1])
        for objective in ("pauc", "logistic"):
            kwargs = dict(objective=objective, alpha=0.4, l2=0.07)
            _, gradient = linear_value_gradient(parameters, x, y, weights, **kwargs)
            numeric = []
            for index in range(len(parameters)):
                delta = np.zeros_like(parameters)
                delta[index] = 1e-6
                high = linear_value_gradient(parameters + delta, x, y, weights, **kwargs)[0]
                low = linear_value_gradient(parameters - delta, x, y, weights, **kwargs)[0]
                numeric.append((high - low) / 2e-6)
            np.testing.assert_allclose(gradient, numeric, atol=1e-8)

    def test_tied_tiny_tail_is_permutation_invariant_subgradient(self):
        x, y, weights = np.array([[2.0], [0.0], [1.0]]), np.array([1, 0, 0]), np.array([1, 2, 1])
        value, gradient = linear_value_gradient([0, 0], x, y, weights, alpha=0.005, l2=0)
        self.assertAlmostEqual(value, 1)
        np.testing.assert_allclose(gradient, [-10 / 3, 0])
        perm = [2, 0, 1]
        permuted = linear_value_gradient([0, 0], x[perm], y[perm], weights[perm], alpha=0.005, l2=0)
        self.assertAlmostEqual(permuted[0], value)
        np.testing.assert_allclose(permuted[1], gradient)
        for coef in (-0.01, 0.01):
            actual = linear_value_gradient([coef, 0], x, y, weights, alpha=0.005, l2=0)[0]
            self.assertGreaterEqual(actual + 1e-12, value + gradient[0] * coef)

    def test_logistic_hand_value_and_gradient(self):
        value, gradient = linear_value_gradient([0, 0], [[2], [0]], [1, 0], objective="logistic", l2=0)
        self.assertAlmostEqual(value, np.log(2))
        np.testing.assert_allclose(gradient, [-0.5, 0])

    def test_hand_computed_tail_squared_hinge_and_regularization(self):
        value, gradient = linear_value_gradient([0.5, 0.7], [[2], [3], [0], [1]], [1, 1, 0, 0], alpha=0.5, l2=0.2)
        self.assertAlmostEqual(value, 0.15)
        np.testing.assert_allclose(gradient, [-0.4, 0.0], atol=1e-15)


if __name__ == "__main__":
    unittest.main()
