"""Sequential observations, with no truth input."""

from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import timedelta

from safeflow.contracts import ObservedEvent

FEATURE_VERSION = "features.v2"
FEATURE_NAMES = (
    "amount_rub",
    "count_1h",
    "sum_1h_rub",
    "count_1d",
    "sum_1d_rub",
    "count_7d",
    "sum_7d_rub",
    "recipient_new",
    "device_changed",
    "recipient_unknown",
    "device_unknown",
    "night",
)


class FeatureState:
    def __init__(self, timezone_offset_minutes: int = 180):
        if type(timezone_offset_minutes) is not int or not -1440 < timezone_offset_minutes < 1440:
            raise ValueError("timezone offset must be integer minutes within one day")
        self.timezone_offset_minutes = timezone_offset_minutes
        self._history = defaultdict(deque)
        self._last_key = None
        self._stream_id = None
        self._seen = set()

    def observe(self, event: ObservedEvent) -> dict[str, float]:
        # model_copy/model_construct can bypass validation even on frozen models.
        event = ObservedEvent.model_validate(event)
        if self._stream_id is not None and self._stream_id != event.stream_id:
            raise ValueError("a state belongs to one stream")
        if event.event_id in self._seen:
            raise ValueError("duplicate event")
        key = (event.occurred_at, event.event_seq)
        if self._last_key is not None and (key <= self._last_key or event.event_seq <= self._last_key[1]):
            raise ValueError("event time and sequence must increase")
        row = dict.fromkeys(FEATURE_NAMES, 0.0)
        row.update(
            amount_rub=event.money.minor / 100,
            recipient_new=float(event.recipient_new is True),
            device_changed=float(event.device_changed is True),
            recipient_unknown=float(event.recipient_new is None),
            device_unknown=float(event.device_changed is None),
        )
        local_hour = (event.occurred_at + timedelta(minutes=self.timezone_offset_minutes)).hour
        row["night"] = float(local_hour < 6 or local_hour >= 22)
        history = self._history[event.source_account_id]
        while history and history[0][0] < event.occurred_at - timedelta(days=7):
            history.popleft()
        for name, window in (("1h", timedelta(hours=1)), ("1d", timedelta(days=1)), ("7d", timedelta(days=7))):
            amounts = [amount for occurred_at, amount in history if occurred_at >= event.occurred_at - window]
            row[f"count_{name}"] = float(len(amounts))
            row[f"sum_{name}_rub"] = sum(amounts) / 100
        self._last_key = key
        self._stream_id = event.stream_id
        self._seen.add(event.event_id)
        history.append((event.occurred_at, event.money.minor))
        return row


def feature_rows(events: Iterable[ObservedEvent], timezone_offset_minutes: int = 180) -> list[dict[str, float]]:
    state = FeatureState(timezone_offset_minutes)
    return [state.observe(event) for event in events]
