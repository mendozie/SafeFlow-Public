"""Plan honest mixed-use account targets before actor-blind public replay."""

import hashlib
import random
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta


def plan_mixed_receivers(plans, traces, client_by_account, *, seed,
                         lawful_fraction, fraud_fraction, recent_hours=24):
    """Retarget declared case fractions to previously used opposite-kind payees."""
    if not (0 <= lawful_fraction <= 1 and 0 <= fraud_fraction <= 1) or recent_hours <= 0:
        raise ValueError("mixed receiver fractions must lie within [0, 1]")
    revised = deepcopy(plans)
    by_case = {trace["case_id"]: deepcopy(trace) for trace in traces}
    if len(by_case) != len(traces) or {p["public"]["case_id"] for p in plans} != set(by_case):
        raise ValueError("mixed receiver plans and traces must align by case")

    def first_at(plan):
        return min(datetime.fromisoformat(p["occurred_at"].replace("Z", "+00:00"))
                   for p in plan["public"]["payments"])

    def unit(*parts):
        encoded = ":".join(map(str, (seed, *parts))).encode()
        return random.Random(int.from_bytes(hashlib.sha256(encoded).digest()[:8], "big")).random()

    observed = {}
    scenarios_by_target = defaultdict(set)
    target_history = defaultdict(list)
    account_ages = {"changed": [], "unchanged": []}
    last_receipt_ages = {"changed": [], "unchanged": []}
    audit = {"eligible_lawful_cases": 0, "eligible_fraud_cases": 0,
             "requested_lawful_cases": 0, "requested_fraud_cases": 0,
             "changed_lawful_cases": 0, "changed_fraud_cases": 0,
             "no_prior_target_lawful_cases": 0, "no_prior_target_fraud_cases": 0}
    service_kinds = {"merchant", "aggregator", "fundraiser"}
    for index in sorted(range(len(revised)), key=lambda i: (first_at(revised[i]), i)):
        plan = revised[index]
        public = plan["public"]
        case, original_target, source = (public["case_id"], public["target_account_id"],
                                         public["source_account_id"])
        planning_at = first_at(plan) - timedelta(minutes=15)
        recent_cutoff = planning_at - timedelta(hours=recent_hours)

        def latest_visible(meta):
            return max((stamp for stamp in meta["seen_at"]
                        if recent_cutoff <= stamp < planning_at), default=None)

        if not any(action["kind"] == "beneficiary_registration"
                   for action in public["actions"]):
            raise ValueError("H3 mixed-use case lacks its original beneficiary action")
        trace = by_case[case]
        if trace["target_account_id"] != original_target:
            raise ValueError("mixed receiver trace target differs from public plan")
        if source not in client_by_account or original_target not in client_by_account:
            raise ValueError("mixed receiver references unknown account client")
        fraud = plan["actor_control"] == "attacker" or plan["owner_intent"] == "manipulated"
        # Both receiving populations must first have an observed account;
        # the planner cannot borrow a target from an unseen future owner.
        eligible_case = (fraud or trace["analogous_kind"] in service_kinds) and any(
            meta["kind"] == trace["analogous_kind"]
            and latest_visible(meta) is not None for meta in observed.values()
        )
        if eligible_case:
            label = "fraud" if fraud else "lawful"
            audit[f"eligible_{label}_cases"] += 1
            desired = fraud_fraction if fraud else lawful_fraction
            if unit("retarget", case) < desired:
                audit[f"requested_{label}_cases"] += 1
                desired_kinds = service_kinds if fraud else {"attacker"}
                candidates = sorted(target for target, meta in observed.items()
                                    if meta["kind"] in desired_kinds
                                    and latest_visible(meta) is not None
                                    and target != original_target
                                    and client_by_account[target] != client_by_account[source])
                if candidates:
                    selected = candidates[min(int(unit("candidate", case) * len(candidates)),
                                              len(candidates) - 1)]
                    public["target_account_id"] = selected
                    for action in public["actions"]:
                        if action["kind"] == "beneficiary_registration":
                            action["subject_id"] = selected
                    trace.update(target_account_id=selected,
                                 operator_id=observed[selected]["operator_id"],
                                 analogous_kind=observed[selected]["kind"], allocation=None)
                    audit[f"changed_{label}_cases"] += 1
                else:
                    audit[f"no_prior_target_{label}_cases"] += 1
        target = public["target_account_id"]
        was_changed = target != original_target
        prior = observed.get(target)
        if prior is not None:
            visible = latest_visible(prior)
            if visible is not None:
                category = "changed" if was_changed else "unchanged"
                account_ages[category].append((planning_at - prior["first_seen_at"]).total_seconds())
                last_receipt_ages[category].append((planning_at - visible).total_seconds())
        if target not in observed:
            observed[target] = {"kind": trace["analogous_kind"],
                                "operator_id": trace["operator_id"],
                                "first_seen_at": first_at(plan), "seen_at": []}
        elif (observed[target]["kind"] != trace["analogous_kind"]
              or observed[target]["operator_id"] != trace["operator_id"]):
            raise ValueError("one receiving account cannot change registered manager")
        observed[target]["seen_at"].append(first_at(plan))
        scenarios_by_target[target].add("fraud" if fraud else "lawful")
        target_history[target].append((first_at(plan), "fraud" if fraud else "lawful"))
    audit["accounts_with_both_intents"] = sum(len(v) == 2 for v in scenarios_by_target.values())
    for hours, label in ((24, "1d"), (168, "7d")):
        window = timedelta(hours=hours)
        audit[f"accounts_with_both_intents_within_{label}"] = sum(
            any(left_kind != right_kind and right_at - left_at <= window
                for i, (left_at, left_kind) in enumerate(history)
                for right_at, right_kind in history[i + 1:])
            for history in target_history.values()
        )

    def quantiles(values):
        values = sorted(values)
        return {"n": len(values), "p50": values[len(values) // 2] if values else None,
                "p90": values[min(len(values) - 1, int(len(values) * 0.9))] if values else None}

    audit["target_observed_age_seconds"] = {k: quantiles(v) for k, v in account_ages.items()}
    audit["target_last_receipt_age_seconds"] = {k: quantiles(v) for k, v in last_receipt_ages.items()}
    audit["recent_receipt_hours"] = recent_hours
    return revised, [by_case[trace["case_id"]] for trace in traces], audit
