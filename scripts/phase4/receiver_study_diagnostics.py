"""Bounded zero-fit source controls and conditional receiver57 frontiers."""

import hashlib
import json
import math
import time
import warnings
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES


def _channels(features):
    features = np.asarray(features)
    if features.dtype != np.int64 or features.ndim != 5 or features.shape[2:4] != (192, 20) or min(features.shape) <= 0:
        raise ValueError("int64_component_probe_features_required")
    if np.any(features < -1):
        raise ValueError("unknown_minus_one_or_nonnegative_required")
    return np.concatenate((np.maximum(features, 0), (features != -1).astype(np.int64)), axis=-1)


def _family_order(family_index, roots):
    family_index = np.asarray(family_index)
    if family_index.shape != (roots, 192) or family_index.dtype.kind not in "iu":
        raise ValueError("family_index_shape_required")
    if np.any((family_index < 0) | (family_index > 7)):
        raise ValueError("eight_analysis_families_required")
    order = np.argsort(family_index, axis=1, kind="stable")
    if not np.array_equal(
        np.take_along_axis(family_index, order, axis=1), np.tile(np.repeat(np.arange(8), 24), (roots, 1))
    ):
        raise ValueError("twenty_four_components_per_family_required")
    return order


def _standardize(centered, variance):
    shape = centered.shape
    flat = centered.reshape(shape[0], -1, shape[-1])
    scale = np.max(np.abs(flat), axis=1)
    active = np.flatnonzero(np.any(scale != 0, axis=0))
    flat = np.asarray(flat[..., active], dtype=np.float64)
    scale = np.asarray(scale[..., active], dtype=np.float64)
    flat = np.divide(flat, scale[:, None, :], out=np.zeros_like(flat), where=scale[:, None, :] != 0)
    denominator = np.sqrt(variance * np.sum(flat * flat, axis=1))
    return (
        np.divide(flat, denominator[:, None, :], out=np.zeros_like(flat), where=denominator[:, None, :] != 0),
        active,
        shape[-1],
    )


def _source_matrix(features, family_index):
    channels = _channels(features)
    roots, regimes, components, _probes, fields = channels.shape
    order = _family_order(family_index, roots)
    dtype = object if int(channels.max()) > np.iinfo(np.int64).max // 960 else np.int64
    totals = channels.sum(axis=3, dtype=dtype)
    ordered = np.take_along_axis(totals, order[:, None, :, None], axis=2).reshape(roots, regimes, 8, 24, fields)
    centered = (24 * ordered - ordered.sum(axis=3, keepdims=True)).reshape(roots, regimes, components, fields)
    centered = np.take_along_axis(centered, np.argsort(order, axis=1)[:, None, :, None], axis=2)
    return _standardize(centered.transpose(0, 2, 1, 3).reshape(roots, components, regimes * fields), 24 / 23)


def source_statistics(features, family_index, groups):
    """Return the maximum balanced-component randomization statistic."""
    matrix, _active, _columns = _source_matrix(features, family_index)
    groups = np.asarray(groups)
    order = _family_order(family_index, matrix.shape[0])
    if groups.shape != (matrix.shape[0], 192) or not np.all(np.isin(groups, [-1, 1])):
        raise ValueError("balanced_component_groups_required")
    if np.any(np.take_along_axis(groups, order, axis=1).reshape(-1, 8, 24).sum(axis=2) != 0):
        raise ValueError("balanced_component_groups_required")
    return float(np.max(np.abs(np.einsum("rc,rck->rk", groups, matrix)), initial=0))


def position_statistics(features, labels):
    """Return the maximum four-of-twenty position statistic."""
    matrix, _active, _columns = _position_matrix(features)
    labels = np.asarray(labels)
    if (
        labels.shape != (matrix.shape[0], 192, 20)
        or not np.all(np.isin(labels, [0, 1]))
        or np.any(labels.sum(axis=2) != 4)
    ):
        raise ValueError("four_of_twenty_diagnostic_positions_required")
    return float(np.max(np.abs(np.einsum("rn,rnk->rk", labels.reshape(matrix.shape[0], -1), matrix)), initial=0))


