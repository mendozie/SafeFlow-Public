"""Causal global report context from public payments and reports.

For a decision at t, exposure is the unique public attempted event IDs in
[t-30d, t-24h); reports are unique IDs whose source_case_last_at is in the
same window and whose available_at is strictly before t. Amounts are positive
canonical RUB minor units. G_R/G_N and G_R*100_000_000/G_A are case complaints
per payment attempt and per million attempted RUB, never fraud probabilities.
Both rates are zero when their denominator is zero; explicit empty-exposure and
zero-rate flags retain that distinction.

The final four columns compare existing direct and linked report densities to
the global rate. Relative density is local density / global rate, or zero when
the global rate is zero. Numerical excess is (R_local - N_local*global_rate)
/ sqrt(N_local*global_rate + 1); it is not a significance statistic. The
caller supplies the already projected 14 direct/linked density columns aligned
with each public event, and verifies parity with its saved 85-column matrix.
Private fields are not read; future reports cannot affect a past row.
"""

from bisect import bisect_left, insort
from datetime import timedelta
from math import sqrt

import numpy as np

from scripts.phase4.lab_quality_report_density import _rub_amount, _time

GLOBAL_CONTEXT_FEATURE_NAMES = (
    "global_report_count_30d_lag",
    "global_incoming_attempt_count_30d_lag",
    "global_incoming_attempt_amount_minor_30d_lag",
    "global_reports_per_incoming_attempt_30d_lag",
    "global_reports_per_million_rub_attempted_30d_lag",
    "global_empty_exposure_30d_lag",
    "global_zero_report_rate_30d_lag",
    "receiver_direct_density_relative_to_global_30d_lag",
    "receiver_linked_density_relative_to_global_30d_lag",
    "receiver_direct_report_excess_vs_global_30d_lag",
    "receiver_linked_report_excess_vs_global_30d_lag",
)


def project_global_report_context(events, reports, density_rows):
    """Return one global-context feature row per chronological public event."""
    events = list(events)
    density_rows = np.asarray(density_rows, dtype=np.float64)
    if density_rows.shape != (len(events), 14) or not np.isfinite(density_rows).all():
        raise ValueError("global context requires finite 14-column density rows aligned with events")
    if (density_rows[:, [0, 1, 3, 7, 8, 10]] < 0).any():
        raise ValueError("global context requires nonnegative local density counts and rates")

    event_by_id = {}
    last_at = None
    for event in events:
        at = _time(event["occurred_at"])
        if last_at is not None and at < last_at:
            raise ValueError("global context requires chronological payments")
        last_at = at
        amount = _rub_amount(event["money"])
        signature = (at, event["target_account_id"], amount)
        event_id = event["event_id"]
        if event_id in event_by_id and event_by_id[event_id] != signature:
            raise ValueError("conflicting payment event identity")
        event_by_id[event_id] = signature

    unique_events = sorted(((at, amount) for at, _, amount in event_by_id.values()), key=lambda row: row[0])
    event_times = [at for at, _ in unique_events]
    prefix_amount = [0]
    for _, amount in unique_events:
        prefix_amount.append(prefix_amount[-1] + amount)

    report_by_id = {}
    for report in reports:
        available = _time(report["available_at"])
        source = _time(report["source_case_last_at"])
        if available - source < timedelta(hours=24):
            raise ValueError("global context report requires 24h minimum availability delay")
        signature = (available, source, report["recipient"])
        report_id = report["report_id"]
        if report_id in report_by_id and report_by_id[report_id] != signature:
            raise ValueError("conflicting receiver report identity")
        report_by_id[report_id] = signature
    available_reports = sorted(report_by_id.values(), key=lambda row: row[0])

    rows = []
    available_sources = []
    report_index = 0
    for event, local in zip(events, density_rows, strict=True):
        at = _time(event["occurred_at"])
        start, end = at - timedelta(days=30), at - timedelta(hours=24)
        low, high = bisect_left(event_times, start), bisect_left(event_times, end)
        global_attempt_count = high - low
        global_amount = prefix_amount[high] - prefix_amount[low]

        while report_index < len(available_reports) and available_reports[report_index][0] < at:
            insort(available_sources, available_reports[report_index][1])
            report_index += 1
        global_report_count = bisect_left(available_sources, end) - bisect_left(available_sources, start)
        global_rate = global_report_count / global_attempt_count if global_attempt_count else 0.0
        global_amount_rate = global_report_count * 100_000_000 / global_amount if global_amount else 0.0
        direct_r, direct_n, direct_density = local[[0, 1, 3]]
        linked_r, linked_n, linked_density = local[[7, 8, 10]]
        rows.append(
            (
                global_report_count,
                global_attempt_count,
                global_amount,
                global_rate,
                global_amount_rate,
                float(global_attempt_count == 0),
                float(global_rate == 0),
                direct_density / global_rate if global_rate else 0.0,
                linked_density / global_rate if global_rate else 0.0,
                (direct_r - direct_n * global_rate) / sqrt(direct_n * global_rate + 1),
                (linked_r - linked_n * global_rate) / sqrt(linked_n * global_rate + 1),
            )
        )
    result = np.asarray(rows, dtype=np.float64).reshape(-1, len(GLOBAL_CONTEXT_FEATURE_NAMES))
    if not np.isfinite(result).all():
        raise ValueError("global context produced non-finite features")
    return result
