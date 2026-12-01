"""Descriptive endpoint tables and genuinely paired owner bootstrap."""

import numpy as np


def _ratio(numerator, denominator, scale=1):
    return float(scale * numerator / denominator) if denominator else None


def case_units(data, action):
    """Return chronological first decisions and any-hit cases, including unfunded fraud."""
    fraud = np.flatnonzero(data["y"])
    rows = []
    for case in np.unique(data["case"][fraud]):
        positions = fraud[data["case"][fraud] == case]
        if len(np.unique(data["owner"][positions])) != 1:
            raise ValueError("case_owner_alignment_required")
        order = np.lexsort((data["position"][positions], data["time_days"][positions]))
        first = int(positions[order[0]])
        rows.append((first, bool((action[positions] > 0).any()), bool(action[first] > 0)))
    return rows


def private_masks(data, metadata):
    """Validate diagnostic owner joins; never expose these masks to the learner."""
    diagnostics = metadata["owner_diagnostics"]
    mapping = {row["owner"]: row for row in diagnostics}
    owners = set(data["owner"].tolist())
    if len(mapping) != len(diagnostics) or set(mapping) != owners:
        raise ValueError("private_owner_alignment_required")
    for row in diagnostics:
        if row["private_scenario"] not in ("lawful", "app", "ato") or type(row["baseline_urgent"]) is not bool:
            raise ValueError("invalid_private_diagnostic")
        if row["private_scenario"] == "app" and type(row["app_shift"]) is not bool:
            raise ValueError("invalid_private_diagnostic")
    lawful = np.array([mapping[owner]["private_scenario"] == "lawful" for owner in data["owner"]])
    urgent = np.array([mapping[owner]["baseline_urgent"] for owner in data["owner"]])
    shifted = np.array([mapping[owner]["app_shift"] is True for owner in data["owner"]])
    target = np.array(
        [
            int(position) in mapping[owner]["phase_slots"]
            for owner, position in zip(data["owner"], data["position"], strict=True)
        ]
    )
    expected_scenario = np.array(
        [{"lawful": 0, "app": 1, "ato": 2}[mapping[owner]["private_scenario"]] for owner in data["owner"]]
    )
    if (lawful & data["y"]).any() or not np.array_equal(data["scenario"], np.where(data["y"], expected_scenario, 0)):
        raise ValueError("private_truth_alignment_required")
    return dict(lawful_owner=lawful, urgent=urgent, shifted=shifted, target=target)


def _score_summary(scores, mask):
    values = scores[mask] if scores is not None else np.array([])
    return dict(
        rows=len(values),
        median=float(np.median(values)) if len(values) else None,
        minimum=float(values.min()) if len(values) else None,
        maximum=float(values.max()) if len(values) else None,
    )


