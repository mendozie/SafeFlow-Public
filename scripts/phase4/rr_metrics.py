"""Registered RR-A feasibility and measurements, preserving every named cell/seed."""

from collections import Counter, defaultdict

from scripts.phase4.rr_admission import ensure_seed_admitted
from scripts.phase4.rr_world import REGISTRATION, STRESSES


def verify_support(episodes):
    by_seed = defaultdict(Counter)
    ids, components = set(), set()
    for episode in episodes:
        ensure_seed_admitted(episode.seed)
        if episode.episode_id in ids:
            raise ValueError("duplicate episode")
        ids.add(episode.episode_id)
        identities = set(episode.accounts)
        if identities & components:
            raise ValueError("overlapping episode components")
        components.update(identities)
        by_seed[episode.seed][episode.private.cell] += 1
    splits = [name.removesuffix("_seeds") for name, seeds in REGISTRATION["splits"].items()
              if name.endswith("_seeds") and set(by_seed) == set(seeds)]
    if len(splits) != 1:
        raise ValueError("incomplete or mixed split seeds")
    allocation = REGISTRATION["episodes_per_seed"]
    if any(dict(counts) != allocation for counts in by_seed.values()):
        raise ValueError("allocation support mismatch")
    return {"status": "SUPPORTED", "split": splits[0], "seeds": len(by_seed), "episodes": len(episodes)}


def totals(traces):
    result = {"episodes": len(traces), "settled_count": 0, "settled_amount_minor": 0,
              "unauthorized_settled_count": 0, "unauthorized_settled_amount_minor": 0,
              "challenged_count": 0, "independent_challenges": 0, "same_session_confirmations": 0,
              "valid_authorizations": 0, "proof_rejections": 0,
              "notice_count": 0, "information_provided_count": 0, "challenge_refresh_count": 0, "repeat_request_count": 0,
              "late_response_count": 0,
              "declined_count": 0, "expired_count": 0, "cancelled_count": 0, "pending_count": 0,
              "reserve_seconds": 0, "reserve_minor_seconds": 0, "historical_incident_loss_minor": 0,
              "binding_errors": 0, "final_reserved_minor": 0, "ledger_sum": 0}
    for row in traces:
        ensure_seed_admitted(row["seed"])
        settled = row["state"] == "settled"
        result["settled_count"] += int(settled)
        result["settled_amount_minor"] += row["amount_minor"] if settled else 0
        result["unauthorized_settled_count"] += int(settled and row["unauthorized"])
        result["unauthorized_settled_amount_minor"] += row["amount_minor"] if settled and row["unauthorized"] else 0
        result["challenged_count"] += int(row["challenged"])
        result["independent_challenges"] += int(row["independent_challenged"])
        result["same_session_confirmations"] += int(row["same_session_confirmation"])
        result["valid_authorizations"] += int(row["response"]["valid_authorization"])
        result["proof_rejections"] += int(row["response"]["rejected"] == "independent_credential_proof_rejected")
        result["late_response_count"] += int(row["response"]["late_response"])
        result["notice_count"] += int(row["response"]["notice_received"])
        result["information_provided_count"] += int(row["response"]["information_provided"])
        result["challenge_refresh_count"] += row["response"]["challenge_refreshes"]
        result["repeat_request_count"] += row["response"]["repeat_requests"]
        for state in ("declined", "expired", "cancelled"):
            result[state + "_count"] += int(row["state"] == state)
        result["pending_count"] += int(row["state"] not in ("settled", "declined", "expired", "cancelled"))
        for key in ("reserve_seconds", "reserve_minor_seconds", "historical_incident_loss_minor"):
            result[key] += row[key]
        result["binding_errors"] += row["binding_error"]
        result["final_reserved_minor"] += row["money"]["reserved"]
        result["ledger_sum"] += row["money"]["ledger_sum"]
    result["completion_rate"] = result["settled_count"] / len(traces) if traces else None
    result["challenge_rate"] = result["challenged_count"] / len(traces) if traces else None
    result["terminal_failure_rate"] = (len(traces) - result["settled_count"] - result["pending_count"]) / len(traces) if traces else None
    return result


def aggregate(traces):
    cells, seeds = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for row in traces:
        ensure_seed_admitted(row["seed"])
        cells[row["cell"]].append(row)
        seeds[str(row["seed"])][row["cell"]].append(row)
    lawful = [r for r in traces if not r["unauthorized"]]
    return {"all": totals(traces), "lawful": totals(lawful),
            "lawful_key_available": totals([r for r in lawful if r["key_available"]]),
            "cells": {cell: totals(rows) for cell, rows in cells.items()},
            "seeds": {seed: {cell: totals(rows) for cell, rows in group.items()} for seed, group in seeds.items()}}


def a_safety(candidate, baseline):
    reasons = []
    contrasts = {}
    for stress in STRESSES:
        group, reference = candidate[stress], baseline[stress]
        for cell, row in group["cells"].items():
            base = reference["cells"][cell]
            contrast = {"settled_count_delta": row["settled_count"] - base["settled_count"],
                        "settled_amount_delta_minor": row["settled_amount_minor"] - base["settled_amount_minor"],
                        "completion_delta": row["completion_rate"] - base["completion_rate"],
                        "challenge_delta": row["challenge_rate"] - base["challenge_rate"]}
            contrasts[stress + "/" + cell] = contrast
            if cell.startswith("ato_"):
                if contrast["settled_count_delta"] > 0 or contrast["settled_amount_delta_minor"] > 0:
                    reasons.append(stress + "/" + cell + ":extra_no_key_ato_settlement")
            elif cell.startswith("lawful_") and cell != "lawful_unavailable_key":
                if row["completion_rate"] < 0.99 or contrast["completion_delta"] < -0.005:
                    reasons.append(stress + "/" + cell + ":lawful_completion_cap")
        for key in ("binding_errors", "final_reserved_minor", "ledger_sum", "pending_count"):
            if group["all"][key] != 0:
                reasons.append(stress + ":" + key)
    return {"eligible": not reasons, "reasons": reasons, "contrasts": contrasts}


def select_sender(candidates, baseline):
    logs, eligible = [], []
    for index, (thresholds, groups) in enumerate(candidates):
        safety = a_safety(groups, baseline)
        burden = groups["clean"]["lawful"]["challenged_count"]
        row = {"index": index, "thresholds": list(thresholds), "lawful_challenges": burden, **safety}
        logs.append(row)
        if safety["eligible"]:
            eligible.append((burden, index, thresholds))
    if not eligible:
        return {"status": "INSUFFICIENT_BASELINE_B_NOT_EXECUTED", "selected_thresholds": None, "candidate_logs": logs}
    _, index, thresholds = min(eligible)
    return {"status": "S_FROZEN", "selected_thresholds": list(thresholds), "selected_index": index, "candidate_logs": logs}


def a_gate(candidate, baseline):
    safety = a_safety(candidate, baseline)
    reduction = {}
    for stress in STRESSES:
        count = baseline[stress]["lawful"]["challenged_count"]
        reduction[stress] = 1 - candidate[stress]["lawful"]["challenged_count"] / count if count else None
    passed = safety["eligible"] and all(value is not None and value >= 0.3 for value in reduction.values())
    return {"status": "PASS" if passed else "FAIL", "safety": safety,
            "lawful_challenge_relative_reduction": reduction,
            "lawful_key_available_completion": {stress: group["lawful_key_available"]["completion_rate"]
                                                for stress, group in candidate.items()}}
