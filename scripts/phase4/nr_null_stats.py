"""Zero-fit, owner-mechanism randomization test of a frozen public proxy panel."""

import numpy as np

from scripts.phase4.event_policy_projector import FEATURE_NAMES

RULE_NAMES = (
    "new_device_unusual",
    "credit_fast_depletion",
    "released_credit_unusual",
    "repeated_declines_velocity",
    "topup_fast_depletion",
    "new_recipient_velocity",
)


def panel_contract():
    entries = [{"name": f"feature/{name}", "type": "numeric", "statistic": "KS"} for name in FEATURE_NAMES]
    entries += [{"name": f"missing/{name}", "type": "categorical", "statistic": "TV"} for name in FEATURE_NAMES]
    for name, kind in (
        ("position", "categorical"),
        ("time_days", "numeric"),
        ("funding", "categorical"),
        ("account", "categorical"),
        ("eligible", "categorical"),
        ("response", "categorical"),
        ("delay", "numeric"),
        ("sequence/length", "numeric"),
        ("sequence/last_kind", "categorical"),
        ("sequence/amount_mean", "numeric"),
        ("sequence/age_mean", "numeric"),
        ("sequence/credit_fraction", "numeric"),
    ):
        entries.append({"name": name, "type": kind, "statistic": "KS" if kind == "numeric" else "TV"})
    entries += [{"name": f"sequence/kind_count/{k}", "type": "numeric", "statistic": "KS"} for k in range(11)]
    entries += [
        {"name": f"rule/{name}/strength/{strength}", "type": "categorical", "statistic": "TV"}
        for strength in range(1, 5)
        for name in (*RULE_NAMES, "any")
    ]
    return {
        "version": "nr01-fixed-panel.v1",
        "entries": entries,
        "numeric_missing": "exclude nonfinite from KS; separate missingness TV",
        "scaling": "sqrt(n_positive*n_negative/n_total) times KS or TV",
        "global_statistic": "maximum scaled statistic across all panel entries and all registered groups",
        "randomization": "uniform case owners without replacement; uniform 3 of 20 positions per case; independent groups",
        "p_value": "(1 + number_reference_global_max_ge_observed)/(draws + 1)",
        "limitation": "finite fixed public panel only; no proof of universal independence",
    }


def build_panel(public):
    x = public["X"]
    if x.ndim != 2 or x.shape[1] != len(FEATURE_NAMES) or public["sequence"].shape != (len(x), 32, 4):
        raise ValueError("public_shape_contract_mismatch")
    if np.isinf(x).any() or not np.isfinite(public["sequence"]).all():
        raise ValueError("nonfinite_public_value")
    panel = {f"feature/{name}": x[:, j] for j, name in enumerate(FEATURE_NAMES)}
    panel.update({f"missing/{name}": ~np.isfinite(x[:, j]) for j, name in enumerate(FEATURE_NAMES)})
    panel.update(
        {
            name: public[name]
            for name in ("position", "time_days", "funding", "account", "eligible", "response", "delay")
        }
    )
    sequence = public["sequence"]
    present = np.any(sequence != 0, axis=2)
    length = present.sum(axis=1)
    denom = np.maximum(length, 1)
    panel["sequence/length"] = length
    panel["sequence/last_kind"] = np.where(length > 0, np.rint(sequence[:, -1, 0] * 10), -1)
    for k in range(11):
        panel[f"sequence/kind_count/{k}"] = (present & (np.rint(sequence[:, :, 0] * 10) == k)).sum(axis=1)
    for name, column in (("amount_mean", 1), ("age_mean", 2), ("credit_fraction", 3)):
        panel[f"sequence/{name}"] = sequence[:, :, column].sum(axis=1) / denom

    def v(name):
        return np.nan_to_num(x[:, FEATURE_NAMES.index(name)], nan=0)

    new = v("recipient_new") == 1
    for strength in range(1, 5):
        unusual = v("amount_to_settled_median") >= 3 * strength
        masks = (
            new & (v("device_changed") == 1) & unusual,
            new & (v("bank_credit_inflow_24h") > 0) & (v("spend_to_inflow_24h") >= 0.7 * strength),
            new & (v("credit_released_24h") > 0) & unusual,
            (v("decline_count_24h") >= 2 * strength) & (v("attempt_count_24h") >= 4 * strength),
            new & (v("own_topup_inflow_24h") > 0) & unusual & (v("spend_to_inflow_24h") >= 0.8 * strength),
            new & unusual & (v("settled_count_24h") >= 3 * strength),
        )
        for name, mask in zip(RULE_NAMES, masks):
            panel[f"rule/{name}/strength/{strength}"] = mask
        panel[f"rule/any/strength/{strength}"] = np.logical_or.reduce(masks)
    if set(panel) != {entry["name"] for entry in panel_contract()["entries"]}:
        raise ValueError("panel_contract_mismatch")
    return panel