def _position_matrix(features):
    channels = _channels(features)
    roots, regimes, components, probes, fields = channels.shape
    values = channels.transpose(0, 2, 3, 1, 4).reshape(roots, components, probes, regimes * fields)
    positions = np.arange(20, dtype=np.int64)
    covariates = np.c_[np.eye(20, dtype=np.int64), positions, 60 * positions]
    values = np.concatenate((values, np.broadcast_to(covariates, (roots, components, 20, 22))), axis=-1)
    if int(values.max()) > np.iinfo(np.int64).max // 40:
        values = values.astype(object)
    centered = 20 * values - values.sum(axis=2, keepdims=True)
    return _standardize(centered, 16 / 95)


def monte_carlo_p(observed, draws, tie_relative_tolerance=1e-12):
    """Conservative plus-one Monte Carlo probability, retaining all ties."""
    draws = np.asarray(draws, dtype=np.float64)
    if (
        not math.isfinite(observed)
        or observed < 0
        or draws.ndim != 1
        or not draws.size
        or not np.all(np.isfinite(draws))
        or np.any(draws < 0)
    ):
        raise ValueError("finite_nonnegative_statistics_required")
    if not math.isfinite(tie_relative_tolerance) or tie_relative_tolerance < 0:
        raise ValueError("finite_nonnegative_tie_tolerance_required")
    threshold = observed - tie_relative_tolerance * max(1, observed)
    return (1 + int(np.count_nonzero(draws >= threshold))) / (draws.size + 1)


def diagnostic_panels(features, family_index, settings):
    """Randomized diagnostic labels are constructed only after frozen inputs."""
    _validate_control_settings(settings)
    roots = np.asarray(features).shape[0]
    order = _family_order(family_index, roots)
    inverse = np.argsort(order, axis=1)
    positive_groups = np.take_along_axis(
        np.tile(np.tile(np.r_[np.ones(12, dtype=np.int8), -np.ones(12, dtype=np.int8)], 8), (roots, 1)), inverse, axis=1
    )
    positive_positions = np.broadcast_to(
        np.r_[np.zeros(16, dtype=np.int8), np.ones(4, dtype=np.int8)], (roots, 192, 20)
    ).copy()
    positive_source = np.broadcast_to((positive_groups > 0)[:, None, :, None, None], (roots, 1, 192, 20, 1)).astype(
        np.int64
    )
    positive_position = positive_positions[:, None, :, :, None].astype(np.int64)
    summary, arrays = (
        {
            "passed": True,
            "panels": {},
            "diagnostic_labels_are_fraud": False,
            "alpha_union_bound": 2 * settings["alpha"],
        },
        {},
    )
    for name, positive, matrix_builder, literal, tag in (
        ("null_source", False, lambda: _source_matrix(features, family_index), positive_groups, 0),
        ("null_position", False, lambda: _position_matrix(features), positive_positions, 1),
        ("positive_source", True, lambda: _source_matrix(positive_source, family_index), positive_groups, 0),
        ("positive_position", True, lambda: _position_matrix(positive_position), positive_positions, 1),
    ):
        rng = np.random.Generator(
            np.random.PCG64(np.random.SeedSequence([settings["positive_seed"] if positive else settings["seed"], tag]))
        )
        source = name.endswith("source")
        sampler = (
            (lambda size, rng=rng: _source_assignments(rng, size, inverse))
            if source
            else (lambda size, rng=rng: _position_assignments(rng, size, roots))
        )
        observed = literal if positive else sampler(1)[0]
        panel, evidence = _randomization_panel(matrix_builder(), observed, sampler, settings)
        panel["expected_rejection"] = positive
        panel["passed"] = panel["p"] <= settings["alpha"] if positive else panel["p"] > settings["alpha"]
        summary["passed"] = summary["passed"] and panel["passed"]
        summary["panels"][name] = panel
        arrays.update({f"{name}_{key}": value for key, value in evidence.items()})
    return summary, arrays


