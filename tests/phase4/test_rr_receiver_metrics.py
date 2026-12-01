"""Literal count-based policy-selection controls; no study data involved."""

import copy

import pytest

from scripts.phase4.rr_receiver_metrics import (
    CHECK_SEEDS,
    PAIRS,
    PROFILES,
    REGISTRATION,
    STRESSES,
    receiver_check_gate,
    receiver_check_profiles,
    receiver_eligibility,
    select_receiver,
    select_receiver_profiles,
)


def cell(*, episodes=400, settled=400, amount=40000, challenged=100):
    return {
        "episodes": episodes,
        "settled_count": settled,
        "settled_amount_minor": amount,
        "unauthorized_settled_count": settled,
        "unauthorized_settled_amount_minor": amount,
        "challenged_count": challenged,
        "pending_count": 0,
    }


METRICS = (
    "episodes",
    "settled_count",
    "settled_amount_minor",
    "unauthorized_settled_count",
    "unauthorized_settled_amount_minor",
    "challenged_count",
    "pending_count",
)


def refresh(summary):
    for name in REGISTRATION["episodes_per_seed"]:
        summary["cells"][name] = {key: sum(rows[name][key] for rows in summary["seeds"].values()) for key in METRICS}
    for scope, names in (
        ("all", tuple(summary["cells"])),
        ("lawful", tuple(name for name in summary["cells"] if name.startswith("lawful_"))),
    ):
        summary[scope].update({key: sum(summary["cells"][name][key] for name in names) for key in METRICS})


