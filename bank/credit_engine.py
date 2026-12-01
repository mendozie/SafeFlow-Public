"""Pure educational-credit-v1 state machine.

Every public mutation returns a deep copy. Amounts are integer kopecks, exact
accruals are Decimal strings, timestamps are aware ISO strings. Cash posting and
cross-facility authorization belong to the transactional adapter.
"""

import calendar
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

MSK = timezone(timedelta(hours=3))


class CreditError(ValueError):
    pass


def _time(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CreditError("aware_datetime_required")
    return value.astimezone(MSK)


def _amount(value):
    if type(value) is not int or not 0 < value <= 9999999999999:
        raise CreditError("invalid_amount")
    return value


def _round(value):
    return int(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _cooling(limit):
    return 0 if limit < 5_000_000 else 4 if limit <= 20_000_000 else 48


def _entry(s, kind, **values):
    s["entries"].append({"sequence": len(s["entries"]) + 1, "at": s["at"], "kind": kind, **values})


def new_facility(limit_minor, at):
    return {
        "version": "educational-credit-v1",
        "at": _time(at).isoformat(),
        "status": "offered",
        "limit_minor": _amount(limit_minor),
        "released_limit_minor": 0,
        "pending_limit": None,
        "grace": True,
        "operations": {},
        "entries": [],
        "statements": [],
        "obligations": [],
        "charges": [],
        "commands": {},
    }


def _lots(s):
    return sorted(
        (o for o in s["operations"].values() if o["state"] == "settled"), key=lambda o: (o["settled_at"], o["sequence"])
    )


def _totals(s):
    return (
        sum(o["principal_minor"] for o in _lots(s)),
        sum(c["remaining_minor"] for c in s["charges"] if c["kind"] == "interest"),
        sum(c["remaining_minor"] for c in s["charges"] if c["kind"] == "fee"),
        sum(o["amount_minor"] + o["fee_minor"] for o in s["operations"].values() if o["state"] == "reserved"),
    )


def _overdue(s):
    return sum(o["remaining_minor"] for o in s["obligations"] if o["due_at"] <= s["at"])


def _post_interest(s, op):
    amount = _round(op["accrued"])
    if amount > 0:
        op["accrued"] = str(Decimal(op["accrued"]) - amount)
        key = f"interest:{len(s['charges'])}:{op['operation_id']}"
        s["charges"].append(
            {
                "id": key,
                "kind": "interest",
                "at": s["at"],
                "remaining_minor": amount,
                "operation_id": op["operation_id"],
            }
        )
        _entry(s, "interest_posted", operation_id=op["operation_id"], amount_minor=amount)


def _statement(s, boundary):
    if s["status"] in ("offered", "closed"):
        return
    for op in _lots(s):
        if not op["conditional"]:
            _post_interest(s, op)
    statement_id = boundary.strftime("%Y-%m")
    due = boundary.replace(day=26).isoformat()
    unassigned = []
    for op in _lots(s):
        owed = sum(
            o["remaining_minor"]
            for o in s["obligations"]
            if o["kind"] == "principal" and o["reference"] == op["operation_id"]
        )
        unassigned.append((op, op["principal_minor"] - owed))
    total = sum(v for _, v in unassigned)
    minimum = min(total, max(50000, _round(Decimal(total) * Decimal("0.05"))))
    new_obligations = []
    for op, unallocated in unassigned:
        amount = min(minimum, unallocated)
        minimum -= amount
        if amount:
            new_obligations.append(
                {
                    "kind": "principal",
                    "reference": op["operation_id"],
                    "remaining_minor": amount,
                    "amount_minor": amount,
                }
            )
    for charge in s["charges"]:
        owed = sum(o["remaining_minor"] for o in s["obligations"] if o["reference"] == charge["id"])
        amount = charge["remaining_minor"] - owed
        if amount:
            new_obligations.append(
                {"kind": charge["kind"], "reference": charge["id"], "remaining_minor": amount, "amount_minor": amount}
            )
    for o in new_obligations:
        o.update(statement_id=statement_id, due_at=due)
    s["obligations"].extend(new_obligations)
    s["statements"].append(
        {
            "id": statement_id,
            "at": boundary.isoformat(),
            "due_at": due,
            "principal_minor": _totals(s)[0],
            "minimum_minor": sum(o["amount_minor"] for o in new_obligations),
            "obligations": deepcopy(new_obligations),
            "purchase_ids": [o["operation_id"] for o in _lots(s) if o["conditional"] and o["principal_minor"]],
        }
    )
    _entry(s, "statement", statement_id=statement_id)


def _reduce(s, kind, reference, amount):
    if kind == "principal":
        op = s["operations"][reference]
        op["principal_minor"] -= amount
        if not op["principal_minor"] and op["conditional"]:
            op["accrued"] = "0"
    else:
        next(c for c in s["charges"] if c["id"] == reference)["remaining_minor"] -= amount
    remaining = amount
    for o in s["obligations"]:
        if o["kind"] == kind and o["reference"] == reference:
            used = min(remaining, o["remaining_minor"])
            o["remaining_minor"] -= used
            remaining -= used


def _allocation(s):
    """Ordered distinct payable slices; no amount occurs twice."""
    rows = []
    principal_assigned = {}
    interest_assigned = {}
    for kind in ("interest", "principal"):
        for o in s["obligations"]:
            if o["kind"] == kind and o["due_at"] <= s["at"] and o["remaining_minor"]:
                rows.append((kind, o["reference"], o["remaining_minor"]))
                counts = principal_assigned if kind == "principal" else interest_assigned
                counts[o["reference"]] = counts.get(o["reference"], 0) + o["remaining_minor"]
    for c in s["charges"]:
        if c["kind"] == "interest":
            rows.append(("interest", c["id"], c["remaining_minor"] - interest_assigned.get(c["id"], 0)))
    for o in s["obligations"]:
        if o["kind"] == "principal" and o["due_at"] > s["at"] and o["remaining_minor"]:
            rows.append(("principal", o["reference"], o["remaining_minor"]))
            principal_assigned[o["reference"]] = principal_assigned.get(o["reference"], 0) + o["remaining_minor"]
    rows.extend(("fee", c["id"], c["remaining_minor"]) for c in s["charges"] if c["kind"] == "fee")
    rows.extend(
        ("principal", o["operation_id"], o["principal_minor"] - principal_assigned.get(o["operation_id"], 0))
        for o in _lots(s)
    )
    return [row for row in rows if row[2]]


def _validate_command(command):
    fields = {
        "accept": set(),
        "freeze": set(),
        "unfreeze": set(),
        "close": set(),
        "increase": {"limit_minor"},
        "reserve": {"operation_id", "amount_minor", "operation_kind"},
        "settle": {"operation_id"},
        "release": {"operation_id"},
        "repay": {"operation_id", "amount_minor"},
        "refund": {"operation_id", "original_operation_id", "amount_minor"},
    }
    if not isinstance(command, dict) or not isinstance(command.get("type"), str):
        raise CreditError("invalid_command")
    expected = fields.get(command["type"])
    if expected is None or set(command) != expected | {"type"}:
        raise CreditError("invalid_command_fields")
    for field in ("operation_id", "original_operation_id"):
        if field in command and (
            not isinstance(command[field], str) or not command[field] or len(command[field]) > 160
        ):
            raise CreditError("invalid_operation_id")
    for field in ("amount_minor", "limit_minor"):
        if field in command:
            _amount(command[field])


def execute(state, command, at):
    _validate_command(command)
    s = advance(state, at)
    kind = command.get("type")
    if s["status"] == "closed" and kind != "refund":
        if kind == "close":
            return s
        raise CreditError("facility_closed")
    if kind == "accept":
        if s["status"] != "offered":
            raise CreditError("already_accepted")
        s["status"] = "active"
        s["pending_limit"] = {
            "limit_minor": s["limit_minor"],
            "available_at": (_time(at) + timedelta(hours=_cooling(s["limit_minor"]))).isoformat(),
        }
        _entry(s, "accepted", limit_minor=s["limit_minor"])
        return advance(s, at)
    if s["status"] == "offered":
        if kind == "close":
            s["status"] = "closed"
            _entry(s, "closed")
            return s
        raise CreditError("not_accepted")
    if kind == "increase":
        limit = _amount(command["limit_minor"])
        if limit <= s["limit_minor"] or s["pending_limit"]:
            raise CreditError("invalid_limit_increase")
        s["limit_minor"] = limit
        s["pending_limit"] = {
            "limit_minor": limit,
            "available_at": (_time(at) + timedelta(hours=_cooling(limit))).isoformat(),
        }
        _entry(s, "limit_increased", limit_minor=limit)
        return advance(s, at)
    if kind in ("freeze", "unfreeze"):
        desired = "frozen" if kind == "freeze" else "active"
        if s["status"] != desired:
            s["status"] = desired
            _entry(s, desired)
        return s
    if kind == "close":
        if view(s)["full_payoff_minor"] or _totals(s)[3]:
            raise CreditError("outstanding_debt_or_reserves")
        s["status"] = "closed"
        s["pending_limit"] = None
        for op in _lots(s):
            op["accrued"] = "0"
        _entry(s, "closed")
        return s
    if kind == "reserve":
        key = str(command["operation_id"])
        amount = _amount(command["amount_minor"])
        op_kind = command["operation_kind"]
        if op_kind not in ("purchase", "transfer", "cash"):
            raise CreditError("invalid_operation_kind")
        if key in s["operations"]:
            old = s["operations"][key]
            if old["amount_minor"] != amount or old["operation_kind"] != op_kind:
                raise CreditError("operation_conflict")
            return s
        fee = 0 if op_kind == "purchase" else _round(Decimal(amount) * Decimal("0.03")) + 30000
        if amount + fee > view(s)["available_minor"]:
            raise CreditError("insufficient_credit")
        s["operations"][key] = {
            "operation_id": key,
            "operation_kind": op_kind,
            "state": "reserved",
            "amount_minor": amount,
            "fee_minor": fee,
            "principal_minor": 0,
            "refunded_minor": 0,
            "sequence": len(s["operations"]) + 1,
        }
        _entry(s, "reserved", operation_id=key, amount_minor=amount, fee_minor=fee)
    elif kind in ("settle", "release"):
        key = str(command["operation_id"])
        if key not in s["operations"]:
            raise CreditError("operation_not_found")
        op = s["operations"][key]
        desired = "settled" if kind == "settle" else "released"
        if op["state"] == desired:
            return s
        if op["state"] != "reserved":
            raise CreditError("invalid_operation_state")
        if kind == "settle":
            if s["status"] != "active" or _overdue(s):
                raise CreditError("spending_blocked")
            if sum(_totals(s)) > s["released_limit_minor"]:
                raise CreditError("insufficient_credit")
            op.update(
                state="settled",
                principal_minor=op["amount_minor"],
                settled_at=s["at"],
                conditional=op["operation_kind"] == "purchase" and s["grace"],
                accrued="0",
            )
            if op["fee_minor"]:
                s["charges"].append(
                    {
                        "id": "fee:" + key,
                        "kind": "fee",
                        "at": s["at"],
                        "remaining_minor": op["fee_minor"],
                        "operation_id": key,
                    }
                )
        else:
            op["state"] = "released"
        _entry(s, desired, operation_id=key, amount_minor=op["amount_minor"], fee_minor=op["fee_minor"])
    elif kind == "refund":
        key = str(command["operation_id"])
        amount = _amount(command["amount_minor"])
        previous = s["commands"].get(key)
        if previous:
            if previous != command:
                raise CreditError("operation_conflict")
            return s
        original = str(command["original_operation_id"])
        op = s["operations"].get(original)
        if not op or op["state"] != "settled":
            raise CreditError("refund_requires_settlement")
        if amount > op["amount_minor"] - op["refunded_minor"]:
            raise CreditError("refund_exceeds_original")
        reduction = min(amount, op["principal_minor"])
        _reduce(s, "principal", original, reduction)
        op["refunded_minor"] += amount
        s["commands"][key] = deepcopy(command)
        _entry(
            s,
            "refunded",
            operation_id=key,
            original_operation_id=original,
            amount_minor=amount,
            principal_reduction_minor=reduction,
            surplus_minor=amount - reduction,
        )
        if view(s)["full_payoff_minor"] == 0:
            s["grace"] = True
    elif kind == "repay":
        key = str(command["operation_id"])
        amount = _amount(command["amount_minor"])
        previous = s["commands"].get(key)
        if previous:
            if previous != command:
                raise CreditError("operation_conflict")
            return s
        if amount > view(s)["full_payoff_minor"]:
            raise CreditError("repayment_exceeds_payoff")
        # Entering the payoff-only accrued remainder requires a full interest
        # calculation first, even when the customer pays only part of it.
        if amount == view(s)["full_payoff_minor"] or amount > sum(_totals(s)[:3]):
            for op in _lots(s):
                if not op["conditional"]:
                    _post_interest(s, op)
        left = amount
        for component, ref, available in _allocation(s):
            used = min(left, available)
            if used:
                _reduce(s, component, ref, used)
            left -= used
        if left:
            raise CreditError("repayment_allocation_failed")
        if view(s)["full_payoff_minor"] == 0:
            s["grace"] = True
        s["commands"][key] = deepcopy(command)
        _entry(s, "repaid", operation_id=key, amount_minor=amount)
    else:
        raise CreditError("unknown_command")
    return s


def advance(state, at):
    target = _time(at)
    s = deepcopy(state)
    if target < datetime.fromisoformat(s["at"]):
        raise CreditError("time_reversal")
    cursor = datetime.fromisoformat(s["at"])
    while True:
        midnight = cursor.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        pending = s["pending_limit"]
        availability = datetime.fromisoformat(pending["available_at"]) if pending else None
        boundary = min(midnight, availability) if availability else midnight
        if boundary > target:
            break
        s["at"] = boundary.isoformat()
        if availability == boundary:
            s["released_limit_minor"] = pending["limit_minor"]
            s["pending_limit"] = None
            _entry(s, "limit_available", limit_minor=s["released_limit_minor"])
        if midnight == boundary:
            day = boundary - timedelta(days=1)
            for op in _lots(s):
                rate = Decimal("0.36") if op["operation_kind"] == "purchase" else Decimal("0.48")
                increment = Decimal(op["principal_minor"]) * rate / (366 if calendar.isleap(day.year) else 365)
                op["accrued"] = str(Decimal(op["accrued"]) + increment)
            if boundary.day == 1:
                _statement(s, boundary)
            if boundary.day == 26:
                due_statements = [t for t in s["statements"] if t["due_at"] == s["at"]]
                unpaid = any(
                    s["operations"][key]["principal_minor"] for t in due_statements for key in t["purchase_ids"]
                )
                if s["grace"] and (unpaid or _overdue(s)):
                    s["grace"] = False
                    for op in _lots(s):
                        if op["conditional"] and op["principal_minor"]:
                            op["conditional"] = False
                            _post_interest(s, op)
                    _entry(s, "grace_lost")
                if _overdue(s):
                    _entry(s, "overdue", amount_minor=_overdue(s))
        cursor = boundary
    s["at"] = target.isoformat()
    return s


def view(state):
    s = deepcopy(state)
    principal, interest, fees, reserved = _totals(s)
    capacity = max(0, s["released_limit_minor"] - principal - interest - fees - reserved)
    # A carried negative half-kopeck rounding residual is not a customer credit
    # and cannot cancel principal in a payoff quote.
    ordinary = sum(max(0, _round(o["accrued"])) for o in _lots(s) if not o["conditional"])
    conditional = sum(_round(o["accrued"]) for o in _lots(s) if o["conditional"])
    relevant = next(
        (
            t
            for t in s["statements"]
            if t["due_at"] > s["at"] and any(s["operations"][key]["principal_minor"] for key in t["purchase_ids"])
        ),
        None,
    )
    targets = set(relevant["purchase_ids"]) if relevant and s["grace"] else set()
    cost = grace_cost = 0
    for component, ref, amount in _allocation(s):
        cost += amount
        if component == "principal" and ref in targets:
            grace_cost = cost
    return {
        "status": s["status"],
        "limit_minor": s["limit_minor"],
        "released_limit_minor": s["released_limit_minor"],
        "available_minor": capacity if s["status"] == "active" and not _overdue(s) else 0,
        "principal_minor": principal,
        "interest_minor": interest,
        "fees_minor": fees,
        "reserved_minor": reserved,
        "overdue_minor": _overdue(s),
        "minimum_due_minor": sum(o["remaining_minor"] for o in s["obligations"]),
        "full_payoff_minor": principal + interest + fees + ordinary,
        "grace_payoff_minor": grace_cost,
        "unposted_interest_minor": ordinary,
        "conditional_interest_minor": conditional,
        "grace": s["grace"],
        "pending_limit": s["pending_limit"],
        "operations": s["operations"],
        "entries": s["entries"],
        "statements": s["statements"],
    }
