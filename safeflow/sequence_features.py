"""Causal, account-specific history of v5 snapshots."""

from collections import defaultdict, deque

from safeflow.contracts import ObservedEvent
from safeflow.observation_projection import OBSERVATION_FEATURE_NAMES, observation_feature_rows

SEQUENCE_FEATURE_VERSION = "features.v5-seq4"
SEQUENCE_FEATURE_NAMES = (
    *OBSERVATION_FEATURE_NAMES,
    *(
        name
        for lag in range(1, 5)
        for name in (*(f"lag_{lag}_{key}" for key in OBSERVATION_FEATURE_NAMES), f"lag_{lag}_age_seconds")
    ),
)


def sequence_feature_rows(events, observations, timezone_offset_minutes=180):
    events = [ObservedEvent.model_validate(event) for event in events]
    observations = list(observations)
    streams = defaultdict(list)
    for index, event in enumerate(events):
        streams[event.stream_id].append((index, event))
    base = [None] * len(events)
    for group in streams.values():
        snapshots = observation_feature_rows([event for _, event in group], observations, timezone_offset_minutes)
        for (index, _), snapshot in zip(group, snapshots, strict=True):
            base[index] = snapshot
    history, rows = defaultdict(lambda: deque(maxlen=4)), []
    for event, snapshot in zip(events, base, strict=True):
        previous = history[event.stream_id, event.source_account_id]
        row = dict(snapshot)
        for lag in range(1, 5):
            stamp, old = previous[-lag] if lag <= len(previous) else (None, None)
            row.update({f"lag_{lag}_{key}": old[key] if old is not None else None for key in OBSERVATION_FEATURE_NAMES})
            row[f"lag_{lag}_age_seconds"] = (event.occurred_at - stamp).total_seconds() if stamp else None
        rows.append(row)
        previous.append((event.occurred_at, snapshot))
    return rows
