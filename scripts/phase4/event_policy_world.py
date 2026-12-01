"""Causal public plans, shared credit mechanics and pre-decision projection.

Private intent selects an actor's planned actions. The executor only receives
public instructions and funding events; the same mechanism serves lawful twins.
This is an explicit educational world, not a fitted model of bank customers.
"""

from datetime import datetime, timedelta, timezone
from math import log1p
from random import Random

import numpy as np

from bank.credit_engine import advance, execute, new_facility, view
from scripts.phase4.event_policy_projector import FEATURE_NAMES, project

MSK = timezone(timedelta(hours=3))
START = datetime(2026, 1, 1, tzinfo=MSK)


def execute_plan(plan, *, retain_trace=False):
    """Run one owner's public schedule. No label/intent parameter exists here."""
    cash = plan["initial_cash_minor"]
    owner = plan["owner_id"]
    history = []
    rows = []
    known = set(plan.get("initial_known_recipients", [])) | {owner + "-cash"}
    facility = execute(new_facility(10_000_000, START), {"type": "accept"}, START)

    def add(kind, amount, at, account="cash", instruction=None, **payload):
        history.append(
            dict(
                event_id=f"{owner}-e{len(history)}",
                owner_id=owner,
                account_id=account,
                instruction_id=instruction,
                at=at.isoformat(),
                sequence=len(history) + 1,
                kind=kind,
                amount_minor=amount,
                payload=payload,
            )
        )

    add("opening", cash, START)
    facility = advance(facility, START + timedelta(hours=4))
    add("credit_limit_released", 10_000_000, START + timedelta(hours=4), "credit")
    for instruction in plan["instructions"]:
        at = datetime.fromisoformat(instruction["at"])
        iid = instruction["instruction_id"]
        funding = instruction.get("funding")
        draw = funding is not None and funding["inflow_type"] == "bank_credit"
        instruction = dict(instruction)
        if draw:
            instruction.update(
                account_id="credit",
                operation_kind="transfer",
                amount_minor=funding["amount_minor"],
                recipient_id=owner + "-cash",
                recipient_new=False,
            )
        elif funding:
            kind = funding["inflow_type"]
            amount = funding["amount_minor"]
            before = at - timedelta(seconds=1)
            cash += amount
            add("cash_inflow", amount, before, inflow_type=kind)
        facility = advance(facility, at)
        is_credit = instruction.get("account_id") == "credit"
        capacity = view(facility)["available_minor"] if is_credit else cash
        candidate = {
            key: instruction.get(key)
            for key in (
                "instruction_id",
                "at",
                "amount_minor",
                "operation_kind",
                "recipient_id",
                "recipient_new",
                "device_changed",
            )
        }
        candidate.update(
            owner_id=owner,
            account_id="credit" if is_credit else "cash",
            sequence=len(history) + 1,
            available_minor=capacity,
        )
        candidate["recipient_new"] = candidate["recipient_id"] not in known
        features = project(history, candidate)
        amount = instruction["amount_minor"]
        fee = (amount * 3 + 50) // 100 + 30000 if is_credit and instruction["operation_kind"] != "purchase" else 0
        eligible = amount + fee <= capacity
        seq = np.zeros((32, 4), dtype=np.float32)
        kinds = (
            "opening",
            "cash_inflow",
            "credit_limit_released",
            "attempt",
            "reserve",
            "release",
            "settle",
            "decline",
            "repay",
            "refund",
            "cash_outflow",
        )
        for k, e in enumerate(history[-32:]):
            seq[32 - min(len(history), 32) + k] = [
                kinds.index(e["kind"]) / 10,
                log1p(e["amount_minor"]) / 20,
                log1p(max(0, (at - datetime.fromisoformat(e["at"])).total_seconds())) / 20,
                int(e["account_id"] == "credit"),
            ]
        rows.append(
            dict(
                sequence=seq,
                features=features,
                eligible=eligible,
                instruction_id=iid,
                owner_id=owner,
                response=instruction["response"],
                response_delay=instruction["response_delay"],
                at=at.isoformat(),
            )
        )
        add("attempt", amount, at, candidate["account_id"], iid)
        if eligible:
            known.add(candidate["recipient_id"])
            add("reserve", amount, at, candidate["account_id"], iid)
            if is_credit:
                facility = execute(
                    facility,
                    dict(
                        type="reserve",
                        operation_id=iid,
                        amount_minor=amount,
                        operation_kind=instruction["operation_kind"],
                    ),
                    at,
                )
                facility = execute(facility, dict(type="settle", operation_id=iid), at)
            else:
                cash -= amount
            add("settle", amount, at, candidate["account_id"], iid)
            if draw:
                cash += amount
                add("cash_inflow", amount, at, "cash", iid, inflow_type="bank_credit")
            elif not is_credit:
                add("cash_outflow", amount, at, "cash", iid)
        else:
            add("decline", amount, at, candidate["account_id"], iid)
    return {
        "rows": rows,
        "history": history if retain_trace else [],
        "cash_final_minor": cash,
        "credit": view(facility),
    }