def endpoint_table(data, action, metadata, scores=None):
    """Use private labels only for evaluation, preserving instruction denominators."""
    y, eligible, flagged = data["y"].astype(bool), data["eligible"].astype(bool), action > 0
    masks = private_masks(data, metadata)
    cases = case_units(data, action)
    hits = sum(hit for _, hit, _ in cases)
    early = sum(first for _, _, first in cases)
    case_summary = dict(
        total=len(cases),
        detected=hits,
        first_detected=early,
        later_only=hits - early,
        fully_missed=len(cases) - hits,
        case_recall=_ratio(hits, len(cases)),
        first_payment_recall=_ratio(early, len(cases)),
        later_only_rate=_ratio(hits - early, len(cases)),
        fully_missed_rate=_ratio(len(cases) - hits, len(cases)),
    )

    def fraud_group(mask):
        rows, detected = int(mask.sum()), int((mask & flagged).sum())
        return dict(
            fraud_rows=rows,
            detected=detected,
            missed=rows - detected,
            recall=_ratio(detected, rows),
            owners=len(np.unique(data["owner"][mask])),
            scores=_score_summary(scores, mask),
        )

    def lawful_group(mask):
        mask = mask & ~y & eligible
        rows = int(mask.sum())
        fp = int((mask & flagged).sum())
        active = len(np.unique(data["owner"][mask]))
        affected = len(np.unique(data["owner"][mask & flagged]))
        return dict(
            eligible_rows=rows,
            false_interventions=fp,
            false_intervention_per1000=_ratio(fp, rows, 1000),
            active_owners=active,
            affected_owners=affected,
            affected_owners_per1000=_ratio(affected, active, 1000),
            scores=_score_summary(scores, mask),
        )

    cohorts = dict(
        urgent=masks["lawful_owner"] & masks["urgent"],
        regular=masks["lawful_owner"] & ~masks["urgent"],
        fraud_owner_lawful_rows=~masks["lawful_owner"],
    )
    lawful = {name: lawful_group(mask) for name, mask in cohorts.items()}
    total_lawful_fp = int((~y & eligible & flagged).sum())
    if sum(row["false_interventions"] for row in lawful.values()) != total_lawful_fp:
        raise ValueError("lawful_false_intervention_partition_failed")
    app_cells = {
        f"{shift_name}_{urgent_name}": fraud_group(y & (data["scenario"] == 1) & shift_mask & urgent_mask)
        for shift_name, shift_mask in (("shift", masks["shifted"]), ("no_shift", ~masks["shifted"]))
        for urgent_name, urgent_mask in (("urgent", masks["urgent"]), ("regular", ~masks["urgent"]))
    }
    fraud = dict(
        rows=int(y.sum()),
        detected=int((y & flagged).sum()),
        missed=int((y & ~flagged).sum()),
        eligible_rows=int((y & eligible).sum()),
        ineligible_rows=int((y & ~eligible).sum()),
        ineligible_missed=int((y & ~eligible & ~flagged).sum()),
        eligible_missed=int((y & eligible & ~flagged).sum()),
    )
    return dict(
        cases=case_summary,
        fraud=fraud,
        lawful_cohorts=lawful,
        lawful_target_positions={name: lawful_group(mask & masks["target"]) for name, mask in cohorts.items()},
        app_cross_cells=app_cells,
        planned_funding_source_cohorts={
            name: fraud_group(y & (data["funding"] == code))
            for code, name in enumerate(("own_topup", "salary", "bank_credit", "unknown_external"))
        },
        definitions={
            "lawful_cohorts": "private lawful-owner class; eligible truth-negative rows; mixed fraud-owner lawful rows separate",
            "app_urgency": "independent baseline_urgent crossed with app_shift; no_shift does not mean unchanged behavior",
            "funding": "planned owner-level source category, repeated before actual inflow and even after failed bank draw; not as-of funding or a causal effect",
            "first_payment": "chronological first true-fraud request per case, including ineligible requests",
        },
    )


def owner_statistics(data, action, metadata):
    """Owner sufficient statistics for ratios, without substituting empty denominators."""
    owners, inverse = np.unique(data["owner"], return_inverse=True)
    n = len(owners)
    y, eligible, flagged = data["y"].astype(bool), data["eligible"].astype(bool), action > 0
    lawful = ~y & eligible
    hard = (action == 2) | ((action == 1) & (data["response"] == 2))
    masks = private_masks(data, metadata)

    def count(mask):
        return np.bincount(inverse, weights=mask, minlength=n)

    ratios = {}

    def add(name, numerator, denominator, scale=1):
        ratios[name] = (count(numerator), count(denominator), scale)

    add("recall", y & flagged, y)
    add("app_recall", (data["scenario"] == 1) & flagged, data["scenario"] == 1)
    add("ato_recall", (data["scenario"] == 2) & flagged, data["scenario"] == 2)
    add("false_intervention_per1000", lawful & flagged, lawful, 1000)
    add("hard_per1000", lawful & hard, lawful, 1000)
    ratios["affected_owners_per1000"] = (count(lawful & flagged) > 0, count(lawful) > 0, 1000)
    cases = case_units(data, action)
    case_counts = np.zeros((n, 4), float)
    for first, hit, early in cases:
        case_counts[inverse[first]] += [1, int(hit), int(early), int(hit and not early)]
    for name, index in (("case_recall", 1), ("early_case_recall", 2), ("later_only_case_rate", 3)):
        ratios[name] = (case_counts[:, index], case_counts[:, 0], 1)
    ratios["fully_missed_case_rate"] = (case_counts[:, 0] - case_counts[:, 1], case_counts[:, 0], 1)
    add("funding_ineligible_miss_fraction", y & ~eligible & ~flagged, y)
    add("eligible_fraud_recall", y & eligible & flagged, y & eligible)
    for name, mask in (
        ("urgent", masks["lawful_owner"] & masks["urgent"]),
        ("regular", masks["lawful_owner"] & ~masks["urgent"]),
        ("fraud_owner_lawful", ~masks["lawful_owner"]),
    ):
        cohort = lawful & mask
        add(f"lawful_{name}_fp_per1000", cohort & flagged, cohort, 1000)
        ratios[f"lawful_{name}_affected_per1000"] = (count(cohort & flagged) > 0, count(cohort) > 0, 1000)
    for shift_name, shift_mask in (("shift", masks["shifted"]), ("no_shift", ~masks["shifted"])):
        for urgent_name, urgent_mask in (("urgent", masks["urgent"]), ("regular", ~masks["urgent"])):
            cohort = y & (data["scenario"] == 1) & shift_mask & urgent_mask
            add(f"app_{shift_name}_{urgent_name}_recall", cohort & flagged, cohort)
    for code, name in enumerate(("own_topup", "salary", "bank_credit", "unknown_external")):
        cohort = y & (data["funding"] == code)
        add(f"funding_{name}_recall", cohort & flagged, cohort)
    return dict(
        owners=owners,
        endpoint_names=list(ratios),
        numerators=np.column_stack([row[0] for row in ratios.values()]),
        denominators=np.column_stack([row[1] for row in ratios.values()]),
        scales=np.array([row[2] for row in ratios.values()]),
    )