def _source_assignments(rng, size, inverse):
    roots = inverse.shape[0]
    base = np.broadcast_to(np.r_[np.ones(12, dtype=np.int8), -np.ones(12, dtype=np.int8)], (size, roots, 8, 24))
    shuffled = rng.permuted(base, axis=-1).reshape(size, roots, 192)
    return np.take_along_axis(shuffled, inverse[None, :, :], axis=2)


def _position_assignments(rng, size, roots):
    shuffled = rng.permuted(np.broadcast_to(np.arange(20, dtype=np.int8), (size, roots, 192, 20)), axis=-1)
    labels = np.zeros_like(shuffled)
    np.put_along_axis(labels, shuffled[..., :4], 1, axis=-1)
    return labels


def _randomization_panel(prepared, observed, sampler, settings):
    matrix, active, columns = prepared
    if not np.all(np.isfinite(matrix)):
        raise ValueError("nonfinite_panel_matrix")
    draws, roots = settings["draws"], matrix.shape[0]
    assignments = np.empty((draws + 1,) + observed.shape, dtype=np.int8)
    statistics = np.empty((draws + 1, roots, len(active)), dtype=np.float64)
    assignments[0] = observed
    statistics[0] = np.einsum("rn,rnk->rk", observed.reshape(roots, -1), matrix)
    for start in range(1, draws + 1, settings["batch_size"]):
        stop = min(draws + 1, start + settings["batch_size"])
        assignments[start:stop] = sampler(stop - start)
        labels = assignments[start:stop].reshape(stop - start, roots, -1)
        statistics[start:stop] = np.matmul(labels.transpose(1, 0, 2), matrix).transpose(1, 0, 2)
    maxima = np.max(np.abs(statistics), axis=(1, 2), initial=0)
    probability = monte_carlo_p(float(maxima[0]), maxima[1:], settings["tie_relative_tolerance"])
    return {
        "observed": float(maxima[0]),
        "p": probability,
        "draws": draws,
        "columns": columns,
        "active_columns": len(active),
        "exceedances_with_plus_one": int(round(probability * (draws + 1))),
    }, {"assignments": assignments, "statistics": statistics, "active_columns": active, "maxima": maxima}


CONTROL_SETTINGS = {
    "draws": 999,
    "alpha": 0.01,
    "seed": 26051901,
    "positive_seed": 26051911,
    "batch_size": 16,
    "tie_relative_tolerance": 1e-12,
}


def _validate_control_settings(settings, registered=False):
    if set(settings) != set(CONTROL_SETTINGS):
        raise ValueError("control_settings_schema_required")
    for name in ("draws", "seed", "positive_seed", "batch_size"):
        if type(settings[name]) is not int or settings[name] < 1:
            raise ValueError("positive_integer_control_setting_required")
    if (
        not 0 < settings["alpha"] < 1
        or not math.isfinite(settings["tie_relative_tolerance"])
        or settings["tie_relative_tolerance"] < 0
    ):
        raise ValueError("finite_control_probabilities_required")
    if registered and settings != CONTROL_SETTINGS:
        raise ValueError("registered_control_settings_required")


def dispersed_owner_cost(lawful, actions):
    """Exact E[max q] for twenty IID first-template draws and shared randomness."""
    lawful, actions = list(map(_fraction, lawful)), list(map(_fraction, actions))
    if (
        len(lawful) != len(actions)
        or not lawful
        or sum(lawful) != 1
        or any(value < 0 for value in lawful)
        or any(not 0 <= value <= 1 for value in actions)
    ):
        raise ValueError("probability_masses_and_actions_required")
    gradient = _owner_gradient(lawful, actions)
    return sum((mass * action for mass, action in zip(gradient, actions, strict=True)), Fraction())


def _fraction(value):
    if isinstance(value, Fraction):
        return value
    if isinstance(value, (bool, np.bool_)):
        raise ValueError("numeric_probability_required")
    if isinstance(value, (int, np.integer)):
        return Fraction(int(value))
    return Fraction(str(value))