class PreparedStatistic:
    """Precompute label-free tie boundaries; per draw touches positive positions."""

    def __init__(self, values, kind):
        values = np.asarray(values)
        self.kind = kind
        self.rows = len(values)
        self.finite = np.isfinite(values)
        finite = values[self.finite]
        unique, inverse, counts = np.unique(finite, return_inverse=True, return_counts=True)
        self.n = len(finite)
        self.constant = len(unique) <= 1
        self.codes = np.full(self.rows, -1, dtype=np.int32)
        self.codes[self.finite] = inverse
        self.counts = counts
        if kind == "numeric":
            ends = np.cumsum(counts)
            starts = ends - counts
            self.ends = np.zeros(self.rows, dtype=np.int32)
            self.starts = np.zeros(self.rows, dtype=np.int32)
            self.ends[self.finite] = ends[inverse]
            self.starts[self.finite] = starts[inverse]

    def evaluate(self, positives):
        if self.constant:
            return 0.0, None
        positives = np.asarray(positives)
        positives = positives[self.finite[positives]]
        m = len(positives)
        if not m or m == self.n:
            return 0.0, "missing_class_in_nonconstant_metric"
        scale = np.sqrt(m * (self.n - m) / self.n)
        if self.kind == "categorical":
            yes = np.bincount(self.codes[positives], minlength=len(self.counts))
            distance = 0.5 * np.abs(yes / m - (self.counts - yes) / (self.n - m)).sum()
        else:
            order = np.argsort(self.ends[positives], kind="stable")
            ends = self.ends[positives[order]]
            starts = self.starts[positives[order]]
            last = np.flatnonzero(np.r_[ends[:-1] != ends[1:], True])
            first = np.r_[0, last[:-1] + 1]
            after = np.abs(self.n * (last + 1) - m * ends[last])
            before = np.abs(self.n * first - m * starts[first])
            distance = max(after.max(), before.max()) / (m * (self.n - m))
        return float(scale * distance), None


def panel_statistics(public, labels):
    panel = build_panel(public)
    positive = np.flatnonzero(np.asarray(labels).reshape(-1))
    result = {}
    for entry in panel_contract()["entries"]:
        statistic, issue = PreparedStatistic(panel[entry["name"]], entry["type"]).evaluate(positive)
        result[entry["name"]] = {"scaled_statistic": statistic, "issue": issue}
    return result


