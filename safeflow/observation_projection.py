"""Join only already-recorded account evidence to a causal attempt stream.

The batch may contain future records, but each payment receives only records
available strictly before it. The strict telemetry snapshot boundary separately
rejects future evidence. No logs are fabricated when a source is absent.
"""

from collections import defaultdict
from collections.abc import Iterable

from safeflow.contracts import ObservedEvent
from safeflow.network_features import NETWORK_FEATURE_NAMES, NetworkFeatureState
from safeflow.telemetry import KINDS, PrepaymentObservation, telemetry_features

OBSERVATION_FEATURE_VERSION = "features.v5"
OBSERVATION_FEATURE_NAMES = (
    *NETWORK_FEATURE_NAMES,
    *(name for kind in KINDS for name in (f"seconds_since_{kind}", f"{kind}_unknown")),
)


def observation_feature_rows(
    events: Iterable[ObservedEvent | dict],
    observations: Iterable[PrepaymentObservation | dict],
    timezone_offset_minutes: int = 180,
) -> list[dict[str, float | None]]:
    """Project all supplied observations as-of each ordered payment attempt.

    Source account keys isolate evidence. Retain the latest occurred record per
    kind and beneficiary, so delayed older records do not reset recency. None
    remains None; the model's preprocessing must explicitly handle missingness.
    """
    observations = [PrepaymentObservation.model_validate(value) for value in observations]
    if len({value.observation_id for value in observations}) != len(observations):
        raise ValueError("duplicate observation_id")
    observations.sort(key=lambda value: (value.recorded_at, value.occurred_at))
    latest = defaultdict(dict)
    state, cursor, rows = NetworkFeatureState(timezone_offset_minutes), 0, []
    for value in events:
        event = ObservedEvent.model_validate(value)
        row = state.observe(event)
        while cursor < len(observations) and observations[cursor].recorded_at < event.occurred_at:
            evidence = observations[cursor]
            key = (evidence.kind, evidence.subject_id if evidence.kind == "beneficiary_registration" else None)
            previous = latest[evidence.source_account_id].get(key)
            if previous is None or evidence.occurred_at > previous.occurred_at:
                latest[evidence.source_account_id][key] = evidence
            cursor += 1
        rows.append({**row, **telemetry_features(event, latest[event.source_account_id].values())})
    return rows
