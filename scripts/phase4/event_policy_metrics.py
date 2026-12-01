"""Instruction/owner denominators, frozen selection and paired cluster intervals."""

import numpy as np

from scripts.phase4.event_policy_projector import FEATURE_NAMES


def rule_mask(data, strength):
    x = data["X"]

    def v(name):
        return np.nan_to_num(x[:, FEATURE_NAMES.index(name)], nan=0)

    new = v("recipient_new") == 1
    unusual = v("amount_to_settled_median") >= 3 * strength
    return (
        (new & (v("device_changed") == 1) & unusual)
        | (new & (v("bank_credit_inflow_24h") > 0) & (v("spend_to_inflow_24h") >= 0.7 * strength))
        | (new & (v("credit_released_24h") > 0) & unusual)
        | ((v("decline_count_24h") >= 2 * strength) & (v("attempt_count_24h") >= 4 * strength))
        | (new & (v("own_topup_inflow_24h") > 0) & unusual & (v("spend_to_inflow_24h") >= 0.8 * strength))
        | (new & unusual & (v("settled_count_24h") >= 3 * strength))
    )


def actions(data, config, scores=None):
    fired = rule_mask(data, config.get("strength", 1)) if config["mode"] != "ml" else np.zeros(len(data["y"]), bool)
    if config["mode"] != "rules":
        if scores is None:
            raise ValueError("scores_required")
        fired |= scores >= config["threshold"]
    fired &= data.get("eligible", np.ones(len(fired), dtype=bool))
    return np.where(fired, 1 if config["reaction"] == "verify" else 2, 0).astype(np.int8)


def metrics(data, action, *, require_quality=True):
    y = data["y"].astype(bool)
    lawful = (~y) & data["eligible"]
    flagged = action > 0
    hard = (action == 2) | ((action == 1) & (data["response"] == 2))
    tp = int((y & flagged).sum())
    fp = int((lawful & flagged).sum())
    fn = int((y & ~flagged).sum())
    tn = int((lawful & ~flagged).sum())
    owners = np.unique(data["owner"][lawful])
    affected = np.unique(data["owner"][lawful & flagged])

    def ratio(a, b):
        return float(a / b) if b else None

    r = dict(
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        recall=ratio(tp, tp + fn),
        precision=ratio(tp, tp + fp),
        lawful_instructions=int(lawful.sum()),
        active_lawful_owners=len(owners),
        affected_lawful_owners=len(affected),
        false_intervention_per1000=1000 * ratio(fp, int(lawful.sum())) if lawful.any() else None,
        hard_per1000=1000 * ratio(int((lawful & hard).sum()), int(lawful.sum())) if lawful.any() else None,
        affected_owners_per1000=1000 * ratio(len(affected), len(owners)) if len(owners) else None,
    )
    for label, name in ((1, "app"), (2, "ato")):
        m = data["scenario"] == label
        r[name + "_recall"] = ratio(int((m & flagged).sum()), int(m.sum()))
    fraud_cases = np.unique(data["case"][y])
    r["fraud_cases"] = len(fraud_cases)
    r["app_cases"] = len(np.unique(data["case"][data["scenario"] == 1]))
    r["ato_cases"] = len(np.unique(data["case"][data["scenario"] == 2]))
    r["case_recall"] = ratio(len(np.unique(data["case"][y & flagged])), len(fraud_cases))
    # First decision per private fraud case is an evaluation unit, never a feature.
    first = np.flatnonzero(y)[np.unique(data["case"][y], return_index=True)[1]]
    r["early_case_recall"] = float(flagged[first].mean()) if len(first) else None
    r["inconvenience_passed"] = all(
        r[k] is not None and r[k] <= bound
        for k, bound in [("false_intervention_per1000", 10), ("hard_per1000", 1), ("affected_owners_per1000", 50)]
    )
    r["sample_sufficient"] = r["fraud_cases"] >= 150 and r["app_cases"] >= 50 and r["ato_cases"] >= 50
    r["quality_passed"] = r["sample_sufficient"] and all(
        r[k] is not None and r[k] >= bound for k, bound in [("recall", 0.6), ("app_recall", 0.5), ("ato_recall", 0.5)]
    )
    r["passed"] = r["inconvenience_passed"] and (r["quality_passed"] if require_quality else True)
    r["mean_added_wait_seconds"] = float(
        np.where(
            action == 2,
            np.where(data["response"] == 1, data["delay"].astype(np.int64), 86400),
            np.where(action == 1, np.where(data["response"] == 2, 600, data["delay"].astype(np.int64)), 0),
        ).mean()
    )
    return r


