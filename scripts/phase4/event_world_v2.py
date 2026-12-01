"""Executable informative payment world with a separately declared private truth."""

import json
import time
from datetime import timedelta
from hashlib import sha256
from math import isclose
from random import Random

import numpy as np

from scripts.phase4.event_executor_v2 import execute_timeline
from scripts.phase4.event_policy_projector import FEATURE_NAMES
from scripts.phase4.event_policy_world import START

WORLD_VERSION = "informative-event-world.v2"
FUNDING_NAMES = ("own_topup", "salary", "bank_credit", "unknown")


def domain_rng(seed, split, domain, owner=None, payment=None):
    value = json.dumps([WORLD_VERSION, seed, split, domain, owner, payment], separators=(",", ":"), ensure_ascii=True)
    return Random(int.from_bytes(sha256(value.encode()).digest(), "big"))


def private_cases(owners, prevalence, seed, split):
    if type(owners) is not int or owners < 1 or not 0 <= prevalence <= 0.15:
        raise ValueError("invalid_world_configuration")
    count = owners * 20 * prevalence
    rounded = round(count)
    if not isclose(count, rounded, abs_tol=1e-9) or rounded % 3:
        raise ValueError("fraud_case_count_not_representable")
    selected = domain_rng(seed, split, "private-case").sample(range(owners), rounded // 3)
    app_count = round(len(selected) * 0.6)
    return {owner: "app" if i < app_count else "ato" for i, owner in enumerate(selected)}


def make_owner_plan(seed, split, owner, scenario="lawful", *, stress="primary", kernel_override=None):
    if stress not in ("primary", "S1", "S2", "S3", "S4") or scenario not in ("lawful", "app", "ato"):
        raise ValueError("invalid_world_configuration")
    profile = domain_rng(seed, split, "owner-profile", owner)
    owner_id = sha256(f"{WORLD_VERSION}:{seed}:{split}:{owner}".encode()).hexdigest()[:24]
    cash_id, card_id = owner_id + "-cash", owner_id + "-card"
    start = START + timedelta(days=profile.randrange(7), hours=profile.randrange(10))
    typical = profile.choice((20000, 70000, 200000))
    initial_cash = int(typical * profile.choices((4, 20, 80), weights=(0.1, 0.2, 0.7))[0])
    initial_limit = int(typical * profile.choices((5, 20, 80), weights=(0.1, 0.2, 0.7))[0])
    phase = sorted(domain_rng(seed, split, "phase", owner).sample(range(20), 3))
    urgency_rng = domain_rng(seed, split, "public-urgency", owner)
    urgent, variant = urgency_rng.random() < 0.12, urgency_rng.random() < 1 / 3
    shift_draw = domain_rng(seed, split, "private-app-shift", owner).random()
    app_shift = scenario == "app" and shift_draw < (1 / 3 if stress == "S3" else 2 / 3)
    kernel = "rapid-device" if urgent and variant else "rapid" if urgent else "ordinary"
    if scenario == "ato":
        kernel = "rapid-device"
    elif app_shift:
        kernel = "rapid-device" if variant else "rapid"
    if kernel_override is not None:
        if kernel_override not in ("ordinary", "rapid", "rapid-device"):
            raise ValueError("invalid_public_kernel")
        kernel = kernel_override
    known = [owner_id + f"-known-{k}" for k in range(10)]
    planned_known = known.copy()
    events = []

    def payment(key, at, *, assessed, rapid=False):
        rng = domain_rng(seed, split, "baseline-payment", owner, key)
        amount = max(100, int(typical * rng.uniform(0.3, 2.5) * (rng.uniform(2, 5) if rapid else 1)))
        # Separate draws avoid shifting device/recipient/account when a kernel changes.
        account = card_id if domain_rng(seed, split, "payment-account", owner, key).random() < 0.2 else cash_id
        recipient_rng = domain_rng(seed, split, "payment-recipient", owner, key)
        if recipient_rng.random() < (0.8 if rapid else 0.15):
            recipient = owner_id + "-recipient-" + str(key)
        else:
            recipient = recipient_rng.choice(planned_known)
        planned_known.append(recipient)
        device_probability = 0.65 if rapid and kernel == "rapid-device" else 0.04
        completion = domain_rng(seed, split, "completion", owner, key)
        response = domain_rng(seed, split, "response", owner, key)
        return dict(
            kind="attempt",
            instruction_id=owner_id + "-payment-" + str(key),
            at=at.isoformat(),
            amount_minor=amount,
            account_id=account,
            operation_kind="purchase" if account == card_id else "transfer",
            recipient_id=recipient,
            device_changed=domain_rng(seed, split, "payment-device", owner, key).random() < device_probability,
            completion_delay_seconds=completion.choices((0, 120, 1800, 7200), weights=(0.7, 0.1, 0.1, 0.1))[0],
            terminal="release" if completion.random() < 0.05 else "settle",
            assessed=assessed,
            response=response.choices(("confirm", "cancel", "timeout"), weights=(90, 5, 5))[0],
            response_delay=response.randint(30, 180),
        )

    for j in range(6):
        events.append(payment(f"warmup-{j}", start + timedelta(days=j + 1, hours=8), assessed=False))
    origin = start + timedelta(days=8)
    at = baseline_at = origin
    baseline_times, actual_times, assessed_ids = [], [], []
    for j in range(20):
        gap_rng = domain_rng(seed, split, "baseline-gap", owner, j)
        baseline_gap = gap_rng.randint(1800, 7200)
        baseline_at += timedelta(seconds=baseline_gap)
        baseline_times.append(baseline_at)
        rapid = kernel != "ordinary" and j in phase
        if rapid:
            gap = (
                domain_rng(seed, split, "rapid-gap", owner, j).randint(12 * 3600, 36 * 3600)
                if stress == "S2"
                else domain_rng(seed, split, "rapid-gap", owner, j).randint(30, 180)
            )
        else:
            gap = baseline_gap
        at += timedelta(seconds=gap)
        actual_times.append(at)
        entry = payment(j, at, assessed=True, rapid=rapid)
        assessed_ids.append(entry["instruction_id"])
        events.append(entry)
    funding_rng = domain_rng(seed, split, "funding", owner)
    funding_origin = funding_rng.choices(FUNDING_NAMES[:3], weights=(0.35, 0.35, 0.30))[0]
    funding_amount = int(typical * funding_rng.choices((2, 8, 30), weights=(0.4, 0.4, 0.2))[0])
    anchor = funding_rng.randrange(21)
    # Calendar is derived from baseline public gaps, not private-modulated gaps.
    funding_at = (
        baseline_times[anchor] - timedelta(seconds=1) if anchor < 20 else baseline_times[-1] + timedelta(seconds=1)
    )
    if stress == "S4":
        funding_at = actual_times[-1] + timedelta(seconds=1)
    source_missing = (
        funding_origin != "bank_credit" and domain_rng(seed, split, "funding-observation", owner).random() < 0.1
    )
    funding_completion = domain_rng(seed, split, "completion", owner, "funding")
    events.append(
        dict(
            kind="funding",
            instruction_id=owner_id + "-funding",
            at=funding_at.isoformat(),
            amount_minor=funding_amount,
            inflow_type=funding_origin,
            source_missing=source_missing,
            completion_delay_seconds=funding_completion.choices((0, 120, 1800, 7200), weights=(0.7, 0.1, 0.1, 0.1))[0],
            terminal="release" if funding_completion.random() < 0.05 else "settle",
        )
    )
    increase_rng = domain_rng(seed, split, "limit-increase", owner)
    if increase_rng.random() < 0.25:
        events.append(
            dict(
                kind="limit_increase",
                at=(origin + timedelta(seconds=increase_rng.randint(0, 86400))).isoformat(),
                limit_minor=initial_limit * 2,
            )
        )
    plan = dict(
        owner_id=owner_id,
        cash_account_id=cash_id,
        credit_account_id=card_id,
        start_at=start.isoformat(),
        initial_cash_minor=initial_cash,
        credit_limit_minor=initial_limit,
        initial_known_recipients=known,
        events=sorted(events, key=lambda row: row["at"]),
    )
    metadata = dict(
        owner=owner,
        private_scenario=scenario,
        phase_slots=phase,
        baseline_urgent=urgent,
        rapid_device_variant=variant,
        app_shift=app_shift if scenario == "app" else None,
        effective_kernel=kernel,
        funding_origin=funding_origin,
        funding_observed=FUNDING_NAMES.index("unknown" if source_missing else funding_origin),
        funding_anchor=anchor,
        funding_source_missing=source_missing,
        assessed_ids=assessed_ids,
        origin=origin.isoformat(),
    )
    return plan, metadata


def world_v2(owners, prevalence, seed, *, split, stress="primary", include_prefix=True):
    if not isinstance(split, str) or not split:
        raise ValueError("named_split_required")
    started = time.monotonic()
    cases = private_cases(owners, prevalence, seed, split)
    values = {
        key: []
        for key in (
            "X",
            "X_prefix179",
            "y",
            "owner",
            "position",
            "time_days",
            "account",
            "eligible",
            "response",
            "delay",
            "funding",
            "instruction",
            "scenario",
            "case",
            "observed",
        )
    }
    diagnostics, trace = [], []
    public_digest, money_digest = sha256(), sha256()
    for owner in range(owners):
        scenario = cases.get(owner, "lawful")
        plan, diag = make_owner_plan(seed, split, owner, scenario, stress=stress)
        # This truth map is fixed before executor invocation; funding is absent.
        truth = {iid: scenario != "lawful" and j in diag["phase_slots"] for j, iid in enumerate(diag["assessed_ids"])}
        executed = execute_timeline(plan, include_prefix=include_prefix, retain_trace=owner < 2)
        if len(executed["rows"]) != 20 or [row["instruction_id"] for row in executed["rows"]] != diag["assessed_ids"]:
            raise AssertionError("assessed_position_order_changed")
        public_digest.update(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode())
        money_digest.update(
            json.dumps(
                {
                    "cash_final_minor": executed["cash_final_minor"],
                    "credit": executed["credit"],
                    "money": executed["money"],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        )
        for j, row in enumerate(executed["rows"]):
            fraud = truth[row["instruction_id"]]
            values["X"].append(row["X"])
            if include_prefix:
                values["X_prefix179"].append(row["X_prefix"])
            values["y"].append(fraud)
            values["owner"].append(owner)
            values["position"].append(j)
            values["time_days"].append((_at_row(row["at"]) - START).total_seconds() / 86400)
            values["account"].append(row["account"])
            values["eligible"].append(row["eligible"])
            values["response"].append(("confirm", "cancel", "timeout").index(row["response"]))
            values["delay"].append(row["response_delay"])
            values["funding"].append(diag["funding_observed"])
            values["instruction"].append(row["instruction_id"])
            values["scenario"].append(1 if fraud and scenario == "app" else 2 if fraud else 0)
            values["case"].append(owner if fraud else -1)
            values["observed"].append(
                -1 if domain_rng(seed, split, "label-receipt", owner, j).random() < 0.03 else int(fraud)
            )
        diagnostics.append(diag)
        if owner < 2:
            trace.append({"plan": plan, "history": executed["history"], "money": executed["money"]})
        if (owner + 1) % 100 == 0:
            print(
                json.dumps(
                    {
                        "stage": "world_v2_generation",
                        "seed": seed,
                        "split": split,
                        "stress": stress,
                        "owners_done": owner + 1,
                        "owners": owners,
                        "elapsed_seconds": time.monotonic() - started,
                    }
                ),
                flush=True,
            )
    dtypes = dict(
        X=np.float64,
        X_prefix179=np.float64,
        y=bool,
        owner=np.int32,
        position=np.int8,
        time_days=np.float64,
        account=np.int8,
        eligible=bool,
        response=np.int8,
        delay=np.int32,
        funding=np.int8,
        scenario=np.int8,
        case=np.int32,
        observed=np.int8,
    )
    if not include_prefix:
        values.pop("X_prefix179")
    arrays = {key: np.asarray(rows, dtype=dtypes.get(key)) for key, rows in values.items()}
    if int(arrays["y"].sum()) != len(cases) * 3:
        raise AssertionError("immutable_truth_count_changed")
    return arrays, dict(
        version=WORLD_VERSION,
        owners=owners,
        assessed_rows=owners * 20,
        prevalence=prevalence,
        seed=seed,
        split=split,
        stress=stress,
        fraud_cases=len(cases),
        generation_seconds=time.monotonic() - started,
        feature_names=list(FEATURE_NAMES),
        public_plan_sha256=public_digest.hexdigest(),
        money_sha256=money_digest.hexdigest(),
        owner_diagnostics=diagnostics,
        trace=trace,
        funding_code_names=list(FUNDING_NAMES),
        private_metadata_not_detector_input=True,
        truth_assignment_before_execution=True,
        assessed_slots_per_owner=20,
        attempts_per_fraud_case=3,
        assessment_scope="external_cash_transfers_and_credit_purchases",
    )


def _at_row(value):
    return START.fromisoformat(value)
