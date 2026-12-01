"""Public expanding-window Markov features with shared, frozen inference tables.

Four first-order transition models use fixed logarithmic bins and Laplace(1).
Personal histories are isolated by stream, account and payer/payee role. Equal
UTC timestamps score as one batch, before any batch updates. The saved state
contains no account, stream, event, case or label identifiers.
"""

import hashlib
import heapq
import json
import math
from datetime import datetime, timezone
from itertools import count

import numpy as np

SEQUENCE_FEATURE_NAMES = (
    "sequence_source_amount_surprisal",
    "sequence_source_interval_surprisal",
    "sequence_target_amount_surprisal",
    "sequence_target_interval_surprisal",
    "sequence_source_amount_missing",
    "sequence_source_interval_missing",
    "sequence_target_amount_missing",
    "sequence_target_interval_missing",
)
VERSION = "lab.sequence.shared-markov.v1"
BIN_COUNT = 25
BINNING = {
    "rule": "floor(log2(1+x)) clipped to [0,24]",
    "amount_unit": "RUB",
    "interval_unit": "second",
    "bins": BIN_COUNT,
}


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _bin(value):
    if not math.isfinite(value) or value < 0:
        raise ValueError("sequence bin requires a finite nonnegative value")
    return min(24, math.floor(math.log2(1 + value)))


def _rows(events, mask):
    previous = None
    identifiers = set()
    for index, (event, train) in enumerate(zip(events, mask, strict=True)):
        eid = event["event_id"]
        if not isinstance(eid, str) or not eid or eid in identifiers:
            raise ValueError("sequence events require unique nonempty IDs per stream")
        identifiers.add(eid)
        seq = event["event_seq"]
        if type(seq) is not int or seq < 1:
            raise ValueError("sequence event_seq must be a positive integer")
        stamp = datetime.fromisoformat(event["occurred_at"])
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("sequence event time must include a timezone")
        stamp = stamp.astimezone(timezone.utc)
        order = stamp, seq
        if previous is not None and order <= previous:
            raise ValueError("sequence events must follow strict time/event_seq order")
        previous = order
        source, target = event["source_account_id"], event["target_account_id"]
        if any(not isinstance(account, str) or not account for account in (source, target)):
            raise ValueError("sequence requires public source and target accounts")
        money = event["money"]
        if money["currency"] != "RUB":
            raise ValueError("sequence fixed amount bins require RUB")
        minor = money["amount_minor"]
        if isinstance(minor, bool) or not isinstance(minor, (str, int)):
            raise ValueError("sequence amount_minor must be a positive integer")
        try:
            integer = int(minor)
        except (ValueError, TypeError) as exc:
            raise ValueError("sequence amount_minor must be a positive integer") from exc
        if integer <= 0:
            raise ValueError("sequence amount_minor must be positive")
        try:
            amount_bin = _bin(integer / 100)
        except OverflowError as exc:
            raise ValueError("sequence amount exceeds finite range") from exc
        yield stamp, seq, index, source, target, amount_bin, bool(train)


def _streams(streams):
    keys = set()
    for stream in streams:
        key, events = stream["key"], stream["events"]
        if not isinstance(key, str) or not key or key in keys:
            raise ValueError("sequence stream keys must be unique nonempty strings")
        keys.add(key)
        mask = np.asarray(stream["train_mask"])
        if mask.ndim != 1 or len(mask) != len(events) or (len(mask) and mask.dtype.kind != "b"):
            raise ValueError("sequence train_mask must be aligned booleans")
        yield key, events, mask


