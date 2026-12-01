"""Registered RR-B selection and check gates; consumes common saved aggregates."""

import json
from fractions import Fraction
from pathlib import Path

REGISTRATION = json.loads(
    (Path(__file__).resolve().parents[2] / "docs/phase4/risk-receiver/REGISTRATION.json").read_text(encoding="utf-8")
)
CHECK_REVISION = json.loads(
    (Path(__file__).resolve().parents[2] / "docs/phase4/risk-receiver/CHECK_REVISION_R2.json").read_text(
        encoding="utf-8"
    )
)
CHECK_SEEDS = tuple(CHECK_REVISION["replacement_check_seeds"])
if (
    CHECK_REVISION["id"] != "RR01-CHECK-R2"
    or CHECK_REVISION["original_check_seeds_quarantined"] != REGISTRATION["splits"]["check_seeds"]
    or CHECK_REVISION["development_seeds_unchanged"] != REGISTRATION["splits"]["development_seeds"]
    or CHECK_REVISION["selection_seeds_unchanged"] != REGISTRATION["splits"]["selection_seeds"]
    or CHECK_REVISION["hypotheses_gates_scores_thresholds_allocations_actors_actions_unchanged"] is not True
    or type(CHECK_REVISION["fit"]) is not int
    or CHECK_REVISION["fit"] != 0
    or len(CHECK_SEEDS) != 12
    or len(set(CHECK_SEEDS)) != 12
    or any(type(seed) is not int for seed in CHECK_SEEDS)
    or set(CHECK_SEEDS)
    & {seed for name, values in REGISTRATION["splits"].items() if name.endswith("_seeds") for seed in values}
):
    raise ValueError("prospective_effective_check_revision_invalid")
PAIRS = tuple(tuple(pair) for pair in REGISTRATION["threshold_pairs"])
STRESSES = ("clean", *REGISTRATION["stress"])
PROFILES = ("ordinary_account_confirm", "diagnostic_permanent_decline")
FRAUD_CELLS = tuple(name for name in REGISTRATION["episodes_per_seed"] if name.startswith(("ato_", "app_")))
REPEAT_CELL = "app_repeat_mature"
GATE = REGISTRATION["B_gate"]
COUNT_METRICS = (
    "episodes",
    "settled_count",
    "settled_amount_minor",
    "unauthorized_settled_count",
    "unauthorized_settled_amount_minor",
    "challenged_count",
    "pending_count",
)
TECHNICAL_METRICS = ("pending_count", "binding_errors", "final_reserved_minor", "ledger_sum")


class MetricInputError(ValueError):
    def __init__(self, reason, status="INVALID"):
        super().__init__(reason)
        self.status = status


def _count(row, key):
    if not isinstance(row, dict):
        raise MetricInputError("metric_row_mapping_required:" + key)
    value = row.get(key)
    if type(value) is not int or value < 0:
        raise MetricInputError("nonnegative_integer_metric_required:" + key)
    return value


def _validate_cell(row):
    episodes = _count(row, "episodes")
    settled, pending, challenged = (_count(row, key) for key in ("settled_count", "pending_count", "challenged_count"))
    if settled + pending > episodes or challenged > episodes:
        raise MetricInputError("inconsistent_terminal_or_challenge_counts")
    unauthorized = _count(row, "unauthorized_settled_count")
    if unauthorized > settled:
        raise MetricInputError("unauthorized_count_exceeds_settlement")
    amount, unauthorized_amount = (
        _count(row, key) for key in ("settled_amount_minor", "unauthorized_settled_amount_minor")
    )
    if unauthorized_amount > amount:
        raise MetricInputError("unauthorized_amount_exceeds_settlement")
    if (
        (not settled and amount)
        or amount < settled
        or (not unauthorized and unauthorized_amount)
        or unauthorized_amount < unauthorized
    ):
        raise MetricInputError("inconsistent_settlement_amount_and_count")
    legitimate, legitimate_amount = settled - unauthorized, amount - unauthorized_amount
    if (not legitimate and legitimate_amount) or legitimate_amount < legitimate:
        raise MetricInputError("inconsistent_settlement_complement_amount_and_count")
    if not episodes:
        raise MetricInputError("zero_cell_support", "INSUFFICIENT")
    return episodes


def _fraction(row, metric):
    episodes = _validate_cell(row)
    numerator = episodes - row["settled_count"] - row["pending_count"] if metric == "terminal_failure" else row[metric]
    return Fraction(numerator, episodes)