def _owner_gradient(lawful, actions):
    result = [Fraction() for _ in actions]
    cumulative = Fraction()
    previous_power = Fraction()
    for index in _owner_order(actions):
        cumulative += lawful[index]
        power = cumulative**20
        result[index] = power - previous_power
        previous_power = power
    return result


def _owner_order(actions):
    return sorted(range(len(actions)), key=lambda index: (actions[index], index))


@dataclass
class FrontierBudget:
    """One shared soft budget; unfinished cells retain their limit reason."""

    max_lp_calls: int = 4096
    soft_wall_seconds: float = 720
    lp_calls: int = 0
    started: float = field(default_factory=time.monotonic)

    def limit_reason(self):
        if time.monotonic() - self.started >= self.soft_wall_seconds:
            return "soft_wall_seconds"
        if self.lp_calls >= self.max_lp_calls:
            return "max_lp_calls"
        return None


def conditional_frontier(
    app, ato, lawful, exposure, *, targets=None, budget=None, max_cuts=64, solver_tolerance=1e-9, prevalence=0.01
):
    """Necessary bound only for supplied observable classes and declared masses."""
    from scipy.optimize import OptimizeWarning, linprog
    from scipy.sparse import csr_matrix

    targets = _targets(targets)
    masses = [_mass_matrix(value) for value in (app, ato, lawful)]
    app, ato, lawful = masses
    roots, classes = app.shape
    if ato.shape != app.shape or lawful.shape != app.shape or exposure not in ("concentrated", "dispersed"):
        raise ValueError("common_observable_classes_and_exposure_required")
    if not 0 < _fraction(prevalence) < 1:
        raise ValueError("conditional_prevalence_required")
    if type(max_cuts) is not int or max_cuts < 0 or not math.isfinite(solver_tolerance) or solver_tolerance < 1e-10:
        raise ValueError("valid_solver_limits_required")
    budget = budget or FrontierBudget()
    initial_calls = budget.lp_calls
    recall = Fraction(3, 5) * app + Fraction(2, 5) * ato
    rows, rhs = [], []
    for root in range(roots):
        for mass, name in ((recall[root], "recall"), (app[root], "APP"), (ato[root], "ATO")):
            rows.append(list(-mass) + [targets[name]])
            rhs.append(Fraction())
        rows.append(list(lawful[root]) + [Fraction()])
        rhs.append(targets["FP"])
        if exposure == "concentrated":
            rows.append(list(lawful[root]) + [Fraction()])
            rhs.append(targets["owners"])
    cuts, owner_cuts = 0, []
    result = {
        "status": "unresolved",
        "reason": None,
        "upper": None,
        "verification": None,
        "dual_verified": False,
        "dual_multipliers": [],
        "dual_owner_cut_count": 0,
        "owner_cuts": owner_cuts,
        "cuts": 0,
        "solver_calls": 0,
    }
    while True:
        reason = budget.limit_reason()
        if reason:
            result["reason"] = reason
            break
        budget.lp_calls += 1
        remaining = max(0.001, budget.soft_wall_seconds - (time.monotonic() - budget.started))
        matrix = csr_matrix(np.asarray(rows, dtype=np.float64))
        objective = np.r_[np.zeros(classes), -1.0]
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message="Unrecognized options detected: .*threads.*", category=OptimizeWarning
            )
            solved = linprog(
                objective,
                A_ub=matrix,
                b_ub=np.asarray(rhs, dtype=np.float64),
                bounds=[(0, 1)] * classes + [(0, 2)],
                method="highs",
                options={
                    "primal_feasibility_tolerance": solver_tolerance,
                    "dual_feasibility_tolerance": solver_tolerance,
                    "time_limit": remaining,
                    "threads": 1,
                },
            )
        if not solved.success:
            result["reason"] = (
                "zero_feasible_solver_failure" if solved.status == 2 else f"solver_status_{solved.status}"
            )
            break
        if not np.all(np.isfinite(solved.x)) or not np.all(np.isfinite(solved.ineqlin.marginals)):
            result["reason"] = "nonfinite_solver_result"
            break
        # Decimal rounding is a new candidate, never a tolerance on the gates.
        actions = [Fraction(str(round(min(1.0, max(0.0, float(value))), 12))) for value in solved.x[:classes]]
        multipliers = [Fraction.from_float(max(0.0, -float(value))) for value in solved.ineqlin.marginals]
        upper = _dual_upper(rows, rhs, multipliers, classes)
        verified = _verify_actions(app, ato, lawful, actions, exposure, targets)
        result.update(
            upper=str(upper),
            verification=verified,
            dual_verified=True,
            dual_multipliers=list(map(str, multipliers)),
            dual_owner_cut_count=len(owner_cuts),
        )
        if verified["costs_valid"] and Fraction(verified["quality_ratio"]) > upper:
            raise ArithmeticError("primal_dual_certificate_contradiction")
        if verified["all_targets_valid"]:
            result.update(status="not_ruled_out", reason="exact_primal_in_optimistic_relaxation")
            break
        if upper < 1:
            result.update(status="ruled_out", reason="exact_dual_upper_below_one")
            break
        violations = [root for root in range(roots) if Fraction(verified["owners"][root]) > targets["owners"]]
        if exposure != "dispersed" or not violations:
            result["reason"] = "numerical_boundary_without_exact_primal"
            break
        if cuts >= max_cuts:
            result["reason"] = "max_cuts_per_cell"
            break
        for root in violations[: max_cuts - cuts]:
            rows.append(_owner_gradient(list(lawful[root]), actions) + [Fraction()])
            rhs.append(targets["owners"])
            owner_cuts.append({"root": root, "order": _owner_order(actions)})
            cuts += 1
    result.update(cuts=cuts, solver_calls=budget.lp_calls - initial_calls)
    return result