def cluster_intervals(data, action, seed=99001, draws=300):
    """Owner bootstrap retains cases, multiple accounts, and repeated instructions."""
    owners, inverse = np.unique(data["owner"], return_inverse=True)
    size = len(owners)
    y = data["y"].astype(bool)
    lawful = (~y) & data["eligible"]
    flagged = action > 0
    columns = np.column_stack(
        [
            np.bincount(inverse, weights=x, minlength=size)
            for x in (
                y & flagged,
                y,
                lawful & flagged,
                lawful,
                lawful & ((action == 2) | ((action == 1) & (data["response"] == 2))),
                (data["scenario"] == 1) & flagged,
                data["scenario"] == 1,
                (data["scenario"] == 2) & flagged,
                data["scenario"] == 2,
            )
        ]
    )
    cases, first, case_inverse = np.unique(data["case"][y], return_index=True, return_inverse=True)
    fraud_positions = np.flatnonzero(y)
    first_positions = fraud_positions[first]
    case_hit = np.bincount(case_inverse, weights=flagged[y], minlength=len(cases)) > 0
    case_owners = inverse[first_positions]
    cases_by_owner = np.column_stack(
        [
            np.bincount(case_owners, weights=weights, minlength=size)
            for weights in (case_hit, np.ones(len(cases)), flagged[first_positions])
        ]
    )
    affected = np.bincount(inverse, weights=lawful & flagged, minlength=size) > 0
    active = np.bincount(inverse, weights=lawful, minlength=size) > 0
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(draws):
        sampled = rng.integers(0, size, size)
        sums = columns[sampled].sum(axis=0)
        cs = cases_by_owner[sampled].sum(axis=0)
        values.append(
            [
                sums[0] / max(sums[1], 1),
                1000 * sums[2] / max(sums[3], 1),
                1000 * sums[4] / max(sums[3], 1),
                1000 * affected[sampled].sum() / max(active[sampled].sum(), 1),
                sums[5] / max(sums[6], 1),
                sums[7] / max(sums[8], 1),
                cs[0] / max(cs[1], 1),
                cs[2] / max(cs[1], 1),
            ]
        )
    return {
        name: np.quantile(np.asarray(values)[:, j], [0.025, 0.975]).tolist()
        for j, name in enumerate(
            (
                "recall",
                "false_intervention_per1000",
                "hard_per1000",
                "affected_owners_per1000",
                "app_recall",
                "ato_recall",
                "case_recall",
                "early_case_recall",
            )
        )
    }


def choose(groups, scores, configs):
    """One algorithm, global threshold, tuning only; allow-all isn't quality success."""
    best = None
    best_key = None
    attempts = []
    pooled = np.concatenate(scores) if scores is not None else None
    thresholds = (
        [None]
        if pooled is None
        else sorted(set([1.000001, *np.quantile(pooled, np.linspace(0.90, 1, 41)).tolist()]), reverse=True)
    )
    for ordinal, base in enumerate(configs):
        for threshold in [None] if base["mode"] == "rules" else thresholds:
            config = dict(base)
            if threshold is not None:
                config["threshold"] = threshold
            result = [
                metrics(d, actions(d, config, None if scores is None else scores[j])) for j, d in enumerate(groups)
            ]
            feasible = all(m["inconvenience_passed"] for m in result)
            recall = float(np.mean([m["recall"] for m in result]))
            key = (
                int(feasible),
                recall,
                -max(m["false_intervention_per1000"] for m in result),
                -ordinal,
                threshold or 0,
            )
            attempts.append(dict(config=config, feasible=feasible, macro_recall=recall))
            if best_key is None or key > best_key:
                best_key = key
                best = dict(config=config, metrics=result, feasible=feasible, macro_recall=recall)
    best["selection_attempts"] = attempts
    return best