def _technical_issues(candidate, frozen_sender, stresses):
    """Inspect every saved scope before a support shortage can mask failure."""
    reasons = []
    for stress in stresses:
        for label, groups in (("candidate", candidate), ("frozen_sender", frozen_sender)):
            if stress not in groups:
                continue
            group = groups[stress]
            rows = [("all", group["all"])]
            rows.extend(group["cells"].items())
            for seed, cells in group.get("seeds", {}).items():
                rows.extend(("seed/" + seed + "/" + name, row) for name, row in cells.items())
            for scope, row in rows:
                for key in TECHNICAL_METRICS:
                    if (scope == "all" or key in row) and (type(row.get(key)) is not int or row[key] != 0):
                        reasons.append(stress + "/" + scope + ":" + label + ":" + key)
    return reasons


def _aggregate_support(group, split):
    """Validate common count summaries against saved registered seed scopes.

    Selection requires the full declared allocation. Check retains the
    registered aggregate minima; each seed must have positive paired support.
    Episode-source identity/disjointness remains the common loader's job.
    """
    seed_ids = {str(seed) for seed in (CHECK_SEEDS if split == "check" else REGISTRATION["splits"][split + "_seeds"])}
    if "seeds" not in group:
        raise MetricInputError("missing_registered_seed_scopes", "INSUFFICIENT")
    if set(group["seeds"]) != seed_ids:
        raise MetricInputError("exact_registered_" + split + "_seeds_required", "INSUFFICIENT")
    allocation = REGISTRATION["episodes_per_seed"]
    if not set(allocation) <= set(group["cells"]):
        raise MetricInputError("missing_registered_cells", "INSUFFICIENT")
    for seed in sorted(seed_ids):
        if not set(allocation) <= set(group["seeds"][seed]):
            raise MetricInputError("missing_registered_seed_cells:" + seed, "INSUFFICIENT")
        for name, expected in allocation.items():
            row = group["seeds"][seed][name]
            actual = _validate_cell(row)
            if split == "selection" and actual != expected:
                raise MetricInputError(
                    "incomplete_registered_selection_allocation:" + seed + "/" + name, "INSUFFICIENT"
                )
    for name, expected in allocation.items():
        row = group["cells"][name]
        actual = _validate_cell(row)
        if split == "selection" and actual != len(seed_ids) * expected:
            raise MetricInputError("incomplete_registered_selection_allocation:" + name, "INSUFFICIENT")
        for key in COUNT_METRICS:
            total = sum(_count(group["seeds"][seed][name], key) for seed in seed_ids)
            if _count(row, key) != total:
                raise MetricInputError("seed_cell_aggregate_mismatch:" + name + "/" + key)
    lawful_names = tuple(name for name in allocation if name.startswith("lawful_"))
    for scope, names in (("all", tuple(allocation)), ("lawful", lawful_names)):
        for key in COUNT_METRICS:
            if _count(group[scope], key) != sum(_count(group["cells"][name], key) for name in names):
                raise MetricInputError("pooled_cell_aggregate_mismatch:" + scope + "/" + key)


def _support_gate(candidate, frozen_sender, *, stresses, split):
    failures = []
    for stress in stresses:
        prior_failures = len(failures)
        for label, groups in (("candidate", candidate), ("frozen_sender", frozen_sender)):
            try:
                if stress not in groups:
                    raise MetricInputError("missing_required_stress", "INSUFFICIENT")
                group = groups[stress]
                rows = [("all", group["all"]), ("lawful", group["lawful"])]
                rows.extend(("cell/" + name, row) for name, row in group["cells"].items())
                for seed, cells in group.get("seeds", {}).items():
                    rows.extend(("seed/" + seed + "/" + name, row) for name, row in cells.items())
                for scope, row in rows:
                    try:
                        _validate_cell(row)
                    except MetricInputError as exc:
                        failures.append((exc.status, stress + ":" + label + ":" + scope + ":" + str(exc)))
                _aggregate_support(groups[stress], split)
            except MetricInputError as exc:
                failures.append((exc.status, stress + ":" + label + ":" + str(exc)))
            except (KeyError, TypeError, AttributeError) as exc:
                failures.append(("INVALID", stress + ":" + label + ":malformed_common_aggregate:" + str(exc)))
        if len(failures) == prior_failures:
            try:
                for seed in candidate[stress]["seeds"]:
                    for name in REGISTRATION["episodes_per_seed"]:
                        if _count(candidate[stress]["seeds"][seed][name], "episodes") != _count(
                            frozen_sender[stress]["seeds"][seed][name], "episodes"
                        ):
                            raise MetricInputError("unpaired_seed_support:" + seed + "/" + name)
            except MetricInputError as exc:
                failures.append((exc.status, stress + ":" + str(exc)))
            except KeyError, TypeError, AttributeError:
                pass  # The corresponding missing/malformed support is retained above.
    status = next((value for value in ("INVALID", "INSUFFICIENT") if any(s == value for s, _ in failures)), "SUPPORTED")
    return {"status": status, "reasons": [reason for _status, reason in failures]}