def _targets(targets):
    values = (
        {"recall": 0.6, "APP": 0.5, "ATO": 0.5, "FP": 0.01, "hard": 0.001, "owners": 0.05}
        if targets is None
        else targets
    )
    if set(values) != {"recall", "APP", "ATO", "FP", "hard", "owners"}:
        raise ValueError("fixed_target_schema_required")
    result = {key: _fraction(value) for key, value in values.items()}
    if any(not 0 < value <= 1 for value in result.values()):
        raise ValueError("probability_targets_required")
    return result


def _mass_matrix(value):
    array = np.asarray(value, dtype=object)
    if array.ndim != 2 or min(array.shape) <= 0:
        raise ValueError("root_class_mass_matrix_required")
    array = np.asarray([[_fraction(item) for item in row] for row in array], dtype=object)
    if any(any(item < 0 for item in row) or sum(row) != 1 for row in array):
        raise ValueError("normalized_nonnegative_mass_required")
    return array


def _dot(mass, actions):
    return sum((left * right for left, right in zip(mass, actions, strict=True)), Fraction())


def _verify_actions(app, ato, lawful, actions, exposure, targets):
    a = [_dot(row, actions) for row in app]
    b = [_dot(row, actions) for row in ato]
    recall = [Fraction(3, 5) * left + Fraction(2, 5) * right for left, right in zip(a, b, strict=True)]
    fp = [_dot(row, actions) for row in lawful]
    owners = fp if exposure == "concentrated" else [dispersed_owner_cost(row, actions) for row in lawful]
    quality = min(min(recall) / targets["recall"], min(a) / targets["APP"], min(b) / targets["ATO"])
    costs_valid = max(fp) <= targets["FP"] and max(owners) <= targets["owners"]
    return {
        "recall": list(map(str, recall)),
        "APP": list(map(str, a)),
        "ATO": list(map(str, b)),
        "FP": list(map(str, fp)),
        "owners": list(map(str, owners)),
        "hard": ["0"] * len(a),
        "quality_ratio": str(quality),
        "costs_valid": bool(costs_valid),
        "all_targets_valid": bool(costs_valid and quality >= 1),
        "actions": list(map(str, actions)),
        "candidate_sha256": hashlib.sha256("|".join(map(str, actions)).encode()).hexdigest(),
    }


