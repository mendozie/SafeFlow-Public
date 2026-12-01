"""Registered zero-fit negative control for the public event-prefix panel."""

import time
from random import Random

import numpy as np

from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES
from scripts.phase4.nr_null_stats import PreparedStatistic

PUBLIC_CONTROL_SEEDS = (144001, 144002, 144003)
DIAGNOSTIC_PREVALENCES = (0.01, 0.05)
ANCILLARY_FIELDS = (
    ("position", "categorical"),
    ("time_days", "numeric"),
    ("account", "categorical"),
    ("eligible", "categorical"),
    ("response", "categorical"),
    ("delay", "numeric"),
    ("funding", "categorical"),
)


def _registered_seed(seed):
    if isinstance(seed, (bool, np.bool_)) or not isinstance(seed, (int, np.integer)):
        raise ValueError("integer_public_world_seed_required")
    return int(seed)


def _case_count(owners, prevalence):
    if (
        type(owners) is not int
        or owners < 1
        or isinstance(prevalence, (bool, np.bool_))
        or not isinstance(prevalence, (int, float, np.integer, np.floating))
        or not np.isfinite(prevalence)
        or not 0 <= prevalence <= 0.15
    ):
        raise ValueError("invalid_assignment_configuration")
    return round(owners * 20 * float(prevalence) / 3)


def random_assignment(owners, prevalence, seed):
    """Return independent private diagnostic labels, never detector inputs."""
    cases = _case_count(owners, prevalence)
    if type(seed) is not int:
        raise ValueError("integer_private_assignment_seed_required")
    rng = Random(f"event-v2-private:{seed}:{float(prevalence).hex()}")
    labels = np.zeros((owners, 20), dtype=bool)
    for owner in rng.sample(range(owners), cases):
        labels[owner, rng.sample(range(20), 3)] = True
    return labels


