"""Two public confirmation-status classifier heads for a future research probe.

Input is the raw 85-column public feature matrix. Columns 61:65 are the
verified/invalid/missing/unavailable confirmation one-hot vector. Only column
61 chooses the head. Each head learns ObservedTrainingColumns on its own
train rows, then a clone of the caller's base estimator on observed labels and
the corresponding weights. One outer fit performs TWO classifier fits. The
result is one positive-class score per original row via predict_proba[:, 1];
threshold selection belongs to the caller and is shared across both heads.
"""

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, clone
from sklearn.pipeline import Pipeline
from sklearn.utils.validation import check_is_fitted

from scripts.phase2.access_development import ObservedTrainingColumns


def _matrix(x):
    matrix = np.asarray(x, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] != 85:
        raise ValueError("confirmation heads require an 85-column public matrix")
    status = matrix[:, 61:65]
    if not (np.isin(status, (0.0, 1.0)).all() and (status.sum(axis=1) == 1).all()):
        raise ValueError("confirmation columns 61:65 require exactly one valid status")
    return matrix


class ConfirmationHeadsClassifier(ClassifierMixin, BaseEstimator):
    def __init__(self, base_estimator):
        self.base_estimator = base_estimator

    def fit(self, x, y, sample_weight=None):
        matrix = _matrix(x)
        labels = np.asarray(y)
        if labels.ndim != 1 or len(labels) != len(matrix) or not np.isin(labels, (0, 1)).all():
            raise ValueError("confirmation heads require aligned observed binary labels")
        weights = (
            np.ones(len(matrix), dtype=np.float64)
            if sample_weight is None
            else np.asarray(sample_weight, dtype=np.float64)
        )
        if weights.ndim != 1 or len(weights) != len(matrix) or not np.isfinite(weights).all() or (weights < 0).any():
            raise ValueError("confirmation heads require aligned nonnegative finite weights")
        verified = matrix[:, 61] == 1.0
        for name, mask in (("verified", verified), ("other", ~verified)):
            if not mask.any() or any(weights[mask & (labels == label)].sum() <= 0 for label in (0, 1)):
                raise ValueError(f"{name} confirmation head requires both observed classes")

        def head(mask):
            pipeline = Pipeline(
                [
                    ("observed_columns", ObservedTrainingColumns()),
                    ("classifier", clone(self.base_estimator)),
                ]
            )
            pipeline.fit(matrix[mask], labels[mask], classifier__sample_weight=weights[mask])
            if not np.array_equal(pipeline.classes_, [0, 1]):
                raise ValueError("confirmation head classifier requires classes [0, 1]")
            return pipeline

        self.verified_head_ = head(verified)
        self.other_head_ = head(~verified)
        self.classes_ = np.array([0, 1])
        self.n_features_in_ = matrix.shape[1]
        return self

    def predict_proba(self, x):
        check_is_fitted(self, ("verified_head_", "other_head_"))
        matrix = _matrix(x)
        probabilities = np.empty((len(matrix), 2), dtype=np.float64)
        verified = matrix[:, 61] == 1.0
        for mask, head in ((verified, self.verified_head_), (~verified, self.other_head_)):
            if not mask.any():
                continue
            output = np.asarray(head.predict_proba(matrix[mask]), dtype=np.float64)
            if (
                output.shape != (mask.sum(), 2)
                or not np.isfinite(output).all()
                or (output < 0).any()
                or (output > 1).any()
                or not np.allclose(output.sum(axis=1), 1.0)
            ):
                raise ValueError("confirmation head returned invalid probabilities")
            probabilities[mask, :] = output
        return probabilities