def _dual_upper(rows, rhs, multipliers, classes):
    residual = [Fraction()] * classes + [Fraction(1)]
    bound = Fraction()
    for row, right, multiplier in zip(rows, rhs, multipliers, strict=True):
        bound += right * multiplier
        if multiplier:
            for index, coefficient in enumerate(row):
                residual[index] -= coefficient * multiplier
    return bound + sum(
        (max(Fraction(), value) * (2 if index == classes else 1) for index, value in enumerate(residual)), Fraction()
    )


def validate_source_inputs(features, index, protocol):
    """Validate frozen public feature order and separate analysis strata."""
    if index.get("feature_names") != list(FEATURE_NAMES):
        raise ValueError("fixed_feature_key_order_required")
    world = protocol["world"]
    if index.get("roots") != world["roots"] or len(world["roots"]) != 3 or len(set(world["roots"])) != 3:
        raise ValueError("protocol_root_order_required")
    if index.get("regime_names") != [row["name"] for row in protocol["regimes"]] or len(protocol["regimes"]) != 14:
        raise ValueError("protocol_regime_order_required")
    if (
        world["families"] != list(FAMILY_NAMES)
        or world["components_per_family"] != 24
        or world["probes_per_component"] != 20
    ):
        raise ValueError("fixed_family_component_probe_contract_required")
    if features.dtype != np.int64 or features.shape != (3, 14, 192, 20, 57):
        raise ValueError("frozen_int64_feature_shape_required")
    if np.any(features < -1):
        raise ValueError("unknown_minus_one_or_nonnegative_required")
    components = index.get("components")
    if (
        type(components) is not list
        or len(components) != 3
        or any(type(rows) is not list or len(rows) != 192 for rows in components)
    ):
        raise ValueError("source_component_records_required")
    if any(type(row) is not dict or type(row.get("family_index")) is not int for rows in components for row in rows):
        raise ValueError("integer_analysis_family_index_required")
    family_index = np.asarray([[row["family_index"] for row in rows] for rows in components], dtype=np.int64)
    _family_order(family_index, 3)
    return family_index


def save_control_results(output, summary, arrays, input_hashes):
    """Save every panel and return passed only after supported readback."""
    target = _target(output, "controls")
    archive = target / "panels.npz"
    if any(np.asarray(array).dtype.hasobject or not np.all(np.isfinite(array)) for array in arrays.values()):
        raise ValueError("finite_nonobject_control_evidence_required")
    with archive.open("xb") as handle:
        np.savez_compressed(handle, **arrays)
    with np.load(archive, allow_pickle=False) as saved:
        if saved.files != list(arrays) or any(not np.array_equal(saved[name], array) for name, array in arrays.items()):
            raise ValueError("control_archive_readback_mismatch")
    result = {
        **summary,
        "status": "passed" if summary["passed"] else "failed",
        "input_sha256": input_hashes,
        "panels_sha256": _digest(archive),
        "scope": "diagnostic random groups; no fraud quality claim",
    }
    return _save_verified_json(target / "summary.json", result)