def _project(streams, tables, *, event_weight=None):
    """Merge streams chronologically without materializing a global event copy."""
    outputs, histories, heap = {}, {}, []
    token = count()
    raw_updates = np.zeros((4, BIN_COUNT, BIN_COUNT), dtype=np.int64)
    row_totals = tables.sum(axis=2)
    audit = {"events": 0, "train_events": 0, "timestamp_batches": 0}

    def push(iterator, key):
        row = next(iterator, None)
        if row is not None:
            heapq.heappush(heap, (row[0], key, row[1], next(token), row, iterator))

    for key, events, mask in _streams(streams):
        outputs[key] = np.zeros((len(events), 8), dtype=np.float64)
        outputs[key][:, 4:] = 1
        push(iter(_rows(events, mask)), key)
    while heap:
        stamp = heap[0][0]
        batch = []
        while heap and heap[0][0] == stamp:
            _, key, _, _, row, iterator = heapq.heappop(heap)
            batch.append((key, row))
            push(iterator, key)
        audit["timestamp_batches"] += 1
        updates, personal = [], {}
        for key, (_, seq, index, source, target, amount_bin, train) in batch:
            audit["events"] += 1
            audit["train_events"] += int(train)
            for role, account in enumerate((source, target)):
                identity = key, role, account
                old = histories.get(identity)
                interval_bin = None
                interval_train = False
                if old is not None:
                    old_time, old_amount, old_interval, old_train, old_interval_train = old
                    interval_bin = _bin((stamp - old_time).total_seconds())
                    interval_train = old_train and train
                    transitions = (
                        (role * 2, old_amount, amount_bin, old_train and train),
                        (role * 2 + 1, old_interval, interval_bin, old_interval_train and train),
                    )
                    for channel, before, after, permitted in transitions:
                        if before is None:
                            continue
                        probability = (tables[channel, before, after] + 1) / (row_totals[channel, before] + BIN_COUNT)
                        outputs[key][index, channel] = -math.log(probability)
                        outputs[key][index, channel + 4] = 0
                        if event_weight is not None and permitted:
                            updates.append((channel, before, after))
                # Within a timestamp, the highest event_seq becomes the next
                # personal state, but peers never observe one another's state.
                if identity not in personal or personal[identity][0] < seq:
                    personal[identity] = (seq, (stamp, amount_bin, interval_bin, train, interval_train))
        histories.update({identity: value[1] for identity, value in personal.items()})
        if event_weight is not None:
            for channel, before, after in updates:
                raw_updates[channel, before, after] += 1
            # Integer counts make repeated-world weights and input-stream order
            # numerically reproducible, without floating accumulation drift.
            tables[:] = raw_updates * event_weight
            row_totals[:] = tables.sum(axis=2)
    audit["transition_updates"] = raw_updates.sum(axis=(1, 2)).tolist()
    audit["transition_weight"] = tables.sum(axis=(1, 2)).tolist()
    audit["missing_rows"] = {key: values[:, 4:].sum(axis=0).astype(int).tolist() for key, values in outputs.items()}
    return outputs, raw_updates, audit


def train_sequence_features(streams, *, event_weight=0.2):
    """Return expanding-window rows, JSON state and audit; only train enters fit.

    Amount transitions require two train payments. Interval transitions require
    all three payments forming the two intervals to be train. Earlier nontrain
    events can inform personal history and scored features, never fitted counts.
    The caller uses these rows for train only and reprojects validation with
    frozen_sequence_features over its full public history.
    """
    if (
        isinstance(event_weight, bool)
        or not isinstance(event_weight, (int, float))
        or not math.isfinite(event_weight)
        or event_weight <= 0
    ):
        raise ValueError("sequence event_weight must be finite and positive")
    tables = np.zeros((4, BIN_COUNT, BIN_COUNT), dtype=np.float64)
    outputs, raw, audit = _project(streams, tables, event_weight=event_weight)
    state = {
        "version": VERSION,
        "feature_names": list(SEQUENCE_FEATURE_NAMES),
        "binning": dict(BINNING),
        "laplace": 1.0,
        "event_weight": float(event_weight),
        "raw_counts": raw.tolist(),
        "counts": tables.tolist(),
        "transition_updates": audit["transition_updates"],
        "transition_weight": audit["transition_weight"],
        "fit_train_events": audit["train_events"],
    }
    state["sha256"] = _digest(state)
    audit["state_sha256"] = state["sha256"]
    audit["update_rule"] = "amount: two train payments; interval: three train payments; timestamp batch before updates"
    return outputs, state, audit


def _frozen_tables(state):
    plain = {key: value for key, value in state.items() if key != "sha256"}
    if state.get("sha256") != _digest(plain):
        raise ValueError("sequence frozen state hash changed")
    if (
        state.get("version") != VERSION
        or state.get("feature_names") != list(SEQUENCE_FEATURE_NAMES)
        or state.get("binning") != BINNING
        or state.get("laplace") != 1.0
    ):
        raise ValueError("sequence frozen state schema changed")
    tables = np.asarray(state["counts"], dtype=np.float64)
    raw = np.asarray(state["raw_counts"])
    weight = state["event_weight"]
    if (
        tables.shape != (4, BIN_COUNT, BIN_COUNT)
        or raw.shape != tables.shape
        or raw.dtype.kind not in "iu"
        or not np.isfinite(tables).all()
        or (raw < 0).any()
        or (tables < 0).any()
        or type(weight) not in (int, float)
        or not math.isfinite(weight)
        or weight <= 0
        or not np.array_equal(raw * weight, tables)
        or state["transition_updates"] != raw.sum(axis=(1, 2)).tolist()
        or not np.allclose(state["transition_weight"], tables.sum(axis=(1, 2)), rtol=0, atol=1e-12)
        or type(state["fit_train_events"]) is not int
        or state["fit_train_events"] < 0
    ):
        raise ValueError("sequence frozen counts or counters changed")
    return tables.copy()


def frozen_sequence_features(events, state):
    """Project full chronological public history with immutable shared tables."""
    tables = _frozen_tables(state)
    streams = [{"key": "frozen", "events": events, "train_mask": np.zeros(len(events), dtype=bool)}]
    outputs, _, _ = _project(streams, tables)
    return outputs["frozen"]
