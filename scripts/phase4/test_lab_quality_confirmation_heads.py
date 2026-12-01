"""The confirmation router uses only public status and head-local training."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, clone
from sklearn.dummy import DummyClassifier
from sklearn.exceptions import NotFittedError

from scripts.phase4.lab_quality_confirmation_heads import ConfirmationHeadsClassifier


def matrix(statuses):
    rows = np.zeros((len(statuses), 85), dtype=np.float64)
    for row, status in zip(rows, statuses, strict=True):
        row[61 + status] = 1.0
    return rows


class CountingClassifier(ClassifierMixin, BaseEstimator):
    fit_calls = 0

    def fit(self, x, y, sample_weight=None):
        type(self).fit_calls += 1
        self.classes_ = np.array([0, 1])
        return self

    def predict_proba(self, x):
        return np.tile([0.5, 0.5], (len(x), 1))


class ConfirmationHeadsTest(unittest.TestCase):
    def test_weighted_heads_return_one_positive_score_in_original_row_order(self):
        x = matrix([0, 1, 0, 2])
        x[[0, 2], 0] = np.nan
        x[[1, 3], 1] = np.nan
        y = np.array([0, 0, 1, 1])
        weights = np.array([1.0, 3.0, 3.0, 1.0])
        base = DummyClassifier(strategy="prior")
        model = ConfirmationHeadsClassifier(base)

        self.assertIs(model.fit(x, y, sample_weight=weights), model)
        probabilities = model.predict_proba(x)

        self.assertEqual(probabilities.shape, (4, 2))
        np.testing.assert_allclose(probabilities[:, 1], [0.75, 0.25, 0.75, 0.25])
        np.testing.assert_allclose(probabilities.sum(axis=1), 1)
        self.assertEqual(model.verified_head_.named_steps["observed_columns"].retained_indices_[0], 1)
        self.assertEqual(model.other_head_.named_steps["observed_columns"].retained_indices_[0], 0)
        self.assertIsNot(model.verified_head_.named_steps["classifier"], base)
        self.assertIsNot(model.other_head_.named_steps["classifier"], base)

    def test_both_heads_must_have_effective_binary_labels_before_any_classifier_fit(self):
        x = matrix([0, 0, 1, 2])
        CountingClassifier.fit_calls = 0
        for y, weights in (
            ([0, 1, 0, 0], [1, 1, 1, 1]),
            ([0, 1, 0, 1], [1, 1, 1, 0]),
        ):
            with self.subTest(y=y, weights=weights):
                model = ConfirmationHeadsClassifier(CountingClassifier())
                with self.assertRaisesRegex(ValueError, "other.*both observed classes"):
                    model.fit(x, y, sample_weight=weights)
                self.assertEqual(CountingClassifier.fit_calls, 0)
        model = ConfirmationHeadsClassifier(CountingClassifier()).fit(
            x,
            [0, 1, 0, 1],
            sample_weight=[1, 1, 1, 1],
        )
        self.assertEqual(CountingClassifier.fit_calls, 2)
        self.assertEqual(model.predict_proba(x).shape, (4, 2))

    def test_empty_head_and_invalid_labels_or_weights_fail_before_fit(self):
        x = matrix([0, 0, 1, 2])
        CountingClassifier.fit_calls = 0
        cases = (
            (matrix([1, 2, 3, 1]), [0, 1, 0, 1], [1, 1, 1, 1]),
            (x, [0, 1, 0, 2], [1, 1, 1, 1]),
            (x, [0, 1, 0, 1], [1, 1, -1, 1]),
            (x, [0, 1, 0, 1], [1, 1, np.inf, 1]),
            (x, [0, 1, 0, 1], [1, 1, 1]),
        )
        for rows, labels, weights in cases:
            with self.subTest(labels=labels, weights=weights), self.assertRaises(ValueError):
                ConfirmationHeadsClassifier(CountingClassifier()).fit(rows, labels, sample_weight=weights)
            self.assertEqual(CountingClassifier.fit_calls, 0)

    def test_rejects_bad_schema_and_status_at_fit_and_prediction(self):
        x = matrix([0, 0, 1, 2])
        y = [0, 1, 0, 1]
        for bad in (
            np.zeros((4, 84)),
            np.zeros((4, 86)),
            np.zeros((4, 85)),
            np.column_stack([x[:, :62], np.ones(4), x[:, 62:]]),
        ):
            with self.subTest(shape=bad.shape), self.assertRaises(ValueError):
                ConfirmationHeadsClassifier(DummyClassifier()).fit(bad, y)
        invalid = x.copy()
        invalid[0, 61:65] = [0.5, 0.5, 0, 0]
        with self.assertRaisesRegex(ValueError, "exactly one valid status"):
            ConfirmationHeadsClassifier(DummyClassifier()).fit(invalid, y)
        model = ConfirmationHeadsClassifier(DummyClassifier())
        with self.assertRaises(NotFittedError):
            model.predict_proba(x)
        model.fit(x, y)
        with self.assertRaisesRegex(ValueError, "85-column"):
            model.predict_proba(x[:, :-1])
        with self.assertRaisesRegex(ValueError, "exactly one valid status"):
            model.predict_proba(invalid)

    def test_joblib_reload_and_sklearn_clone_preserve_head_routing(self):
        x = matrix([0, 3, 1, 0, 2, 1])
        y = [0, 0, 0, 1, 1, 1]
        weights = [1, 3, 3, 3, 1, 1]
        model = ConfirmationHeadsClassifier(DummyClassifier(strategy="prior"))
        model.fit(x, y, sample_weight=weights)
        expected = model.predict_proba(x[[5, 0, 4, 1, 3, 2]])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "confirmation-heads.joblib"
            joblib.dump(model, path)
            loaded = joblib.load(path)
            np.testing.assert_array_equal(loaded.predict_proba(x[[5, 0, 4, 1, 3, 2]]), expected)
        fresh = clone(model)
        self.assertFalse(hasattr(fresh, "verified_head_"))
        np.testing.assert_array_equal(fresh.fit(x, y, sample_weight=weights).predict_proba(x), model.predict_proba(x))


if __name__ == "__main__":
    unittest.main()