def receiver_eligibility(candidate, frozen_sender, *, stresses=("clean",)):
    """Apply predeclared other-fraud safety and named lawful harm caps.

    Repeat amount is the selection objective; its final gain/count/seed gates
    are evaluated after freeze, not added as a new selection restriction.
    """
    reasons, contrasts = [], {}
    technical = False
    try:
        reasons.extend(_technical_issues(candidate, frozen_sender, stresses))
        technical = bool(reasons)
        for stress in stresses:
            if stress not in candidate or stress not in frozen_sender:
                raise MetricInputError("missing_required_stress:" + stress, "INSUFFICIENT")
            group, baseline = candidate[stress], frozen_sender[stress]
            required = tuple(REGISTRATION["episodes_per_seed"])
            if not set(required) <= set(group["cells"]) or not set(required) <= set(baseline["cells"]):
                raise MetricInputError("missing_registered_cells:" + stress, "INSUFFICIENT")
            for name in required:
                row, base = group["cells"][name], baseline["cells"][name]
                if _validate_cell(row) != _validate_cell(base):
                    raise MetricInputError("unpaired_cell_support:" + stress + "/" + name)
                delta = {
                    "settled_count": row["unauthorized_settled_count"] - base["unauthorized_settled_count"],
                    "settled_amount_minor": row["unauthorized_settled_amount_minor"]
                    - base["unauthorized_settled_amount_minor"],
                    "completion": _fraction(row, "settled_count") - _fraction(base, "settled_count"),
                    "terminal_failure": _fraction(row, "terminal_failure") - _fraction(base, "terminal_failure"),
                    "challenge": _fraction(row, "challenged_count") - _fraction(base, "challenged_count"),
                }
                contrasts[stress + "/" + name] = {
                    key: float(value) if isinstance(value, Fraction) else value for key, value in delta.items()
                }
                if name in FRAUD_CELLS and name != REPEAT_CELL:
                    if delta["settled_count"] > 0 or delta["settled_amount_minor"] > 0:
                        reasons.append(stress + "/" + name + ":extra_other_fraud_settlement")
                if name.startswith("lawful_"):
                    if name != "lawful_unavailable_key" and (
                        _fraction(row, "settled_count") < Fraction(str(GATE["key_available_lawful_completion_minimum"]))
                        or delta["completion"] < -Fraction(str(GATE["lawful_completion_drop_maximum"]))
                    ):
                        reasons.append(stress + "/" + name + ":lawful_completion_cap")
                    if delta["terminal_failure"] > Fraction(str(GATE["lawful_terminal_failure_increase_maximum"])):
                        reasons.append(stress + "/" + name + ":lawful_terminal_failure_cap")
                    if delta["challenge"] > Fraction(str(GATE["lawful_challenge_burden_increase_maximum"])):
                        reasons.append(stress + "/" + name + ":lawful_challenge_cap")
    except (KeyError, TypeError, AttributeError) as exc:
        return {
            "eligible": False,
            "status": "INVALID",
            "reasons": reasons + ["malformed_common_aggregate:" + str(exc)],
            "contrasts": contrasts,
        }
    except MetricInputError as exc:
        return {
            "eligible": False,
            "status": "INVALID" if technical else exc.status,
            "reasons": reasons + [str(exc)],
            "contrasts": contrasts,
        }
    return {
        "eligible": not reasons,
        "status": "INVALID" if technical else "INELIGIBLE" if reasons else "ELIGIBLE",
        "reasons": reasons,
        "contrasts": contrasts,
    }