def run_control(worlds, assignments, draws=1999, randomization_seed=149002, alpha=0.01, callback=None):
    """Test all supplied registered groups using one joint reference maximum.

    Public matrices are fixed, labels are diagnostic rather than fraud truth.
    Caller owns registration, structural checks, persistence and exit handling.
    """
    if (
        type(draws) is not int
        or draws < 99
        or type(randomization_seed) is not int
        or isinstance(alpha, (bool, np.bool_))
        or not np.isfinite(alpha)
        or not 0 < alpha < 1
    ):
        raise ValueError("invalid_randomization_configuration")
    if not worlds or not assignments:
        raise ValueError("registered_groups_required")
    if set(worlds) != {key[0] for key in assignments}:
        raise ValueError("registered_world_group_mismatch")
    alpha = float(alpha)
    started = time.monotonic()
    contract = panel_contract()
    cache = {}
    for seed, public in worlds.items():
        seed = _registered_seed(seed)
        panel = build_panel(public)
        cache[seed] = [
            (entry["name"], PreparedStatistic(panel[entry["name"]], entry["type"])) for entry in contract["entries"]
        ]
    groups, unsupported, coverage_issues = [], [], []
    observed_max = 0.0
    for (seed, prevalence), labels in sorted(assignments.items()):
        seed = _registered_seed(seed)
        labels = np.asarray(labels)
        if labels.ndim != 2 or labels.shape[1] != 20 or labels.dtype != bool:
            raise ValueError("boolean_owner_position_assignment_required")
        owners = len(labels)
        cases = _case_count(owners, prevalence)
        prevalence = float(prevalence)
        if (
            len(worlds[seed]["X_prefix179"]) != owners * 20
            or not np.isin(labels.sum(axis=1), (0, 3)).all()
            or int(labels.sum()) != cases * 3
        ):
            raise ValueError("assignment_world_contract_mismatch")
        if cases == 0:
            raise ValueError("both_diagnostic_classes_required")
        if not (labels.any(axis=0).all() and (~labels).any(axis=0).all()):
            coverage_issues.append(
                {
                    "seed": seed,
                    "prevalence": prevalence,
                    "issue": "both_classes_not_present_at_all_20_positions",
                }
            )
        positive = np.flatnonzero(labels.reshape(-1))
        statistics = {}
        for name, prepared in cache[seed]:
            statistic, issue = prepared.evaluate(positive)
            statistics[name] = {
                "scaled_statistic": statistic,
                "issue": issue,
                "finite_count": prepared.n,
                "constant": prepared.constant,
            }
            observed_max = max(observed_max, statistic)
            if issue:
                unsupported.append({"seed": seed, "prevalence": prevalence, "entry": name, "issue": issue})
        groups.append(
            {
                "seed": seed,
                "prevalence": prevalence,
                "owners": owners,
                "cases": cases,
                "positive_rows": int(labels.sum()),
                "statistics": statistics,
                "positive_position_counts": labels.sum(axis=0).tolist(),
                "negative_position_counts": (~labels).sum(axis=0).tolist(),
            }
        )
    rng = np.random.default_rng(randomization_seed)
    maxima = np.zeros(draws)
    reference_issues = {}
    # Constant fields contribute exactly zero, including all-missing numeric fields.
    varying = {seed: [(name, stat) for name, stat in entries if not stat.constant] for seed, entries in cache.items()}
    for draw in range(draws):
        maximum = 0.0
        for group in groups:
            selected = rng.choice(group["owners"], group["cases"], replace=False)
            # Independent of Python Random/sample used for the actual labels:
            # ranking iid continuous uniforms gives a uniform 3-subset of 20.
            positions = np.argpartition(rng.random((len(selected), 20)), 2, axis=1)[:, :3]
            positive = (selected[:, None] * 20 + positions).reshape(-1)
            for name, prepared in varying[group["seed"]]:
                statistic, issue = prepared.evaluate(positive)
                if issue:
                    key = (group["seed"], group["prevalence"], name)
                    reference_issues[key] = reference_issues.get(key, 0) + 1
                maximum = max(maximum, statistic)
        maxima[draw] = maximum
        if callback and ((draw + 1) % 25 == 0 or draw + 1 == draws):
            callback(
                {
                    "stage": "event_v2_global_randomization",
                    "draws_done": draw + 1,
                    "draws": draws,
                    "elapsed_seconds": time.monotonic() - started,
                }
            )
    exceedances = int((maxima >= observed_max).sum())
    p_value = (1 + exceedances) / (draws + 1)
    significant = p_value <= alpha
    status = (
        "invalid"
        if significant or coverage_issues
        else "inconclusive"
        if unsupported or reference_issues
        else "scoped_pass"
    )
    reason = (
        "registered_panel_association_detected"
        if significant
        else "position_support_violation"
        if coverage_issues
        else "unsupported_nonconstant_panel_entries"
        if unsupported or reference_issues
        else "no_registered_panel_violation_detected"
    )
    return {
        "status": status,
        "reason": reason,
        "p_value": p_value,
        "alpha": alpha,
        "draws": draws,
        "randomization_seed": randomization_seed,
        "exceedances": exceedances,
        "observed_global_max": observed_max,
        "reference_global_maxima": maxima.tolist(),
        "panel_contract": contract,
        "groups": groups,
        "unsupported_entries": unsupported,
        "position_coverage_issues": coverage_issues,
        "reference_unsupported_entries": [
            {"seed": key[0], "prevalence": key[1], "entry": key[2], "draw_count": count}
            for key, count in sorted(reference_issues.items())
        ],
        "fits": 0,
        "elapsed_seconds": time.monotonic() - started,
        "conclusion_scope": "registered synthetic public panel only; non-rejection does not prove universal independence or model quality",
    }


