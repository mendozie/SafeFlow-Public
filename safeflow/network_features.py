"""Past observed transfer-attempt network; never settled flow or fraud labels."""

from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import timedelta

from safeflow.context_features import CONTEXT_FEATURE_NAMES, ContextFeatureState
from safeflow.contracts import ObservedEvent

NETWORK_FEATURE_VERSION = "features.v4"
NETWORK_FEATURE_NAMES = (
    *CONTEXT_FEATURE_NAMES,
    "recipient_incoming_count_1d",
    "recipient_incoming_sum_1d_rub",
    "recipient_distinct_senders_1d",
    "recipient_outgoing_count_1d",
    "recipient_outgoing_sum_1d_rub",
    "recipient_distinct_payees_1d",
    "reverse_pair_count_1d",
    "source_incoming_count_1d",
    "recipient_observed_before",
    "recipient_seconds_since_previous_attempt",
)


class NetworkFeatureState:
    """Directed past-attempt context, within the observed stream only.

    Inclusive one-day windows exclude the current attempt. Counts/sums describe
    attempts, not executed transfers or a bank-wide account balance. Lifetime
    recipient observation and recency do not imply real account opening age.
    Equal timestamps follow the validated event sequence, never future events.
    """

    def __init__(self, timezone_offset_minutes: int = 180):
        self._base = ContextFeatureState(timezone_offset_minutes)
        self._incoming = defaultdict(deque)
        self._outgoing = defaultdict(deque)
        self._previous = {}

    def observe(self, event: ObservedEvent) -> dict[str, float]:
        event = ObservedEvent.model_validate(event)
        row = self._base.observe(event)
        cutoff = event.occurred_at - timedelta(days=1)
        incoming = self._incoming[event.target_account_id]
        outgoing = self._outgoing[event.target_account_id]
        source_incoming = self._incoming[event.source_account_id]
        source_outgoing = self._outgoing[event.source_account_id]
        for history in (incoming, outgoing, source_incoming, source_outgoing):
            while history and history[0].occurred_at < cutoff:
                history.popleft()
        row.update(
            recipient_incoming_count_1d=float(len(incoming)),
            recipient_incoming_sum_1d_rub=sum(e.money.minor for e in incoming) / 100,
            recipient_distinct_senders_1d=float(len({e.source_account_id for e in incoming})),
            recipient_outgoing_count_1d=float(len(outgoing)),
            recipient_outgoing_sum_1d_rub=sum(e.money.minor for e in outgoing) / 100,
            recipient_distinct_payees_1d=float(len({e.target_account_id for e in outgoing})),
            reverse_pair_count_1d=float(sum(e.target_account_id == event.source_account_id for e in outgoing)),
            source_incoming_count_1d=float(len(source_incoming)),
            recipient_observed_before=float(event.target_account_id in self._previous),
            recipient_seconds_since_previous_attempt=(
                event.occurred_at - self._previous[event.target_account_id]
            ).total_seconds()
            if event.target_account_id in self._previous
            else 0.0,
        )
        incoming.append(event)
        source_outgoing.append(event)
        self._previous[event.source_account_id] = event.occurred_at
        self._previous[event.target_account_id] = event.occurred_at
        return row


def network_feature_rows(events: Iterable[ObservedEvent], timezone_offset_minutes: int = 180) -> list[dict[str, float]]:
    state = NetworkFeatureState(timezone_offset_minutes)
    return [state.observe(event) for event in events]