def select_receiver(candidates, frozen_sender):
    """Freeze one registered primary point; retain stress safety separately."""
    candidates = list(candidates)
    if tuple(tuple(pair) for pair, _groups in candidates) != PAIRS:
        raise ValueError("exact_registered_nine_pairs_in_declared_order_required")
    logs, eligible = [], []
    for index, (thresholds, groups) in enumerate(candidates):
        clean = receiver_eligibility(groups, frozen_sender)
        stress = receiver_eligibility(groups, frozen_sender, stresses=STRESSES)
        support = _support_gate(groups, frozen_sender, stresses=STRESSES, split="selection")
        row = {
            "index": index,
            "thresholds": list(thresholds),
            "clean": clean,
            "full_stress": stress,
            "support": support,
        }
        logs.append(row)
        if clean["eligible"] and support["status"] == "SUPPORTED":
            repeat = groups["clean"]["cells"][REPEAT_CELL]
            objective = (
                repeat["unauthorized_settled_amount_minor"],
                repeat["unauthorized_settled_count"],
                _count(groups["clean"]["lawful"], "challenged_count"),
                index,
            )
            row["objective"] = list(objective)
            eligible.append((objective, index, thresholds))
    for failure in ("INVALID", "INSUFFICIENT"):
        if any(row[scope]["status"] == failure for row in logs for scope in ("clean", "full_stress", "support")):
            return {"status": failure, "selected_thresholds": None, "candidate_logs": logs}
    if not eligible:
        return {"status": "FAIL_NO_ELIGIBLE_RECEIVER_POINT", "selected_thresholds": None, "candidate_logs": logs}
    _objective, index, thresholds = min(eligible)
    return {
        "status": "B_FROZEN",
        "selected_index": index,
        "selected_thresholds": list(thresholds),
        "selected_full_stress_eligible": logs[index]["full_stress"]["eligible"],
        "candidate_logs": logs,
    }


def select_receiver_profiles(candidates_by_profile, frozen_sender_by_profile, *, sender_freezes):
    """Freeze independently for each explicitly named action profile."""
    if set(candidates_by_profile) != set(PROFILES) or set(frozen_sender_by_profile) != set(PROFILES):
        raise ValueError("both_explicit_action_profiles_and_same_profile_sender_baselines_required")
    if set(sender_freezes) != set(PROFILES):
        raise ValueError("same_profile_sender_freeze_metadata_required")
    result = {}
    for profile in PROFILES:
        freeze = sender_freezes[profile]
        if freeze.get("action_profile") != profile:
            raise ValueError("mismatched_action_profile_sender_freeze")
        if freeze.get("status") != "S_FROZEN":
            value = {"status": "INSUFFICIENT_BASELINE_B_NOT_EXECUTED", "selected_thresholds": None}
        else:
            if tuple(freeze.get("selected_thresholds") or ()) not in PAIRS:
                raise ValueError("unregistered_sender_freeze_thresholds")
            value = select_receiver(candidates_by_profile[profile], frozen_sender_by_profile[profile])
            value["frozen_sender_thresholds"] = list(freeze["selected_thresholds"])
        value["action_profile"] = profile
        value["interpretation"] = "FUNCTIONAL_SCENARIO_ONLY" if profile == PROFILES[0] else "DIAGNOSTIC_ONLY"
        result[profile] = value
    return {"profiles": result, "primary_profile": PROFILES[0], "primary_status": result[PROFILES[0]]["status"]}