def run_control(worlds, assignments, draws=1999, randomization_seed=121001, alpha=0.01, callback=None):
    import time

    if type(draws) is not int or draws < 99 or not 0 < alpha < 1:
        raise ValueError("invalid_randomization_configuration")
    from scripts.phase4.nr_null_control import case_count

    started = time.monotonic()
    contract = panel_contract()
    cache = {}
    for seed, public in worlds.items():
        panel = build_panel(public)
        cache[seed] = [
            (entry["name"], PreparedStatistic(panel[entry["name"]], entry["type"])) for entry in contract["entries"]
        ]
    groups = []
    unsupported = []
    coverage_issues = []
    observed_max = 0.0
    for (seed, prevalence), labels in sorted(assignments.items()):
        labels = np.asarray(labels)
        if labels.ndim != 2 or labels.shape[1] != 20 or labels.dtype != bool:
            raise ValueError("boolean_owner_position_assignment_required")
        owners = len(labels)
        cases = case_count(owners, prevalence)
        if (
            len(worlds[seed]["X"]) != owners * 20
            or not np.isin(labels.sum(axis=1), (0, 3)).all()
            or labels.sum() != cases * 3
        ):
            raise ValueError("assignment_world_contract_mismatch")
        public = worlds[seed]
        if not np.array_equal(public["position"], np.tile(np.arange(20), owners)):
            raise ValueError("owner_position_order_required")
        if "owner" in public and not np.array_equal(public["owner"], np.repeat(np.arange(owners), 20)):
            raise ValueError("owner_position_order_required")
        if cases == 0 or labels.all():
            raise ValueError("both_diagnostic_classes_required")
        positive = np.flatnonzero(labels.reshape(-1))
        if not (labels.any(axis=0).all() and (~labels).any(axis=0).all()):
            coverage_issues.append(
                {"seed": seed, "prevalence": prevalence, "issue": "both_classes_not_present_at_all_20_positions"}
            )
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
    if not groups:
        raise ValueError("registered_groups_required")
    rng = np.random.default_rng(randomization_seed)
    maxima = np.zeros(draws)
    reference_issues = {}
    for draw in range(draws):
        maximum = 0.0
        for group in groups:
            owners = rng.choice(group["owners"], group["cases"], replace=False)
            # Independent reference implementation of uniform 3-subsets, not
            # a permutation of defective original position-label vectors.
            positions = np.argpartition(rng.random((len(owners), 20)), 2, axis=1)[:, :3]
            positive = (owners[:, None] * 20 + positions).reshape(-1)
            for name, prepared in cache[group["seed"]]:
                statistic, issue = prepared.evaluate(positive)
                if issue:
                    key = (group["seed"], group["prevalence"], name)
                    reference_issues[key] = reference_issues.get(key, 0) + 1
                maximum = max(maximum, statistic)
        maxima[draw] = maximum
        if callback and ((draw + 1) % 25 == 0 or draw + 1 == draws):
            callback(
                {
                    "stage": "global_randomization",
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
    return {
        "status": status,
        "reason": "registered_panel_association_detected"
        if significant
        else "position_support_violation"
        if coverage_issues
        else "unsupported_nonconstant_panel_entries"
        if unsupported or reference_issues
        else "no_registered_panel_violation_detected",
        "p_value": p_value,
        "alpha": alpha,
        "draws": draws,
        "exceedances": exceedances,
        "observed_global_max": observed_max,
        "reference_global_maxima": maxima.tolist(),
        "panel_contract": contract,
        "groups": groups,
        "unsupported_entries": unsupported,
        "position_coverage_issues": coverage_issues,
        "reference_unsupported_entries": [
            {"seed": key[0], "prevalence": key[1], "entry": key[2], "draw_count": count}
            for key, count in reference_issues.items()
        ],
        "fits": 0,
        "elapsed_seconds": time.monotonic() - started,
        "conclusion_scope": "registered synthetic public panel only; non-rejection does not prove universal independence or model quality",
    }


def position_leakage_fixture(draws=1999, randomization_seed=121001):
    """Prespecified small positive test control; never alters main labels."""
    n = 800
    public = dict(
        X=np.zeros((n, len(FEATURE_NAMES))),
        sequence=np.zeros((n, 32, 4)),
        position=np.tile(np.arange(20), 40),
        time_days=np.tile(np.arange(20), 40),
        funding=np.zeros(n),
        account=np.zeros(n),
        eligible=np.ones(n),
        response=np.zeros(n),
        delay=np.ones(n),
    )
    labels = np.zeros((40, 20), bool)
    labels[:, 10:13] = True
    return run_control({-1: public}, {(-1, 0.15): labels}, draws=draws, randomization_seed=randomization_seed)
