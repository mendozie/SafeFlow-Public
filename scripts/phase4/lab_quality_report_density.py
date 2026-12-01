"""Causal report density from public attempted incoming payments.

At decision time t, lag-matched exposure uses [t-30d, t-24h): distinct
incoming public event IDs and their attempted RUB minor amounts. A complaint
counts only when its source_case_last_at is in that same window and its
available_at is strictly before t. Numerators count reported cases; the
denominators count payment attempts, so neither ratio is a probability.

Direct means the current target account. Linked means other accounts sharing
a device through successful receiver logins available strictly before t,
with each linked account included once even across multiple devices. For each
level, rates are reports / incoming attempts and reports * 100_000_000 /
attempted amount_minor (reports per million RUB). Empty exposure yields zero
rates and an explicit empty flag. Recent activity counts incoming attempts
in [t-1d, t), separately from the lag-matched report rates. Only public
events, receiver logins, and reports are accepted as inputs.
"""

import re
from bisect import bisect_left, insort
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

REPORT_DENSITY_FEATURE_NAMES = (
    "receiver_direct_report_count_30d_lag",
    "receiver_direct_incoming_attempt_count_30d_lag",
    "receiver_direct_incoming_attempt_amount_minor_30d_lag",
    "receiver_direct_reports_per_incoming_attempt_30d_lag",
    "receiver_direct_reports_per_million_rub_attempted_30d_lag",
    "receiver_direct_empty_exposure_30d_lag",
    "receiver_direct_incoming_attempt_count_1d",
    "receiver_linked_report_count_30d_lag",
    "receiver_linked_incoming_attempt_count_30d_lag",
    "receiver_linked_incoming_attempt_amount_minor_30d_lag",
    "receiver_linked_reports_per_incoming_attempt_30d_lag",
    "receiver_linked_reports_per_million_rub_attempted_30d_lag",
    "receiver_linked_empty_exposure_30d_lag",
    "receiver_linked_incoming_attempt_count_1d",
)


def _rub_amount(money):
    amount = money["amount_minor"]
    if money["currency"] != "RUB" or not isinstance(amount, str) or re.fullmatch(r"[1-9][0-9]{0,12}", amount) is None:
        raise ValueError("RUB money must be positive canonical minor units")
    return int(amount)


def _time(value):
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.utcoffset() is None:
        raise ValueError("receiver density requires timezone-aware times")
    return at


def project_report_density(events, logins, reports):
    """Return one numeric public-feature row per chronological decision event."""
    events = list(events)
    per_account = defaultdict(list)
    event_by_id = {}
    last_at = None
    for event in events:
        at = _time(event["occurred_at"])
        if last_at is not None and at < last_at:
            raise ValueError("report density requires chronological payments")
        last_at = at
        amount = _rub_amount(event["money"])
        signature = (at, event["target_account_id"], amount)
        event_id = event["event_id"]
        if event_id in event_by_id:
            if event_by_id[event_id] != signature:
                raise ValueError("conflicting payment event identity")
        else:
            event_by_id[event_id] = signature
            per_account[event["target_account_id"]].append((at, amount))

    account_times = {}
    account_prefix_amount = {}
    for account, history in per_account.items():
        account_times[account] = [at for at, _ in history]
        prefix = [0]
        for _, amount in history:
            prefix.append(prefix[-1] + amount)
        account_prefix_amount[account] = prefix

    accesses = []
    for access in logins:
        available, logged = _time(access["available_at"]), _time(access["logged_at"])
        if logged > available:
            raise ValueError("receiver login cannot be available before login")
        if not isinstance(access["success"], bool):
            raise ValueError("receiver login success must be boolean")
        accesses.append((available, access))
    accesses.sort(key=lambda row: row[0])
    report_by_id = {}
    for report in reports:
        report_id = report["report_id"]
        available = _time(report["available_at"])
        source = _time(report["source_case_last_at"])
        if available - source < timedelta(hours=24):
            raise ValueError("receiver report requires 24h minimum availability delay")
        signature = (available, source, report["recipient"])
        if report_id in report_by_id and report_by_id[report_id] != signature:
            raise ValueError("conflicting receiver report identity")
        report_by_id[report_id] = signature
    complaints = sorted(report_by_id.values(), key=lambda row: row[0])
    account_devices = defaultdict(set)
    device_accounts = defaultdict(set)
    account_report_times = defaultdict(list)
    access_index = report_index = 0

    def exposure(accounts, start, end):
        count = amount = 0
        for account in accounts:
            times = account_times.get(account, ())
            low, high = bisect_left(times, start), bisect_left(times, end)
            count += high - low
            if high != low:
                prefix = account_prefix_amount[account]
                amount += prefix[high] - prefix[low]
        return count, amount

    def density(accounts, at):
        start, end = at - timedelta(days=30), at - timedelta(hours=24)
        count, amount = exposure(accounts, start, end)
        report_count = sum(
            bisect_left(account_report_times[account], end) - bisect_left(account_report_times[account], start)
            for account in accounts
        )
        recent_count, _ = exposure(accounts, at - timedelta(days=1), at)
        return (
            report_count,
            count,
            amount,
            report_count / count if count else 0,
            report_count * 100_000_000 / amount if amount else 0,
            float(count == 0),
            recent_count,
        )

    rows = []
    for event in events:
        at = _time(event["occurred_at"])
        while access_index < len(accesses) and accesses[access_index][0] < at:
            access = accesses[access_index][1]
            if access["success"]:
                account, device = access["account_id"], access["device_id"]
                account_devices[account].add(device)
                device_accounts[device].add(account)
            access_index += 1
        while report_index < len(complaints) and complaints[report_index][0] < at:
            _, source, recipient = complaints[report_index]
            insort(account_report_times[recipient], source)
            report_index += 1
        target = event["target_account_id"]
        devices = account_devices[target]
        linked = set().union(*(device_accounts[device] for device in devices)) if devices else set()
        linked.discard(target)
        rows.append((*density({target}, at), *density(linked, at)))
    return np.asarray(rows, dtype=np.float64).reshape(-1, len(REPORT_DENSITY_FEATURE_NAMES))