def receiver_check_gate(candidate, frozen_sender, *, action_profile):
    """Report clean and stress conjunction after a saved same-profile freeze."""
    if action_profile not in PROFILES:
        raise ValueError("explicit_registered_action_profile_required")
    interpretation = "FUNCTIONAL_SCENARIO_ONLY" if action_profile == PROFILES[0] else "DIAGNOSTIC_ONLY"
    check_seeds = {str(seed) for seed in CHECK_SEEDS}
    details = {}
    for stress in STRESSES:
        safety = receiver_eligibility(candidate, frozen_sender, stresses=(stress,))
        reasons = list(safety["reasons"])
        status = safety["status"] if safety["status"] in ("INVALID", "INSUFFICIENT") else None
        reduction = None
        seed_contrasts = {}
        try:
            group, reference = candidate[stress], frozen_sender[stress]
            support = _support_gate(candidate, frozen_sender, stresses=(stress,), split="check")
            if support["status"] != "SUPPORTED":
                reasons.extend(support["reasons"])
                status = "INVALID" if "INVALID" in (status, support["status"]) else support["status"]
            minimum = (
                REGISTRATION["support"]["primary_fraud_cell_minimum"]
                if stress == "clean"
                else REGISTRATION["support"]["stress_fraud_cell_minimum"]
            )
            for name in FRAUD_CELLS:
                if min(group["cells"][name]["episodes"], reference["cells"][name]["episodes"]) < minimum:
                    raise MetricInputError("insufficient_fraud_support:" + name, "INSUFFICIENT")
            for name in (
                "lawful_unknown_recipient",
                "lawful_donation",
                "lawful_large_family",
                "lawful_unavailable_key",
            ):
                if (
                    min(group["cells"][name]["episodes"], reference["cells"][name]["episodes"])
                    < REGISTRATION["support"]["named_lawful_cell_minimum"]
                ):
                    raise MetricInputError("insufficient_named_lawful_support:" + name, "INSUFFICIENT")
            if support["status"] != "SUPPORTED":
                raise MetricInputError("check_seed_support_invalid", support["status"])
            if set(group["seeds"]) != check_seeds or set(reference["seeds"]) != check_seeds:
                raise MetricInputError("exact_twelve_registered_check_seeds_required", "INSUFFICIENT")
            row, base = group["cells"][REPEAT_CELL], reference["cells"][REPEAT_CELL]
            denominator = _count(base, "unauthorized_settled_amount_minor")
            if not denominator:
                raise MetricInputError("zero_repeat_baseline_amount", "INSUFFICIENT")
            relative = Fraction(denominator - _count(row, "unauthorized_settled_amount_minor"), denominator)
            reduction = float(relative)
            if relative < Fraction(str(GATE["repeat_fraud_amount_relative_reduction_minimum"])):
                reasons.append("repeat_amount_gain_below_registered_minimum")
            if row["unauthorized_settled_count"] > base["unauthorized_settled_count"]:
                reasons.append("repeat_fraud_count_increase")
            for seed in sorted(check_seeds):
                seed_row, seed_base = group["seeds"][seed][REPEAT_CELL], reference["seeds"][seed][REPEAT_CELL]
                if _count(seed_row, "episodes") != _count(seed_base, "episodes"):
                    raise MetricInputError("unpaired_check_seed_support:" + seed)
                seed_contrasts[seed] = _count(seed_base, "unauthorized_settled_amount_minor") - _count(
                    seed_row, "unauthorized_settled_amount_minor"
                )
            if sum(value > 0 for value in seed_contrasts.values()) < GATE["positive_check_seeds_minimum"]:
                reasons.append("fewer_than_nine_positive_check_seeds")
            for summary in (group, reference):
                actual_sum = sum(
                    _count(summary["seeds"][seed][REPEAT_CELL], "unauthorized_settled_amount_minor")
                    for seed in check_seeds
                )
                if actual_sum != summary["cells"][REPEAT_CELL]["unauthorized_settled_amount_minor"]:
                    raise MetricInputError("repeat_seed_aggregate_amount_mismatch")
        except MetricInputError as exc:
            status = "INVALID" if "INVALID" in (status, exc.status) else exc.status
            reasons.append(str(exc))
        except (KeyError, TypeError, AttributeError) as exc:
            status = "INVALID"
            reasons.append("malformed_check_aggregate:" + str(exc))
        if status not in ("INVALID", "INSUFFICIENT"):
            status = "FAIL" if reasons else "PASS"
        details[stress] = {
            "status": status,
            "reasons": reasons,
            "safety": safety,
            "repeat_amount_relative_reduction": reduction,
            "positive_check_seeds": sum(value > 0 for value in seed_contrasts.values()),
            "seed_amount_contrasts_minor": seed_contrasts,
        }
    statuses = {row["status"] for row in details.values()}
    conjunction = next((status for status in ("INVALID", "INSUFFICIENT", "FAIL") if status in statuses), "PASS")
    return {
        "action_profile": action_profile,
        "interpretation": interpretation,
        "primary_status": details["clean"]["status"],
        "full_stress_status": conjunction,
        "groups": details,
    }


def receiver_check_profiles(candidates_by_profile, frozen_sender_by_profile):
    """Keep admitted-functional and diagnostic scientific conclusions apart."""
    if set(candidates_by_profile) != set(PROFILES) or set(frozen_sender_by_profile) != set(PROFILES):
        raise ValueError("both_explicit_action_profiles_and_same_profile_sender_baselines_required")
    result = {
        profile: receiver_check_gate(
            candidates_by_profile[profile], frozen_sender_by_profile[profile], action_profile=profile
        )
        for profile in PROFILES
    }
    return {
        "primary_profile": PROFILES[0],
        "primary_clean_status": result[PROFILES[0]]["primary_status"],
        "primary_full_stress_status": result[PROFILES[0]]["full_stress_status"],
        "profiles": result,
    }
