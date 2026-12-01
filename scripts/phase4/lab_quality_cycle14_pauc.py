"""Bounded weighted linear CVaR-pAUC adaptation; no research execution here.

Source: Zhu et al. (2022), equations (6)-(8), squared-hinge surrogate:
https://proceedings.mlr.press/v162/zhu22g/zhu22g.pdf

For scores s=Xw, positive weights p summing to one, and negative weights v,
let q select the largest-scoring alpha fraction of negative weight, normalized
to sum to one. The objective is
    sum_i p_i sum_j q_j [1 + s_j^- - s_i^+]_+**2 + l2/2 * ||w||**2.
q is recomputed at EVERY full-batch step. Fractional boundary mass and shared
mass across tied scores extend the paper's integer, equal-weight tail. The
top-tail distribution is a CVaR maximizer for every positive simultaneously
because squared hinge is nondecreasing in the negative score. At score ties
the returned vector is a subgradient; away from ties it is the gradient.

Prefix sums evaluate the exact finite-sample objective without a pair matrix.
This is a linear, weighted, deterministic optimizer adaptation, not SOPA or a
reimplementation of the authors' stochastic convergence guarantees. The
logistic control uses identical train-only preprocessing and optimizer/L2.
Neither scores nor empirical pAUC are calibrated fraud probabilities.
"""

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.utils.validation import check_is_fitted