def frontier_tables(first_features, family_index, protocol, *, budget=None):
    """All registered cells, including unresolved limit failures."""
    settings = protocol["frontier"]
    if settings != FRONTIER_SETTINGS:
        raise ValueError("registered_frontier_settings_required")
    if first_features.dtype != np.int64 or first_features.shape != (3, 14, 192, 57) or np.any(first_features < -1):
        raise ValueError("first_probe_public_signature_required")
    _family_order(family_index, 3)
    budget = budget or FrontierBudget(settings["max_lp_calls"], settings["soft_wall_seconds"])
    cells, class_counts = [], []
    context = {
        "roots": protocol["world"]["roots"],
        "root_constraints_separate": True,
        "common_q_for_identical_signature": True,
        "probe_index": 0,
        "information": "receiver57_first_probe",
    }
    for regime, row in enumerate(protocol["regimes"]):
        signatures, inverse = np.unique(first_features[:, regime].reshape(-1, 57), axis=0, return_inverse=True)
        counts = np.zeros((3, 8, len(signatures)), dtype=np.int64)
        np.add.at(counts, (np.repeat(np.arange(3), 192), family_index.reshape(-1), inverse), 1)
        class_counts.append(len(signatures))
        masses = {
            value: _template_masses(counts, value)
            for value in set(settings["app_fractions"] + settings["ato_fractions"] + settings["lawful_fractions"])
        }
        for app_fraction in settings["app_fractions"]:
            for ato_fraction in settings["ato_fractions"]:
                for lawful_fraction in settings["lawful_fractions"]:
                    for exposure in settings["owner_exposures"]:
                        result = conditional_frontier(
                            masses[app_fraction],
                            masses[ato_fraction],
                            masses[lawful_fraction],
                            exposure,
                            targets=settings["targets"],
                            budget=budget,
                            max_cuts=settings["max_cuts_per_cell"],
                            solver_tolerance=settings["solver_tolerance"],
                        )
                        cells.append(
                            {
                                **result,
                                "regime": row["name"],
                                "app_fraction": app_fraction,
                                "ato_fraction": ato_fraction,
                                "lawful_fraction": lawful_fraction,
                                "owner_exposure": exposure,
                                "prevalences": settings["prevalences"],
                                "rootjointcontext": context,
                                "public_classes": len(signatures),
                            }
                        )
    return {
        "cells": cells,
        "solver_calls": budget.lp_calls,
        "elapsed_seconds": time.monotonic() - budget.started,
        "limit_reason": budget.limit_reason(),
        "class_counts": class_counts,
        "prevalence_conditional_invariant": True,
        "limits": {
            "max_lp_calls": budget.max_lp_calls,
            "soft_wall_seconds": budget.soft_wall_seconds,
            "max_cuts_per_cell": settings["max_cuts_per_cell"],
        },
        "certificate": {
            "class_order": "lexicographic np.unique of first57 signatures across all three roots",
            "objective": "maximize z with q in [0,1], z in [0,2]",
            "rows": "root order, then recall/APP/ATO/FP/(concentrated owners); then owner_cuts[:dual_owner_cut_count]",
            "dual_upper": "b dot mu + sum positive(d-A.T mu) times variable upper bounds; exact Fractions",
            "owner_cut": "root lawful cumulative masses to power20 in saved order; no trace-money attribution",
        },
        "interpretation": "necessary optimistic bound only for conditional finite first-probe receiver57 representation; no full-prefix, combined-model, working-policy or 30-day feasibility claim",
        "action": "q includes verification, which is a false intervention for lawful operations; h=0 is favorable verification-only relaxation",
        "owner_exposures": "twenty identical first-template exposures versus twenty IID first-template draws, with shared action randomness; not scored trajectories",
    }


def controls_stage(output, protocol):
    """Registered controls stage; never consumes private truth labels."""
    try:
        _validate_control_settings(protocol["controls"], registered=True)
        features, families, input_hashes = _load_sources(output, protocol)
        summary, arrays = diagnostic_panels(features, families, protocol["controls"])
        _assert_inputs(output, input_hashes)
        summary["settings"] = protocol["controls"]
        summary["formula"] = {
            "source_variance": "24/23",
            "position_variance": "16/95",
            "centering": "exact integers then label-independent scaling",
            "max_statistic": "joint roots/regimes/channels",
            "source_columns": 4788,
            "position_columns": 4854,
            "components_per_root": 192,
            "probes": 20,
            "source": "sum g*(probe-summed channel minus family mean) / sqrt((24/23)*sum centered-channel squared)",
            "position": "sum y*(channel minus component position mean) / sqrt((16/95)*sum centered-channel squared)",
            "exchangeability": "source: uniform twelve-plus/twelve-minus within each root/family; position: uniform four-of-twenty independently per root/component; same draw across regimes/channels",
            "channels": "57 zero-encoded values and 57 presence indicators; diagnostic position channels additionally twenty onehots/index/60*index",
            "positive_maxima": {"source": "sqrt(184)", "position": "sqrt(3648)"},
            "null_scope": "random groups assigned after source hashes, independent of public files; labels are not fraud; rejection does not measure fraud signal",
        }
        return save_control_results(output, summary, arrays, input_hashes)
    except Exception as exc:
        return _stage_failure(output, "controls", exc)