def edit_cell(summary, name, **updates):
    """Distribute literal aggregate changes into saved per-seed count fixtures."""
    seeds = sorted(summary["seeds"])
    for key, value in updates.items():
        if key.endswith("amount_minor"):
            continue
        per_seed, extra = divmod(value, len(seeds))
        for index, seed in enumerate(seeds):
            summary["seeds"][seed][name][key] = per_seed + int(index < extra)
    for key, value in updates.items():
        if not key.endswith("amount_minor"):
            continue
        count_key = key.removesuffix("amount_minor") + "count"
        weights = [summary["seeds"][seed][name][count_key] for seed in seeds]
        total = sum(weights)
        assigned = [value * weight // total if total else 0 for weight in weights]
        remainder = value - sum(assigned)
        for index, weight in enumerate(weights):
            if weight and remainder:
                assigned[index] += 1
                remainder -= 1
        assert not remainder
        for index, seed in enumerate(seeds):
            summary["seeds"][seed][name][key] = assigned[index]
    refresh(summary)


def group(*, split="selection"):
    cells = {}
    for name, episodes in REGISTRATION["episodes_per_seed"].items():
        fraud = name.startswith(("ato_", "app_"))
        settled = 0 if name.startswith("ato_") or name == "lawful_unavailable_key" else episodes
        cells[name] = cell(episodes=episodes, settled=settled, amount=settled * 100, challenged=5)
        if not fraud:
            cells[name]["unauthorized_settled_count"] = 0
            cells[name]["unauthorized_settled_amount_minor"] = 0
    result = {
        "cells": {},
        "seeds": {
            str(seed): copy.deepcopy(cells)
            for seed in (CHECK_SEEDS if split == "check" else REGISTRATION["splits"][split + "_seeds"])
        },
        "lawful": {},
        "all": {"binding_errors": 0, "final_reserved_minor": 0, "ledger_sum": 0, "pending_count": 0},
    }
    refresh(result)
    return result


def groups(*, split="selection"):
    return {stress: group(split=split) for stress in STRESSES}


def test_receiver_selector_rejects_repeat_improvement_that_increases_other_ato_settlement():
    sender = groups()
    candidates = [(pair, copy.deepcopy(sender)) for pair in PAIRS]
    first = candidates[0][1]["clean"]
    edit_cell(
        first,
        "app_repeat_mature",
        settled_count=0,
        settled_amount_minor=0,
        unauthorized_settled_count=0,
        unauthorized_settled_amount_minor=0,
    )
    edit_cell(
        first,
        "ato_observation_mimic_no_key",
        settled_count=1,
        settled_amount_minor=100,
        unauthorized_settled_count=1,
        unauthorized_settled_amount_minor=100,
    )
    edit_cell(
        candidates[1][1]["clean"],
        "app_repeat_mature",
        settled_count=60,
        settled_amount_minor=6000,
        unauthorized_settled_count=60,
        unauthorized_settled_amount_minor=6000,
    )
    selected = select_receiver(candidates, sender)
    assert selected["selected_index"] == 1
    assert selected["selected_thresholds"] == [1, None]


def test_each_profile_uses_its_own_frozen_sender_and_candidate_counts():
    sender = {profile: groups() for profile in PROFILES}
    candidates = {profile: [(pair, copy.deepcopy(sender[profile])) for pair in PAIRS] for profile in PROFILES}
    edit_cell(
        candidates[PROFILES[0]][1][1]["clean"],
        "app_repeat_mature",
        settled_count=60,
        settled_amount_minor=6000,
        unauthorized_settled_count=60,
        unauthorized_settled_amount_minor=6000,
    )
    edit_cell(
        candidates[PROFILES[1]][2][1]["clean"],
        "app_repeat_mature",
        settled_count=0,
        settled_amount_minor=0,
        unauthorized_settled_count=0,
        unauthorized_settled_amount_minor=0,
    )
    freezes = {
        profile: {"status": "S_FROZEN", "selected_thresholds": [0, None], "action_profile": profile}
        for profile in PROFILES
    }
    result = select_receiver_profiles(candidates, sender, sender_freezes=freezes)
    assert result["profiles"][PROFILES[0]]["selected_index"] == 1
    assert result["profiles"][PROFILES[1]]["selected_index"] == 2


def check_groups(*, improved_seeds=12, delayed_gain=True):
    result = groups(split="check")
    for stress, summary in result.items():
        for index, seed in enumerate(CHECK_SEEDS):
            amount = 1000 if index < improved_seeds and (delayed_gain or stress != "incident_delayed_24h") else 2000
            summary["seeds"][str(seed)]["app_repeat_mature"].update(
                settled_count=amount // 100,
                settled_amount_minor=amount,
                unauthorized_settled_count=amount // 100,
                unauthorized_settled_amount_minor=amount,
            )
        refresh(summary)
    return result


def test_check_requires_positive_repeat_amount_contrast_in_nine_of_twelve_seeds():
    baseline = check_groups(improved_seeds=0)
    candidate = check_groups(improved_seeds=8)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "FAIL"


def test_terminal_pending_cell_is_invalid_even_if_the_all_total_erroneously_says_zero():
    sender, candidate = groups(), groups()
    edit_cell(candidate["clean"], "lawful_familiar", settled_count=179, pending_count=1)
    candidate["clean"]["all"]["pending_count"] = 0
    candidates = [(pair, copy.deepcopy(candidate)) for pair in PAIRS]
    selected = select_receiver(candidates, sender)
    assert selected["status"] == "INVALID"


def test_absent_eligible_sender_does_not_get_renamed_from_challenge_all():
    sender = {profile: groups() for profile in PROFILES}
    candidates = {profile: [(pair, copy.deepcopy(sender[profile])) for pair in PAIRS] for profile in PROFILES}
    freezes = {
        profile: {"status": "S_FROZEN", "selected_thresholds": [0, None], "action_profile": profile}
        for profile in PROFILES
    }
    freezes[PROFILES[0]].update(status="INSUFFICIENT_BASELINE_B_NOT_EXECUTED", selected_thresholds=None)
    result = select_receiver_profiles(candidates, sender, sender_freezes=freezes)
    assert result["primary_status"] == "INSUFFICIENT_BASELINE_B_NOT_EXECUTED"
    assert result["profiles"][PROFILES[0]]["selected_thresholds"] is None


def candidates(summary):
    return [(pair, copy.deepcopy(summary)) for pair in PAIRS]


def test_exact_half_percentage_point_completion_drop_and_five_point_challenge_increase_are_allowed():
    base, candidate = groups(), groups()
    base["clean"]["cells"]["lawful_donation"] = cell(settled=400, amount=40000)
    candidate["clean"]["cells"]["lawful_donation"] = cell(settled=398, amount=39800, challenged=120)
    for row in (base["clean"]["cells"]["lawful_donation"], candidate["clean"]["cells"]["lawful_donation"]):
        row.update(unauthorized_settled_count=0, unauthorized_settled_amount_minor=0)
    assert receiver_eligibility(candidate, base)["status"] == "ELIGIBLE"


@pytest.mark.parametrize("updates", [dict(settled_count=179), dict(challenged_count=40)])
def test_named_lawful_harm_cannot_be_hidden_by_unchanged_pooled_totals(updates):
    base, candidate = groups(), groups()
    edit_cell(candidate["clean"], "lawful_donation", **updates)
    result = select_receiver(candidates(candidate), base)
    assert result["status"] == "FAIL_NO_ELIGIBLE_RECEIVER_POINT"
    assert any("lawful_donation" in reason for reason in result["candidate_logs"][0]["clean"]["reasons"])


def test_unavailable_key_price_is_not_tested_against_key_available_ninety_nine_percent_completion():
    result = select_receiver(candidates(groups()), groups())
    assert result["status"] == "B_FROZEN"
    assert result["candidate_logs"][0]["clean"]["contrasts"]["clean/lawful_unavailable_key"]["completion"] == 0


def test_clean_selected_point_is_preserved_when_its_noise_stress_fails():
    base, candidate = groups(), groups()
    edit_cell(candidate["qualified_lawful_corruption_2pct"], "lawful_unknown_recipient", settled_count=178)
    result = select_receiver(candidates(candidate), base)
    assert result["status"] == "B_FROZEN"
    assert result["selected_index"] == 0
    assert result["selected_full_stress_eligible"] is False


def test_one_technical_candidate_failure_invalidates_execution_instead_of_threshold_rescue():
    values = candidates(groups())
    values[0][1]["clean"]["all"]["binding_errors"] = 1
    result = select_receiver(values, groups())
    assert result["status"] == "INVALID"
    assert result["selected_thresholds"] is None


def test_per_cell_ledger_errors_cannot_cancel_in_the_pooled_ledger_sum():
    candidate = groups()
    candidate["clean"]["cells"]["lawful_familiar"]["ledger_sum"] = 100
    candidate["clean"]["cells"]["lawful_donation"]["ledger_sum"] = -100
    assert select_receiver(candidates(candidate), groups())["status"] == "INVALID"


def test_zero_support_and_missing_required_stress_are_insufficient():
    candidate = groups()
    edit_cell(
        candidate["clean"],
        "app_first",
        episodes=0,
        settled_count=0,
        settled_amount_minor=0,
        unauthorized_settled_count=0,
        unauthorized_settled_amount_minor=0,
        challenged_count=0,
    )
    assert select_receiver(candidates(candidate), groups())["status"] == "INSUFFICIENT"
    missing = groups()
    del missing["incident_delayed_24h"]
    assert select_receiver(candidates(missing), groups())["status"] == "INSUFFICIENT"


def test_all_nine_pairs_and_their_order_are_fixed():
    with pytest.raises(ValueError, match="nine_pairs"):
        select_receiver(candidates(groups())[:-1], groups())
    with pytest.raises(ValueError, match="nine_pairs"):
        select_receiver(list(reversed(candidates(groups()))), groups())


def test_tie_break_uses_fraud_count_then_lawful_challenges_then_pair_order():
    values = candidates(groups())
    for index in (0, 1, 2):
        edit_cell(
            values[index][1]["clean"],
            "app_repeat_mature",
            settled_count=60 - index,
            settled_amount_minor=6000,
            unauthorized_settled_amount_minor=6000,
            unauthorized_settled_count=60 - index,
        )
    assert select_receiver(values, groups())["selected_index"] == 2
    edit_cell(values[1][1]["clean"], "app_repeat_mature", settled_count=58, unauthorized_settled_count=58)
    edit_cell(values[1][1]["clean"], "lawful_donation", challenged_count=29)
    assert select_receiver(values, groups())["selected_index"] == 1
    edit_cell(values[2][1]["clean"], "lawful_donation", challenged_count=29)
    assert select_receiver(values, groups())["selected_index"] == 1


def test_repeat_count_final_gate_is_not_added_as_a_new_selection_gate():
    values = candidates(groups())
    reference = groups()
    edit_cell(
        reference["clean"],
        "app_repeat_mature",
        settled_count=60,
        settled_amount_minor=12000,
        unauthorized_settled_count=60,
    )
    edit_cell(
        values[0][1]["clean"], "app_repeat_mature", settled_amount_minor=6000, unauthorized_settled_amount_minor=6000
    )
    assert select_receiver(values, reference)["selected_index"] == 0


def test_profile_mismatch_or_missing_profile_cannot_reuse_another_sender_freeze():
    by_profile = {p: groups() for p in PROFILES}
    values = {p: candidates(by_profile[p]) for p in PROFILES}
    freezes = {p: {"status": "S_FROZEN", "selected_thresholds": [0, None], "action_profile": p} for p in PROFILES}
    freezes[PROFILES[0]]["action_profile"] = PROFILES[1]
    with pytest.raises(ValueError, match="mismatched_action_profile"):
        select_receiver_profiles(values, by_profile, sender_freezes=freezes)
    with pytest.raises(ValueError, match="both_explicit_action_profiles"):
        select_receiver_profiles({PROFILES[1]: values[PROFILES[1]]}, by_profile, sender_freezes=freezes)


def test_nine_positive_seeds_pass_but_delayed_failure_remains_a_full_stress_failure():
    candidate, baseline = check_groups(improved_seeds=9, delayed_gain=False), check_groups(improved_seeds=0)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "PASS"
    assert result["groups"]["clean"]["positive_check_seeds"] == 9
    assert result["full_stress_status"] == "FAIL"
    assert result["groups"]["incident_delayed_24h"]["status"] == "FAIL"


def test_diagnostic_pass_keeps_its_explicit_interpretation():
    result = receiver_check_gate(check_groups(), check_groups(improved_seeds=0), action_profile=PROFILES[1])
    assert result["primary_status"] == "PASS"
    assert result["interpretation"] == "DIAGNOSTIC_ONLY"


def test_repeat_gain_below_twenty_percent_and_increased_count_fail_check():
    candidate, baseline = check_groups(improved_seeds=0), check_groups(improved_seeds=0)
    for group in candidate.values():
        for seed in group["seeds"].values():
            seed["app_repeat_mature"].update(
                settled_count=19,
                settled_amount_minor=1900,
                unauthorized_settled_count=19,
                unauthorized_settled_amount_minor=1900,
            )
        refresh(group)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "FAIL"
    assert "repeat_amount_gain_below_registered_minimum" in result["groups"]["clean"]["reasons"]
    candidate, baseline = check_groups(improved_seeds=0), check_groups(improved_seeds=0)
    for summary in baseline.values():
        for seed in summary["seeds"].values():
            seed["app_repeat_mature"].update(
                settled_count=19,
                settled_amount_minor=1900,
                unauthorized_settled_count=19,
                unauthorized_settled_amount_minor=1900,
            )
        refresh(summary)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "FAIL"
    assert "repeat_fraud_count_increase" in result["groups"]["clean"]["reasons"]


def test_check_requires_exact_seed_set_and_consistent_seed_aggregate_amounts():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    candidate["clean"]["seeds"].pop(str(CHECK_SEEDS[0]))
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INSUFFICIENT"
    candidate = check_groups()
    candidate["clean"]["cells"]["app_repeat_mature"]["unauthorized_settled_amount_minor"] = 1
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INVALID"


def test_zero_baseline_repeat_amount_and_insufficient_named_support_do_not_pass():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    for group in baseline.values():
        edit_cell(
            group,
            "app_repeat_mature",
            settled_count=0,
            settled_amount_minor=0,
            unauthorized_settled_amount_minor=0,
            unauthorized_settled_count=0,
        )
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INSUFFICIENT"
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    for summary in (candidate["clean"], baseline["clean"]):
        edit_cell(summary, "lawful_unknown_recipient", episodes=299, settled_count=299)
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INSUFFICIENT"


def test_inputs_are_not_mutated_by_selection_or_gates():
    values, reference = candidates(groups()), groups()
    saved = copy.deepcopy((values, reference))
    select_receiver(values, reference)
    assert (values, reference) == saved
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    saved = copy.deepcopy((candidate, baseline))
    receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert (candidate, baseline) == saved


def test_diagnostic_pass_cannot_replace_the_primary_functional_failure():
    baseline = {profile: check_groups(improved_seeds=0) for profile in PROFILES}
    candidate = {PROFILES[0]: check_groups(improved_seeds=0), PROFILES[1]: check_groups()}
    result = receiver_check_profiles(candidate, baseline)
    assert result["primary_clean_status"] == "FAIL"
    assert result["primary_full_stress_status"] == "FAIL"


def test_selection_requires_the_full_registered_seed_allocation_before_freezing():
    candidate = groups()
    for summary in candidate.values():
        for seed in summary["seeds"].values():
            for name, row in seed.items():
                settled = int(not name.startswith("ato_") and name != "lawful_unavailable_key")
                row.update(cell(episodes=1, settled=settled, amount=settled * 100, challenged=0))
                if name.startswith("lawful_"):
                    row.update(unauthorized_settled_count=0, unauthorized_settled_amount_minor=0)
        refresh(summary)
    result = select_receiver(candidates(candidate), copy.deepcopy(candidate))
    assert result["status"] == "INSUFFICIENT"
    assert result["selected_thresholds"] is None


def test_check_cannot_pass_positive_amounts_from_zero_episode_zero_count_seeds():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    for summary in (candidate["clean"], baseline["clean"]):
        for seed in summary["seeds"].values():
            seed["app_repeat_mature"].update(episodes=0, unauthorized_settled_count=0)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "INVALID"
    assert result["full_stress_status"] == "INVALID"


def test_technical_invalid_keeps_precedence_over_later_support_shortage():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    candidate["clean"]["all"]["binding_errors"] = 1
    for summary in (candidate["clean"], baseline["clean"]):
        edit_cell(summary, "lawful_unknown_recipient", episodes=299, settled_count=299)
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["groups"]["clean"]["safety"]["status"] == "INVALID"
    assert result["primary_status"] == "INVALID"
    assert any("insufficient_named_lawful_support" in reason for reason in result["groups"]["clean"]["reasons"])


@pytest.mark.parametrize("metric", ["episodes", "unauthorized_settled_count", "challenged_count"])
def test_check_reconciles_each_seed_count_with_the_cell_summary(metric):
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    row = candidate["clean"]["seeds"][str(CHECK_SEEDS[0])]["app_repeat_mature"]
    row[metric] -= 1
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "INVALID"


def test_selection_cannot_relabel_development_seeds_as_selection_support():
    result = select_receiver(candidates(groups(split="development")), groups(split="development"))
    assert result["status"] == "INSUFFICIENT"


def test_a_seed_ledger_failure_cannot_cancel_before_the_cell_or_pooled_summary():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    seeds = list(candidate["clean"]["seeds"].values())
    seeds[0]["lawful_familiar"]["ledger_sum"] = 100
    seeds[1]["lawful_familiar"]["ledger_sum"] = -100
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INVALID"


def test_a_tie_cannot_be_broken_by_a_pooled_lawful_count_that_disagrees_with_cells():
    values = candidates(groups())
    values[1][1]["clean"]["lawful"]["challenged_count"] -= 1
    result = select_receiver(values, groups())
    assert result["status"] == "INVALID"


@pytest.mark.parametrize("unauthorized_count,total_amount,unauthorized_amount", [(20, 2000, 1000), (19, 1900, 1900)])
def test_money_amounts_must_match_the_complement_of_the_unauthorized_subset(
    unauthorized_count, total_amount, unauthorized_amount
):
    candidate = groups()
    row = cell(episodes=20, settled=20, amount=total_amount, challenged=5)
    row.update(unauthorized_settled_count=unauthorized_count, unauthorized_settled_amount_minor=unauthorized_amount)
    candidate["clean"]["cells"]["app_repeat_mature"] = row
    result = receiver_eligibility(candidate, copy.deepcopy(candidate))
    assert result["status"] == "INVALID"
    assert any("complement" in reason for reason in result["reasons"])


def test_an_earlier_zero_support_seed_cannot_hide_a_later_negative_money_amount():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    seeds = list(candidate["clean"]["seeds"].values())
    seeds[0]["lawful_familiar"].update(cell(episodes=0, settled=0, amount=0, challenged=0))
    seeds[1]["app_repeat_mature"]["settled_amount_minor"] = -1
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "INVALID"
    assert any(
        "nonnegative_integer_metric_required:settled_amount_minor" in reason
        for reason in result["groups"]["clean"]["reasons"]
    )


def test_malformed_null_seed_row_remains_invalid_and_does_not_abort_the_report():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    candidate["clean"]["seeds"][str(CHECK_SEEDS[0])]["app_repeat_mature"] = None
    assert receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])["primary_status"] == "INVALID"


@pytest.mark.parametrize("scope", ["all", "lawful"])
def test_an_earlier_support_shortage_cannot_hide_invalid_pooled_money(scope):
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    seed = next(iter(candidate["clean"]["seeds"].values()))
    seed["lawful_familiar"].update(cell(episodes=0, settled=0, amount=0, challenged=0))
    candidate["clean"][scope]["settled_amount_minor"] = -1
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "INVALID"
    assert any(
        scope + ":nonnegative_integer_metric_required:settled_amount_minor" in reason
        for reason in result["groups"]["clean"]["reasons"]
    )


def test_quarantined_seed_numbers_cannot_enter_the_effective_primary_check():
    candidate, baseline = check_groups(), check_groups(improved_seeds=0)
    for summary in (*candidate.values(), *baseline.values()):
        summary["seeds"] = {str(133001 + index): rows for index, rows in enumerate(summary["seeds"].values())}
    result = receiver_check_gate(candidate, baseline, action_profile=PROFILES[0])
    assert result["primary_status"] == "INSUFFICIENT"
    assert result["full_stress_status"] == "INSUFFICIENT"