class LinearTailClassifier(ClassifierMixin, BaseEstimator):
    """Fixed full-batch Adam; keep the best training-objective iterate only.

    Defaults define one preregisterable recipe: 200 steps, learning rate .03,
    Adam beta1=.9/beta2=.999/epsilon=1e-8, zero initialization, l2=.01,
    alpha=.005; no randomization, subsampling, validation or early stopping.
    Missing columns are mean-imputed and weighted-standardized on train only;
    wholly unobserved training columns remain zero at inference. The two
    objectives share this preprocessing and optimization. pAUC is invariant
    to the intercept; it stays zero. predict_proba uses fixed arctan(margin)/pi + .5, not
    calibration. Numerical bounded-map rank collisions fail explicitly.
    """

    def __init__(self, objective="pauc", alpha=0.005, l2=0.01, steps=200, learning_rate=0.03):
        self.objective = objective
        self.alpha = alpha
        self.l2 = l2
        self.steps = steps
        self.learning_rate = learning_rate

    def fit(self, X, y, sample_weight=None):
        matrix = np.array(X, dtype=float, copy=True)
        if matrix.ndim != 2 or not matrix.shape[0] or not matrix.shape[1] or np.isinf(matrix).any():
            raise ValueError("fit requires a nonempty matrix; NaN is missing but infinity is invalid")
        _, positive, weights = _binary_inputs(np.zeros((len(matrix), 1)), y, sample_weight)
        if (
            type(self.steps) is not int
            or self.steps <= 0
            or isinstance(self.learning_rate, bool)
            or not np.isfinite(self.learning_rate)
            or self.learning_rate <= 0
        ):
            raise ValueError("positive integer steps and finite positive learning rate required")
        # Public objective validation is reused without fitting a pilot model.
        linear_value_gradient(
            np.zeros(2),
            np.zeros((len(matrix), 1)),
            positive,
            weights,
            objective=self.objective,
            alpha=self.alpha,
            l2=self.l2,
        )
        keep = weights > 0
        if not keep.all():
            matrix, positive, weights = matrix[keep], positive[keep], weights[keep]
        self.n_features_in_ = matrix.shape[1]
        self.mean_ = np.zeros(self.n_features_in_)
        self.scale_ = np.ones(self.n_features_in_)
        self.observed_ = np.zeros(self.n_features_in_, dtype=bool)
        total_weight = weights.sum()
        for column in range(self.n_features_in_):
            values = matrix[:, column]
            available = np.isfinite(values)
            if not available.any():
                values[:] = 0
                continue
            self.observed_[column] = True
            mean = np.dot(weights[available], values[available]) / weights[available].sum()
            self.mean_[column] = mean
            values[~available] = mean
            values -= mean
            variance = np.dot(weights, values * values) / total_weight
            self.scale_[column] = np.sqrt(variance) if variance > 0 else 1.0
            values /= self.scale_[column]
        if not np.isfinite(matrix).all() or not np.isfinite(self.mean_).all() or not np.isfinite(self.scale_).all():
            raise ValueError("nonfinite training preprocessing")
        parameters = np.zeros(self.n_features_in_ + 1)
        first, second = np.zeros_like(parameters), np.zeros_like(parameters)
        best_value, best_parameters = float("inf"), parameters.copy()
        history = []
        for step in range(self.steps + 1):
            value, gradient = _objective(parameters, matrix, positive, weights, self.objective, self.alpha, self.l2)
            history.append(value)
            if value < best_value:
                best_value, best_parameters, best_step = value, parameters.copy(), step
            if step == self.steps:
                break
            first = 0.9 * first + 0.1 * gradient
            second = 0.999 * second + 0.001 * gradient * gradient
            parameters -= (
                self.learning_rate
                * (first / (1 - 0.9 ** (step + 1)))
                / (np.sqrt(second / (1 - 0.999 ** (step + 1))) + 1e-8)
            )
        self.coef_, self.intercept_ = best_parameters[:-1].reshape(1, -1), best_parameters[-1:]
        self.classes_ = np.array([0, 1])
        self.n_iter_, self.best_iteration_ = self.steps, best_step
        self.training_objective_, self.objective_history_ = best_value, history
        return self

    def decision_function(self, X):
        check_is_fitted(self, ("coef_", "mean_", "scale_", "observed_", "classes_"))
        matrix = np.array(X, dtype=float, copy=True)
        if matrix.ndim != 2 or matrix.shape[1] != self.n_features_in_ or np.isinf(matrix).any():
            raise ValueError("predict matrix width or finite/missing contract violated")
        for column in range(self.n_features_in_):
            values = matrix[:, column]
            if not self.observed_[column]:
                values[:] = 0
            else:
                values[np.isnan(values)] = self.mean_[column]
                values -= self.mean_[column]
                values /= self.scale_[column]
        scores = matrix @ self.coef_[0] + self.intercept_[0]
        if not np.isfinite(scores).all():
            raise ValueError("nonfinite linear prediction")
        return scores

    def predict_proba(self, X):
        scores = self.decision_function(X)
        probability = np.arctan(scores) / np.pi + 0.5
        unique = np.unique(scores)
        transformed = np.arctan(unique) / np.pi + 0.5
        if len(unique) > 1 and (np.diff(transformed) <= 0).any():
            raise ValueError("fixed arctan loses distinct margin ordering; use saved raw margins for diagnosis")
        return np.column_stack((1 - probability, probability))