def _interval(value, point, level):
    valid = value[np.isfinite(value)]
    tail = (1 - level) / 2
    return dict(
        point=point,
        interval=np.quantile(valid, [tail, 1 - tail]).tolist() if len(valid) else None,
        valid_draws=len(valid),
        invalid_draws=len(value) - len(valid),
    )


def paired_bootstrap(statistics, weights, *, level=0.95):
    """Use supplied identical owner multiplicities for every paired endpoint."""
    if not 0 < level < 1 or not {"A", "B"}.issubset(statistics):
        raise ValueError("paired_bootstrap_contract_required")
    first = statistics["A"]
    if (
        weights.ndim != 2
        or weights.shape[1] != len(first["owners"])
        or weights.dtype.kind not in "iu"
        or not len(weights)
        or (weights < 0).any()
        or not (weights.sum(axis=1) == len(first["owners"])).all()
    ):
        raise ValueError("owner_weights_alignment_required")
    names = first["endpoint_names"]
    draws, points, intervals = {}, {}, {}
    for representation, stats in statistics.items():
        if stats["endpoint_names"] != names or not np.array_equal(stats["owners"], first["owners"]):
            raise ValueError("paired_owner_alignment_required")
        numerator = weights @ stats["numerators"]
        denominator = weights @ stats["denominators"]
        value = np.full(numerator.shape, np.nan)
        np.divide(numerator * stats["scales"], denominator, out=value, where=denominator > 0)
        point = [
            _ratio(a, b, scale)
            for a, b, scale in zip(
                stats["numerators"].sum(axis=0), stats["denominators"].sum(axis=0), stats["scales"], strict=True
            )
        ]
        points[representation] = point
        draws[representation] = value
        intervals[representation] = {
            name: _interval(value[:, index], point[index], level) for index, name in enumerate(names)
        }
    delta_draws = draws["B"] - draws["A"]
    delta_points = [
        b - a if a is not None and b is not None else None for a, b in zip(points["A"], points["B"], strict=True)
    ]
    return dict(
        endpoint_names=names,
        intervals=intervals,
        draws=draws,
        delta_draws=delta_draws,
        delta_B_minus_A={
            name: _interval(delta_draws[:, index], delta_points[index], level) for index, name in enumerate(names)
        },
    )


def aggregate_families(results, *, level=0.95):
    """Equal-family macro endpoints; any missing family denominator stays missing."""
    if len(results) != 3 or any(row["endpoint_names"] != results[0]["endpoint_names"] for row in results):
        raise ValueError("three_complete_families_required")
    names = results[0]["endpoint_names"]
    intervals, macro_draws = {}, {}
    for representation in results[0]["draws"]:
        values = [row["draws"][representation] for row in results]
        if any(value.shape != values[0].shape for value in values):
            raise ValueError("three_complete_families_required")
        macro_draws[representation] = np.mean(np.stack(values), axis=0)
        intervals[representation] = {}
        for index, name in enumerate(names):
            points = [row["intervals"][representation][name]["point"] for row in results]
            point = float(np.mean(points)) if all(value is not None for value in points) else None
            intervals[representation][name] = _interval(macro_draws[representation][:, index], point, level)
    delta_draws = macro_draws["B"] - macro_draws["A"]
    deltas = {}
    for index, name in enumerate(names):
        a, b = intervals["A"][name]["point"], intervals["B"][name]["point"]
        deltas[name] = _interval(delta_draws[:, index], b - a if a is not None and b is not None else None, level)
    return dict(
        endpoint_names=names,
        intervals=intervals,
        delta_B_minus_A=deltas,
        draws=macro_draws,
        delta_draws=delta_draws,
        aggregation="equal mean over all three families; never omit empty denominators",
    )