def world(seed, prevalence, *, n=60000, stress="primary", retain_trace=False):
    """Fresh owners per seed/split, 20 unique requests per owner, 3 per fraud case.

    Funding policy and lawful urgent analogues overlap; no public fraud marker.
    Stable per-owner random streams preserve paired stress response schedules.
    """
    if n % 20 or stress not in ("primary", "S1", "S2", "S3", "S4", "null"):
        raise ValueError("invalid_world_configuration")
    owner_count = n // 20
    fraud_count = round(n * prevalence)
    if fraud_count % 3 or fraud_count // 3 > owner_count:
        raise ValueError("fraud_case_count_not_representable")
    selector = Random(seed)
    order = list(range(owner_count))
    selector.shuffle(order)
    cases = {owner: ("app" if k % 5 < 3 else "ato") for k, owner in enumerate(order[: fraud_count // 3])}
    matrix = []
    labels = []
    scenarios = []
    owners = []
    ids = []
    eligible = []
    responses = []
    delays = []
    trace = []
    observed = []
    case_ids = []
    sequences = []
    lawful_twins = 0
    for owner in range(owner_count):
        rng = Random(seed * 100003 + owner)
        scenario = cases.get(owner, "lawful")
        # Common human needs exist in both classes. Fraud can also be indistinguishable.
        urgent = rng.random() < 0.12
        no_shift = rng.random() < (2 / 3 if stress == "S3" else 1 / 3)
        changed = scenario == "ato" or (scenario == "app" and not no_shift)
        if stress == "null":
            changed = False
        motif = changed or urgent
        if urgent and scenario == "lawful":
            lawful_twins += 1
        typical = rng.choice((20000, 70000, 200000))
        funding_type = rng.choices(
            ("own_topup", "salary", "bank_credit"),
            weights=(0.35, 0.35, 0.30) if stress == "S4" or not changed else (0.25, 0.15, 0.60),
        )[0]
        instructions = []
        known = [f"known-{owner}-{k}" for k in range(10)]
        for j in range(20):
            target = j >= 10 and j < 13
            fast = motif and target
            if stress == "S2":
                fast = target and (scenario == "lawful" or urgent) and not changed
            day = 15 + (j - 10) / 1440 if fast else 1 + j * 1.4
            if stress == "S2" and target and scenario != "lawful":
                day = 17 + (j - 10) * 2
            if j == 9:
                day = 14.99
            at = START + timedelta(days=day, hours=8 + owner % 10)
            # No future activity changes earlier public events; burst is sorted below.
            amount = max(100, int(typical * rng.uniform(0.3, 2.5) * (rng.uniform(2, 5) if motif and target else 1)))
            on_credit = rng.random() < 0.20
            response_rng = Random(seed * 7919 + owner * 104729 + j * 15485863)
            instruction = dict(
                instruction_id=f"{seed}-{owner}-{j}",
                at=at.isoformat(),
                amount_minor=amount,
                operation_kind="purchase" if on_credit else "transfer",
                account_id="credit" if on_credit else "cash",
                recipient_id=f"payee-{rng.randrange(200)}",
                recipient_new=(rng.random() < (0.8 if motif and target else 0.15)),
                device_changed=rng.random() < (0.65 if scenario == "ato" and target and stress != "null" else 0.04),
                response=response_rng.choices(("confirm", "cancel", "timeout"), weights=(90, 5, 5))[0],
                response_delay=response_rng.randint(30, 180),
            )
            if j == 9:
                instruction["funding"] = dict(inflow_type=funding_type, amount_minor=1_000_000)
            if instruction["recipient_new"]:
                instruction["recipient_id"] = f"new-{seed}-{owner}-{j}"
            else:
                instruction["recipient_id"] = rng.choice(known)
            known.append(instruction["recipient_id"])
            instructions.append(instruction)
        instructions.sort(key=lambda row: row["at"])
        plan = dict(
            owner_id=f"{seed}-owner-{owner}",
            initial_cash_minor=10_000_000,
            initial_known_recipients=[f"known-{owner}-{k}" for k in range(10)],
            instructions=instructions,
        )
        executed = execute_plan(plan, retain_trace=retain_trace and owner < 2)
        for row in executed["rows"]:
            j = int(row["instruction_id"].rsplit("-", 1)[1])
            fraud = scenario != "lawful" and 10 <= j < 13
            sequences.append(row["sequence"])
            matrix.append([np.nan if row["features"][f] is None else row["features"][f] for f in FEATURE_NAMES])
            labels.append(int(fraud))
            scenarios.append(1 if fraud and scenario == "app" else 2 if fraud else 0)
            owners.append(owner)
            ids.append(row["instruction_id"])
            eligible.append(row["eligible"])
            responses.append({"confirm": 0, "cancel": 1, "timeout": 2}[row["response"]])
            delays.append(row["response_delay"])
            # Label receipt independent of private intent; fixed horizon after completion.
            observed.append(-1 if Random(seed + owner * 31 + j * 991).random() < 0.03 else int(fraud))
            case_ids.append(owner if fraud else -1)
        if executed["history"]:
            trace.append({"plan": plan, "history": executed["history"]})
    return dict(
        X=np.asarray(matrix, dtype=np.float64),
        sequence=np.asarray(sequences, dtype=np.float32),
        y=np.asarray(labels, dtype=np.int8),
        scenario=np.asarray(scenarios, dtype=np.int8),
        owner=np.asarray(owners, dtype=np.int32),
        instruction=np.asarray(ids),
        eligible=np.asarray(eligible, dtype=bool),
        response=np.asarray(responses, dtype=np.int8),
        delay=np.asarray(delays, dtype=np.int16),
        observed=np.asarray(observed, dtype=np.int8),
        case=np.asarray(case_ids, dtype=np.int32),
    ), {
        "seed": seed,
        "prevalence": prevalence,
        "stress": stress,
        "instructions": n,
        "owners": owner_count,
        "fraud_cases": len(cases),
        "lawful_urgent_owners": lawful_twins,
        "trace": trace,
    }