def _binary_inputs(X, y, sample_weight):
    matrix, labels = np.asarray(X, dtype=float), np.asarray(y)
    if matrix.ndim != 2 or not matrix.shape[0] or not matrix.shape[1] or not np.isfinite(matrix).all():
        raise ValueError("objective requires a nonempty finite two-dimensional matrix")
    if labels.ndim != 1 or len(labels) != len(matrix) or not np.isin(labels, [0, 1]).all():
        raise ValueError("aligned binary labels required")
    weights = np.ones(len(matrix)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
    if (
        weights.shape != labels.shape
        or not np.isfinite(weights).all()
        or (weights < 0).any()
        or not np.isfinite(weights.sum())
        or weights[labels == 1].sum() <= 0
        or weights[labels == 0].sum() <= 0
    ):
        raise ValueError("finite nonnegative sample weights with positive mass in both classes required")
    return matrix, labels.astype(bool), weights


def _tail_weights(scores, weights, alpha):
    target = alpha * weights.sum()
    order = np.argsort(-scores, kind="stable")
    boundary = min(np.searchsorted(np.cumsum(weights[order]), target, side="left"), len(order) - 1)
    cutoff = scores[order[boundary]]
    above, tied = scores > cutoff, scores == cutoff
    result = np.where(above, weights, 0.0)
    result[tied] = weights[tied] * max(0.0, target - result.sum()) / weights[tied].sum()
    return result / target


def _sigmoid(values):
    result = np.empty_like(values, dtype=float)
    positive = values >= 0
    result[positive] = 1 / (1 + np.exp(-values[positive]))
    exponent = np.exp(values[~positive])
    result[~positive] = exponent / (1 + exponent)
    return result


def _objective(parameters, matrix, positive, weights, objective, alpha, l2):
    scores = matrix @ parameters[:-1]
    regularization = l2 * float(parameters[:-1] @ parameters[:-1]) / 2
    if objective == "logistic":
        scores = scores + parameters[-1]
        normalized = weights / weights.sum()
        loss = np.sum(normalized * (np.logaddexp(0, scores) - positive * scores))
        score_gradient = normalized * (_sigmoid(scores) - positive)
        gradient = np.r_[matrix.T @ score_gradient + l2 * parameters[:-1], score_gradient.sum()]
    else:
        ps, ns = scores[positive], scores[~positive]
        pw = weights[positive] / weights[positive].sum()
        nw = _tail_weights(ns, weights[~positive], alpha)
        # Zero-weight rows cannot affect a tail boundary or its derivative.
        pos_order = np.argsort(ps, kind="stable")
        pscore, pweight = ps[pos_order], pw[pos_order]
        prefix = np.r_[0.0, np.cumsum(pweight)]
        first = np.r_[0.0, np.cumsum(pweight * pscore)]
        second = np.r_[0.0, np.cumsum(pweight * pscore * pscore)]
        active = np.searchsorted(pscore, 1 + ns, side="left")
        mass, moment = prefix[active], first[active]
        pair_loss = (1 + ns) ** 2 * mass - 2 * (1 + ns) * moment + second[active]
        loss = np.dot(nw, np.maximum(pair_loss, 0.0))
        negative_gradient = 2 * nw * ((1 + ns) * mass - moment)
        neg_order = np.argsort(ns, kind="stable")
        nscore, nweight = ns[neg_order], nw[neg_order]
        suffix = np.r_[np.cumsum(nweight[::-1])[::-1], 0.0]
        suffix_first = np.r_[np.cumsum((nweight * nscore)[::-1])[::-1], 0.0]
        active = np.searchsorted(nscore, ps - 1, side="right")
        positive_gradient = -2 * pw * ((1 - ps) * suffix[active] + suffix_first[active])
        score_gradient = np.empty_like(scores)
        score_gradient[positive] = positive_gradient
        score_gradient[~positive] = negative_gradient
        gradient = np.r_[matrix.T @ score_gradient + l2 * parameters[:-1], 0.0]
    value = float(loss + regularization)
    if not np.isfinite(value) or not np.isfinite(gradient).all():
        raise ValueError("nonfinite objective or gradient")
    return value, gradient


def linear_value_gradient(parameters, X, y, sample_weight=None, *, objective="pauc", alpha=0.005, l2=0.01):
    """Return value and (sub)gradient; final parameter is unpenalized intercept.

    X must already be finite and transformed. This public seam never fits a
    transform. The pAUC intercept cancels from differences, so its gradient is
    exactly zero. Logistic is ordinary sample-weighted binary cross entropy.
    """
    matrix, positive, weights = _binary_inputs(X, y, sample_weight)
    parameters = np.asarray(parameters, dtype=float)
    if parameters.shape != (matrix.shape[1] + 1,) or not np.isfinite(parameters).all():
        raise ValueError("finite coefficient vector plus intercept required")
    if (
        objective not in ("pauc", "logistic")
        or isinstance(alpha, bool)
        or not np.isfinite(alpha)
        or not 0 < alpha <= 1
        or isinstance(l2, bool)
        or not np.isfinite(l2)
        or l2 < 0
    ):
        raise ValueError("invalid objective, tail fraction or regularization")
    return _objective(parameters, matrix, positive, weights, objective, alpha, l2)
