"""Causal public money timeline for a research world; no detector or truth inputs."""

import heapq
from datetime import datetime, timedelta

import numpy as np

from bank.credit_engine import CreditError, advance, execute, new_facility, view
from scripts.phase4.event_policy_projector import FEATURE_NAMES, project


def _at(value):
    value = datetime.fromisoformat(value) if isinstance(value, str) else value
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware_timestamp_required")
    return value


def _money(value):
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative_minor_required")
    return value


def execute_timeline(plan, *, include_prefix=True, retain_trace=False):
    owner = plan["owner_id"]
    cash_account = plan["cash_account_id"]
    credit_account = plan["credit_account_id"]
    if cash_account == credit_account:
        raise ValueError("distinct_public_accounts_required")
    start = _at(plan["start_at"])
    cash = _money(plan["initial_cash_minor"])
    initial = cash
    facility = new_facility(_money(plan["credit_limit_minor"]), start)
    history, rows, queue = [], [], []
    reserves, operations, contexts = {}, {}, {}
    known = set(plan.get("initial_known_recipients", [])) | {cash_account}
    counter = 0
    boundary_times = set()
    external_inflow = bank_inflow = cash_spent = 0

    def add(kind, amount, at, account=None, iid=None, **payload):
        history.append(
            dict(
                event_id=f"{owner}-e{len(history)}",
                owner_id=owner,
                account_id=account or cash_account,
                instruction_id=iid,
                at=at.isoformat(),
                sequence=len(history) + 1,
                kind=kind,
                amount_minor=amount,
                payload=payload,
            )
        )

    def enqueue(event, priority=3):
        nonlocal counter
        at = _at(event["at"])
        if at < start:
            raise ValueError("event_before_opening")
        counter += 1
        heapq.heappush(queue, (at, priority, counter, dict(event)))

    def drain_credit(old, updated):
        released = old["released_limit_minor"]
        for entry in updated["entries"][len(old["entries"]) :]:
            kind = {
                "limit_available": "credit_limit_released",
                "reserved": "reserve",
                "released": "release",
                "settled": "settle",
                "repaid": "repay",
                "refunded": "refund",
            }.get(entry["kind"])
            if kind is None:
                continue
            amount = entry.get("amount_minor", 0)
            if kind == "credit_limit_released":
                amount = entry["limit_minor"] - released
                released = entry["limit_minor"]
            iid = entry.get("operation_id")
            context = contexts.get(iid, {})
            payload = {key: context[key] for key in ("operation_kind", "recipient_id") if key in context}
            add(kind, amount, _at(entry["at"]), credit_account, iid, **payload)

    def credit(command, at):
        nonlocal facility
        old = facility
        facility = execute(old, command, at)
        drain_credit(old, facility)
        schedule_boundary()

    def schedule_boundary():
        pending = facility.get("pending_limit")
        if pending:
            at = _at(pending["available_at"])
            if at not in boundary_times:
                boundary_times.add(at)
                enqueue(dict(kind="clock", at=at), priority=0)

    def complete(event, at):
        nonlocal cash, bank_inflow, cash_spent
        iid, terminal = event["instruction_id"], event["terminal"]
        if terminal not in ("settle", "release") or iid not in operations:
            raise ValueError("invalid_completion")
        op = operations[iid]
        desired = "settled" if terminal == "settle" else "released"
        if op["state"] == desired:
            return
        if op["state"] != "reserved":
            raise ValueError("invalid_operation_state")
        amount = op["amount_minor"]
        if op["account_id"] == credit_account:
            credit(dict(type=terminal, operation_id=iid), at)
        else:
            reserves.pop(iid)
            add(terminal, amount, at, cash_account, iid)
            if terminal == "settle":
                cash -= amount
                cash_spent += amount
                add("cash_outflow", amount, at, cash_account, iid)
        if terminal == "settle":
            known.add(op["recipient_id"])
            if op.get("draw"):
                cash += amount
                bank_inflow += amount
                add("cash_inflow", amount, at, cash_account, iid, inflow_type="bank_credit")
        op["state"] = desired

    def attempt(event, at):
        iid = event["instruction_id"]
        amount = _money(event["amount_minor"])
        account = event["account_id"]
        if account not in (cash_account, credit_account):
            raise ValueError("unknown_public_account")
        signature = (amount, account, event["recipient_id"], event["operation_kind"])
        if iid in operations:
            if operations[iid]["signature"] != signature:
                raise ValueError("instruction_conflict")
            return
        is_credit = account == credit_account
        capacity = view(facility)["available_minor"] if is_credit else cash - sum(reserves.values())
        candidate = dict(
            owner_id=owner,
            account_id=account,
            instruction_id=iid,
            at=at.isoformat(),
            sequence=len(history) + 1,
            amount_minor=amount,
            available_minor=capacity,
            operation_kind=event["operation_kind"],
            recipient_id=event["recipient_id"],
            recipient_new=event["recipient_id"] not in known,
            device_changed=event.get("device_changed"),
        )
        features = project(history, candidate)
        prefix = None
        if include_prefix and event.get("assessed", True):
            from scripts.phase4.event_prefix_v2 import project_prefix

            prefix = project_prefix(
                history, candidate, owned_recipient_ids={cash_account}, credit_account_ids={credit_account}
            )
        # Completion/response fields are not read until after the prefix boundary.
        fee = (amount * 3 + 50) // 100 + 30000 if is_credit and event["operation_kind"] != "purchase" else 0
        eligible = amount + fee <= capacity
        payload = {
            key: candidate[key]
            for key in ("operation_kind", "recipient_id", "recipient_new", "device_changed", "available_minor")
        }
        contexts[iid] = candidate
        add("attempt", amount, at, account, iid, **payload)
        if eligible and is_credit:
            try:
                credit(
                    dict(type="reserve", operation_id=iid, amount_minor=amount, operation_kind=event["operation_kind"]),
                    at,
                )
            except CreditError as exc:
                if str(exc) not in ("insufficient_credit", "spending_blocked"):
                    raise
                eligible = False
        elif eligible:
            reserves[iid] = amount
            add("reserve", amount, at, account, iid)
        operations[iid] = dict(
            signature=signature,
            state="reserved" if eligible else "declined",
            account_id=account,
            amount_minor=amount,
            recipient_id=event["recipient_id"],
            draw=event.get("draw", False),
        )
        if not eligible:
            add("decline", amount, at, account, iid)
        else:
            delay = event.get("completion_delay_seconds", 0)
            if type(delay) is not int or delay < 0:
                raise ValueError("nonnegative_completion_delay_required")
            enqueue(
                dict(
                    kind="complete",
                    at=at + timedelta(seconds=delay),
                    instruction_id=iid,
                    terminal=event.get("terminal", "settle"),
                ),
                priority=1,
            )
        if event.get("assessed", True):
            rows.append(
                dict(
                    features=features,
                    X=[np.nan if features[name] is None else features[name] for name in FEATURE_NAMES],
                    X_prefix=prefix,
                    eligible=eligible,
                    instruction_id=iid,
                    owner_id=owner,
                    at=at.isoformat(),
                    account=int(is_credit),
                    response=event.get("response", "confirm"),
                    response_delay=event.get("response_delay", 40),
                )
            )

    add("opening", cash, start)
    credit(dict(type="accept"), start)
    for event in plan["events"]:
        if event["kind"] not in ("attempt", "funding", "limit_increase", "complete"):
            raise ValueError("unknown_public_timeline_kind")
        enqueue(event, priority=1 if event["kind"] == "complete" else 2 if event["kind"] == "funding" else 3)
    while queue:
        at, _, _, event = heapq.heappop(queue)
        old = facility
        facility = advance(old, at)
        drain_credit(old, facility)
        if event["kind"] == "clock":
            continue
        if event["kind"] == "limit_increase":
            credit(dict(type="increase", limit_minor=_money(event["limit_minor"])), at)
        elif event["kind"] == "complete":
            complete(event, at)
        elif event["kind"] == "funding":
            origin, amount = event["inflow_type"], _money(event["amount_minor"])
            if origin not in ("own_topup", "salary", "bank_credit"):
                raise ValueError("unsupported_funding_origin")
            if origin == "bank_credit":
                attempt(
                    {
                        **event,
                        "assessed": False,
                        "draw": True,
                        "account_id": credit_account,
                        "operation_kind": "transfer",
                        "recipient_id": cash_account,
                        "device_changed": False,
                    },
                    at,
                )
            else:
                cash += amount
                external_inflow += amount
                payload = {} if event.get("source_missing", False) else {"inflow_type": origin}
                add("cash_inflow", amount, at, cash_account, **payload)
        else:
            attempt(event, at)
    if cash != initial + external_inflow + bank_inflow - cash_spent or cash < sum(reserves.values()):
        raise AssertionError("cash_conservation_failure")
    return dict(
        rows=rows,
        history=history if retain_trace else [],
        cash_final_minor=cash,
        cash_reserved_minor=sum(reserves.values()),
        credit=view(facility),
        owned_recipient_ids={cash_account},
        credit_account_ids={credit_account},
        money=dict(
            initial_cash_minor=initial,
            external_inflow_minor=external_inflow,
            bank_credit_inflow_minor=bank_inflow,
            cash_outflow_minor=cash_spent,
        ),
    )
