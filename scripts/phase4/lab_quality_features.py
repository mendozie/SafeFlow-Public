"""Research-only features from past public attempts and available sessions.

These are observations of the saved H3 stream, not recipient account age,
settled flow, private generator roles, or fraud truth. Equal-time attempts are
evaluated together before any of them enters the history.
"""

from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta

import numpy as np

FEATURE_NAMES = (
    "recipient_incoming_1h",
    "recipient_incoming_6h",
    "recipient_incoming_7d",
    "recipient_distinct_senders_7d",
    "recipient_sender_repeat_7d",
    "recipient_distinct_sender_ratio_7d",
    "recipient_observed_age_seconds",
    "recipient_lifetime_incoming",
    "auth_session_age_fraction",
    "auth_session_remaining_seconds",
)


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def feature_rows(events, auth_logs, access_links):
    """Return one causal numeric row per event in stream order."""
    links = {}
    for link in access_links:
        event_id = link["event_id"]
        if event_id in links:
            raise ValueError("duplicate access link")
        links[event_id] = link
    logs = sorted(
        (r for r in auth_logs if r["kind"] == "session_created"),
        key=lambda r: (_time(r["recorded_at"]), r.get("auth_seq", 0)),
    )
    sessions = {}
    cursor = 0
    history = defaultdict(deque)
    first = {}
    lifetime = Counter()
    rows = []
    previous_time = None
    pending = []

    def commit_pending():
        for event, at in pending:
            target = event["target_account_id"]
            history[target].append((at, event["source_account_id"]))
            first.setdefault(target, at)
            lifetime[target] += 1
        pending.clear()

    for event in events:
        at = _time(event["occurred_at"])
        if previous_time is not None and at < previous_time:
            raise ValueError("events must be time ordered")
        if previous_time is not None and at > previous_time:
            commit_pending()
        previous_time = at
        while cursor < len(logs) and _time(logs[cursor]["recorded_at"]) < at:
            log = logs[cursor]
            sessions[(log["source_account_id"], log["session_id"])] = log
            cursor += 1
        target = event["target_account_id"]
        sender = event["source_account_id"]
        past = history[target]
        oldest = at - timedelta(days=7)
        while past and past[0][0] < oldest:
            past.popleft()
        hour = at - timedelta(hours=1)
        six_hours = at - timedelta(hours=6)
        counts = Counter(source for _, source in past)
        count = len(past)
        link = links.get(event["event_id"])
        session = sessions.get((sender, link["session_id"])) if link else None
        valid_session = (
            session is not None
            and link["source_account_id"] == sender
            and link["device_id"] == session["device_id"]
            and _time(link["authenticated_at"]) < at
            and _time(session["occurred_at"]) <= _time(link["authenticated_at"])
            and _time(session["session_expires_at"]) > at
        )
        age_fraction = remaining = np.nan
        if valid_session:
            issued = _time(session["occurred_at"])
            expires = _time(session["session_expires_at"])
            ttl = (expires - issued).total_seconds()
            if ttl <= 0:
                raise ValueError("nonpositive session TTL")
            age_fraction = (at - issued).total_seconds() / ttl
            remaining = (expires - at).total_seconds()
        rows.append(
            (
                float(sum(when >= hour for when, _ in past)),
                float(sum(when >= six_hours for when, _ in past)),
                float(count),
                float(len(counts)),
                float(counts[sender]),
                float(len(counts) / count) if count else np.nan,
                float((at - first[target]).total_seconds()) if target in first else np.nan,
                float(lifetime[target]),
                age_fraction,
                remaining,
            )
        )
        pending.append((event, at))
    return np.asarray(rows, dtype=np.float64).reshape(-1, len(FEATURE_NAMES))