def panel_contract():
    entries = [{"name": f"feature/{name}", "type": "numeric", "statistic": "KS"} for name in PREFIX_FEATURE_NAMES]
    entries += [{"name": f"missing/{name}", "type": "categorical", "statistic": "TV"} for name in PREFIX_FEATURE_NAMES]
    entries += [
        {"name": name, "type": kind, "statistic": "KS" if kind == "numeric" else "TV"}
        for name, kind in ANCILLARY_FIELDS
    ]
    return {
        "version": "event-v2-fixed-prefix-panel.v1",
        "entries": entries,
        "numeric_missing": "exclude nonfinite from KS; separate missingness TV",
        "scaling": "sqrt(n_positive*n_negative/n_total) times KS or TV",
        "global_statistic": "maximum scaled statistic across all entries and all registered groups",
        "randomization": "round(owners*20*prevalence/3) uniform case owners without replacement; uniform 3 of 20 positions per case; independent groups",
        "p_value": "(1 + number_reference_global_max_ge_observed)/(draws + 1)",
        "limitation": "fixed public panel only; no proof of universal independence or fraud quality",
    }


def build_panel(public):
    x = np.asarray(public["X_prefix179"])
    if x.ndim != 2 or x.shape[1] != len(PREFIX_FEATURE_NAMES) or not len(x) or len(x) % 20:
        raise ValueError("public_shape_contract_mismatch")
    if x.dtype.kind not in "fiu" or np.isinf(x).any():
        raise ValueError("nonfinite_or_nonnumeric_public_value")
    rows, owners = len(x), len(x) // 20
    for name, _ in ANCILLARY_FIELDS:
        values = np.asarray(public[name])
        if values.shape != (rows,) or values.dtype.kind not in "bifu" or not np.isfinite(values).all():
            raise ValueError("ancillary_shape_or_finite_contract_mismatch")
    for name, domain in (("account", (0, 1)), ("eligible", (0, 1)), ("response", (0, 1, 2)), ("funding", (0, 1, 2, 3))):
        if not np.isin(public[name], domain).all():
            raise ValueError("ancillary_domain_contract_mismatch")
    if (np.asarray(public["delay"]) < 0).any():
        raise ValueError("ancillary_domain_contract_mismatch")
    if not np.array_equal(public["position"], np.tile(np.arange(20), owners)):
        raise ValueError("owner_position_order_required")
    if "owner" in public and not np.array_equal(public["owner"], np.repeat(np.arange(owners), 20)):
        raise ValueError("owner_position_order_required")
    panel = {f"feature/{name}": x[:, j] for j, name in enumerate(PREFIX_FEATURE_NAMES)}
    panel.update({f"missing/{name}": ~np.isfinite(x[:, j]) for j, name in enumerate(PREFIX_FEATURE_NAMES)})
    panel.update({name: np.asarray(public[name]) for name, _ in ANCILLARY_FIELDS})
    return panel


def position_leakage_fixture(draws=1999, randomization_seed=149002):
    """Fixed positive control: historical 10..12 label positions must be invalid."""
    owners, rows = 80, 1600
    public = {
        "X_prefix179": np.zeros((rows, len(PREFIX_FEATURE_NAMES))),
        "position": np.tile(np.arange(20), owners),
        "time_days": np.tile(np.arange(20), owners).astype(float),
        "account": np.zeros(rows),
        "eligible": np.ones(rows),
        "response": np.zeros(rows),
        "delay": np.ones(rows),
        "funding": np.zeros(rows),
    }
    labels = np.zeros((owners, 20), dtype=bool)
    labels[:, 10:13] = True
    return run_control({-1: public}, {(-1, 0.15): labels}, draws=draws, randomization_seed=randomization_seed)