def frontier_stage(output, protocol):
    """Registered conditional receiver57 first-probe frontier stage."""
    try:
        features, families, input_hashes = _load_sources(output, protocol)
        controls = _read_json(Path(output) / "controls" / "summary.json")
        panels = controls.get("panels", {})
        names = ("null_source", "null_position", "positive_source", "positive_position")
        if (
            controls.get("status") != "passed"
            or controls.get("passed") is not True
            or controls.get("input_sha256") != input_hashes
            or controls.get("settings") != protocol["controls"]
            or set(panels) != set(names)
            or any(panel.get("passed") is not True for panel in panels.values())
            or controls.get("panels_sha256") != _digest(Path(output) / "controls" / "panels.npz")
        ):
            raise ValueError("verified_controls_for_same_sources_required")
        result = frontier_tables(features[:, :, :, 0, :], families, protocol)
        _assert_inputs(output, input_hashes)
        result.update(status="passed", input_sha256=input_hashes, unique_cells=756)
        if len(result["cells"]) != 756:
            raise ValueError("complete_registered_cell_list_required")
        return _save_verified_json(_target(output, "frontier") / "result.json", result)
    except Exception as exc:
        return _stage_failure(output, "frontier", exc)


FAMILY_NAMES = (
    "ordinary",
    "merchant",
    "collections",
    "family_remittance",
    "lawful_rapid",
    "reused_fast",
    "reused_slow",
    "quiet",
)
FRONTIER_SETTINGS = {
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
}


def _template_masses(counts, fraction):
    fraction = _fraction(fraction)
    rapid = counts[:, 4:6, :].sum(axis=1)
    other = counts[:, [0, 1, 2, 3, 6, 7], :].sum(axis=1)
    return np.asarray(
        [
            [fraction * int(left) / 48 + (1 - fraction) * int(right) / 144 for left, right in zip(a, b, strict=True)]
            for a, b in zip(rapid, other, strict=True)
        ],
        dtype=object,
    )


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reject_constant(value):
    raise ValueError(f"nonfinite_json_constant_{value}")


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _load_sources(output, protocol):
    root = Path(output).resolve(strict=True)
    paths = [root / "sources" / name for name in ("features.npz", "source_index.json")]
    if any(not path.resolve(strict=True).is_relative_to(root) for path in paths):
        raise ValueError("source_path_outside_output")
    input_hashes = {path.relative_to(root).as_posix(): _digest(path) for path in paths}
    index = _read_json(paths[1])
    with np.load(paths[0], allow_pickle=False) as archive:
        if archive.files != ["features"]:
            raise ValueError("features_archive_keys_required")
        features = archive["features"]
    families = validate_source_inputs(features, index, protocol)
    _assert_inputs(root, input_hashes)
    return features, families, input_hashes


def _assert_inputs(output, input_hashes):
    root = Path(output).resolve(strict=True)
    if any(not (root / name).resolve(strict=True).is_relative_to(root) for name in input_hashes):
        raise ValueError("source_path_outside_output")
    if any(_digest(root / name) != digest for name, digest in input_hashes.items()):
        raise ValueError("frozen_source_changed")


def _target(output, stage):
    root = Path(output).resolve(strict=True)
    target = root / stage
    target.mkdir(exist_ok=True)
    if not target.resolve().is_relative_to(root):
        raise ValueError("stage_path_outside_output")
    return target


def _save_verified_json(path, result):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")
    if _read_json(path) != result:
        raise ValueError("stage_json_readback_mismatch")
    return result


def _stage_failure(output, stage, exc):
    result = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"}
    if stage == "controls":
        result["panels"] = {
            name: {"status": "unavailable"}
            for name in ("null_source", "null_position", "positive_source", "positive_position")
        }
    else:
        result["cells"] = []
    target = _target(output, stage)
    path = target / ("summary.json" if stage == "controls" else "result.json")
    # A prior output is preserved; the worker failure remains explicit separately.
    return _save_verified_json(target / "failure.json" if path.exists() else path, result)
