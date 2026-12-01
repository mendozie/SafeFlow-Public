"""Causal account-relative context, independent of synthetic truth and world profiles."""

import math
from collections.abc import Iterable
from datetime import timedelta

from safeflow.contracts import ObservedEvent
from safeflow.features import FEATURE_NAMES, FeatureState

CONTEXT_FEATURE_VERSION = "features.v3"
CONTEXT_FEATURE_NAMES = (
    *FEATURE_NAMES,
    "source_amount_mean_7d_rub",
    "source_amount_std_7d_rub",
    "source_amount_min_7d_rub",
    "source_amount_max_7d_rub",
    "amount_to_mean_7d",
    "amount_zscore_7d",
    "source_history_count",
    "source_cold_start",
    "source_window_empty",
    "seconds_since_source_previous",
    "source_previous_missing",
    "target_count_7d",
    "target_sum_7d_rub",
    "seconds_since_target_previous",
    "target_previous_missing",
    "device_change_rate_7d",
    "device_history_unknown",
    "previous_device_changed",
    "previous_device_unknown",
    "previous_burst",
    "transfer_is_own",
)


class ContextFeatureState:
    """One ordered stream; all extra signals use prior observable attempts only.

    Amount and known-device summaries cover the inclusive previous seven days.
    Population variance uses integer minor-unit moments before conversion.
    Z-scores use max(std, 1 RUB); an empty amount window has zero ratios.
    Lifetime counts and previous-attempt timestamps survive window expiration.
    Previous burst means at least three prior one-hour attempts at the previous
    source attempt. Missing indicators distinguish absent history from zero.
    """

    def __init__(self, timezone_offset_minutes: int = 180):
        self._base = FeatureState(timezone_offset_minutes)
        self._history = {}
        self._source_counts = {}
        self._source_previous = {}
        self._target_previous = {}
        self._previous_device = {}
        self._previous_burst = {}

    def observe(self, event: ObservedEvent) -> dict[str, float]:
        event = ObservedEvent.model_validate(event)
        cutoff = event.occurred_at - timedelta(days=7)
        history = [prior for prior in self._history.get(event.source_account_id, ()) if prior.occurred_at >= cutoff]
        row = dict.fromkeys(CONTEXT_FEATURE_NAMES, 0.0)
        source_count = self._source_counts.get(event.source_account_id, 0)
        row.update(
            source_history_count=float(source_count),
            source_cold_start=float(source_count == 0),
            source_window_empty=float(not history),
        )
        source_previous = self._source_previous.get(event.source_account_id)
        target_key = (event.source_account_id, event.target_account_id)
        target_previous = self._target_previous.get(target_key)
        target_history = [prior for prior in history if prior.target_account_id == event.target_account_id]
        row.update(
            source_previous_missing=float(source_previous is None),
            seconds_since_source_previous=(event.occurred_at - source_previous).total_seconds()
            if source_previous
            else 0.0,
            target_previous_missing=float(target_previous is None),
            seconds_since_target_previous=(event.occurred_at - target_previous).total_seconds()
            if target_previous
            else 0.0,
            target_count_7d=float(len(target_history)),
            target_sum_7d_rub=sum(prior.money.minor for prior in target_history) / 100,
        )
        known_devices = [prior.device_changed for prior in history if prior.device_changed is not None]
        previous_device = self._previous_device.get(event.source_account_id)
        row.update(
            device_change_rate_7d=sum(known_devices) / len(known_devices) if known_devices else 0.0,
            device_history_unknown=float(not known_devices),
            previous_device_changed=float(previous_device is True),
            previous_device_unknown=float(previous_device is None),
        )
        amounts = [prior.money.minor for prior in history]
        if amounts:
            count, total = len(amounts), sum(amounts)
            mean = total / count / 100
            variance_numerator = count * sum(amount * amount for amount in amounts) - total * total
            std = math.sqrt(variance_numerator) / count / 100
            row.update(
                source_amount_mean_7d_rub=mean,
                source_amount_std_7d_rub=std,
                source_amount_min_7d_rub=min(amounts) / 100,
                source_amount_max_7d_rub=max(amounts) / 100,
                amount_to_mean_7d=(event.money.minor / 100) / mean,
                amount_zscore_7d=(event.money.minor / 100 - mean) / max(std, 1.0),
            )
        row.update(
            previous_burst=float(self._previous_burst.get(event.source_account_id, False)),
            transfer_is_own=float(event.transfer_kind == "own"),
        )
        # Base validation rejects duplicates/order/stream errors before either history is changed.
        row.update(self._base.observe(event))
        self._history[event.source_account_id] = [*history, event]
        self._source_counts[event.source_account_id] = source_count + 1
        self._source_previous[event.source_account_id] = event.occurred_at
        self._target_previous[target_key] = event.occurred_at
        self._previous_device[event.source_account_id] = event.device_changed
        self._previous_burst[event.source_account_id] = row["count_1h"] >= 3
        return row


def context_feature_rows(events: Iterable[ObservedEvent], timezone_offset_minutes: int = 180) -> list[dict[str, float]]:
    state = ContextFeatureState(timezone_offset_minutes)
    return [state.observe(event) for event in events]