def run_position_control(worlds, draws=1999, randomization_seed=149003, alpha=0.01):
    """Separate informative-label phase check; behavioral time shifts exempt."""
    if (
        type(draws) is not int
        or draws < 99
        or type(randomization_seed) is not int
        or isinstance(alpha, (bool, np.bool_))
        or not np.isfinite(alpha)
        or not 0 < alpha < 1
    ):
        raise ValueError("invalid_randomization_configuration")
    if not worlds:
        raise ValueError("registered_groups_required")
    alpha = float(alpha)
    started = time.monotonic()
    groups, cache, coverage_issues = [], {}, []
    observed_max = 0.0
    for seed, public in sorted(worlds.items()):
        seed = _registered_seed(seed)
        raw = np.asarray(public["y"])
        if raw.dtype.kind not in "biu" or not np.isin(raw, (0, 1)).all():
            raise ValueError("binary_informative_truth_required")
        if raw.ndim == 1 and len(raw) and len(raw) % 20 == 0:
            labels = raw.reshape(-1, 20).astype(bool)
        elif raw.ndim == 2 and raw.shape[1] == 20 and len(raw):
            labels = raw.astype(bool)
        else:
            raise ValueError("owner_position_truth_shape_required")
        owners = len(labels)
        cases = int(labels.any(axis=1).sum())
        if not cases or not np.isin(labels.sum(axis=1), (0, 3)).all():
            raise ValueError("informative_three_target_case_required")
        if not np.array_equal(public["position"], np.tile(np.arange(20), owners)):
            raise ValueError("owner_position_order_required")
        if "owner" in public and not np.array_equal(public["owner"], np.repeat(np.arange(owners), 20)):
            raise ValueError("owner_position_order_required")
        if not (labels.any(axis=0).all() and (~labels).any(axis=0).all()):
            coverage_issues.append({"seed": seed, "issue": "both_classes_not_present_at_all_20_positions"})
        prepared = PreparedStatistic(np.asarray(public["position"]), "categorical")
        statistic, issue = prepared.evaluate(np.flatnonzero(labels.reshape(-1)))
        observed_max = max(observed_max, statistic)
        cache[seed] = prepared
        groups.append(
            {
                "seed": seed,
                "owners": owners,
                "cases": cases,
                "positive_rows": int(labels.sum()),
                "prevalence": float(labels.mean()),
                "scaled_statistic": statistic,
                "issue": issue,
                "positive_position_counts": labels.sum(axis=0).tolist(),
                "negative_position_counts": (~labels).sum(axis=0).tolist(),
            }
        )
    rng = np.random.default_rng(randomization_seed)
    maxima = np.zeros(draws)
    for draw in range(draws):
        maximum = 0.0
        for group in groups:
            selected = rng.choice(group["owners"], group["cases"], replace=False)
            positions = np.argpartition(rng.random((len(selected), 20)), 2, axis=1)[:, :3]
            positive = (selected[:, None] * 20 + positions).reshape(-1)
            statistic, _ = cache[group["seed"]].evaluate(positive)
            maximum = max(maximum, statistic)
        maxima[draw] = maximum
    exceedances = int((maxima >= observed_max).sum())
    p_value = (1 + exceedances) / (draws + 1)
    significant = p_value <= alpha
    return {
        "status": "invalid" if significant or coverage_issues else "scoped_pass",
        "reason": "informative_position_association_detected"
        if significant
        else "position_support_violation"
        if coverage_issues
        else "no_registered_position_violation_detected",
        "p_value": p_value,
        "alpha": alpha,
        "draws": draws,
        "randomization_seed": randomization_seed,
        "exceedances": exceedances,
        "observed_global_max": observed_max,
        "reference_global_maxima": maxima.tolist(),
        "groups": groups,
        "position_coverage_issues": coverage_issues,
        "panel_contract": {
            "version": "event-v2-informative-position.v1",
            "entries": [{"name": "position", "type": "categorical", "statistic": "TV"}],
            "scaling": "sqrt(n_positive*n_negative/n_total) times TV",
            "randomization": "conditional on actual case count; uniform owners and uniform 3 of 20 positions; independent worlds",
            "global_statistic": "maximum across registered development worlds",
            "p_value": "(1 + number_reference_global_max_ge_observed)/(draws + 1)",
        },
        "fits": 0,
        "elapsed_seconds": time.monotonic() - started,
        "conclusion_scope": "informative truth versus assessed position only; no behavioral-time independence or fraud-quality claim",
    }
