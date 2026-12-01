"""Project ordered public attempts onto the default manual banking contract."""

from collections.abc import Iterable

from safeflow.contracts import ObservedEvent
from safeflow.features import feature_rows


def manual_observations(events: Iterable[ObservedEvent]) -> tuple[ObservedEvent, ...]:
    """Keep every accepted attempt; mask context missing in manual requests.

    Pending/cancelled outcomes are deliberately absent from this public seam.
    Recipient familiarity is the source-target attempt history, not a generator
    address book. One caller supplies one complete, chronologically ordered
    world prefix; excluded training rows still belong in that prefix.
    """
    seen_pairs = set()
    seen_ids = set()
    observations = []
    stream_id = None
    last_key = None
    for value in events:
        event = ObservedEvent.model_validate(value)
        if event.event_id in seen_ids:
            raise ValueError("duplicate event")
        seen_ids.add(event.event_id)
        if stream_id is not None and event.stream_id != stream_id:
            raise ValueError("manual history belongs to one stream")
        stream_id = event.stream_id
        key = (event.occurred_at, event.event_seq)
        if last_key is not None and (key <= last_key or event.event_seq <= last_key[1]):
            raise ValueError("event time and sequence must increase")
        last_key = key
        pair = (event.source_account_id, event.target_account_id)
        observations.append(event.model_copy(update={"recipient_new": pair not in seen_pairs, "device_changed": None}))
        seen_pairs.add(pair)
    return tuple(observations)


def manual_feature_rows(events: Iterable[ObservedEvent]) -> list[dict[str, float]]:
    return feature_rows(manual_observations(events))
