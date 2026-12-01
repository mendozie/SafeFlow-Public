"""Causal own-sender incoming-flow projection; no learners or execution CLI."""

import csv
import hashlib
import math
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.phase4.aml_prefix import COLUMNS, CSV_HEADER, feature_names, project_features

SOURCE_SHA = "b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040"
SOURCE_BYTES = 475664283
PRIMARY_START = pd.Timestamp("2022-09-01")
PRIMARY_END = pd.Timestamp("2022-09-11")
SCHEMA = "safeflow.aml-sender-flow-projection.v1"
AMOUNT_FEATURES = (
    "sender_received_sum_1440_log1p",
    "amount_to_sender_received_sum_1440_log1p",
    "sender_received_currency_history_missing",
    "sender_received_sum_zero",
)
TEMPORAL_FEATURES = (
    "sender_in_count_60_log1p",
    "sender_in_count_1440_log1p",
    "sender_in_unique_sources_60_log1p",
    "sender_in_unique_sources_1440_log1p",
    "sender_last_in_minutes_1440_log1p",
    "sender_in_history_missing",
    "sender_in_window_60_complete",
    "sender_in_window_1440_complete",
)


def flow_feature_names(view="temporal"):
    if view not in {"amount", "temporal"}:
        raise ValueError("unknown sender-flow view")
    return (*feature_names("sender"), *AMOUNT_FEATURES, *(TEMPORAL_FEATURES if view == "temporal" else ()))


def load_flow_transactions(path, *, expected_sha256=SOURCE_SHA, expected_bytes=SOURCE_BYTES):
    """Load positional IBM rows while preserving historical receiving fields."""
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    actual_sha = digest.hexdigest()
    actual_bytes = path.stat().st_size
    if actual_sha != expected_sha256 or actual_bytes != expected_bytes:
        raise ValueError("Actual sender-flow source bytes/hash mismatch")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if next(csv.reader(stream), None) != list(CSV_HEADER):
            raise ValueError("Expected exact positional IBM 11-column header")
    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, skip_blank_lines=False, encoding="utf-8-sig")
    except pd.errors.ParserError as exc:
        raise ValueError("Invalid CSV row width or quoting") from exc
    if len(frame.columns) != 11 or not isinstance(frame.index, pd.RangeIndex):
        raise ValueError("CSV rows must have exactly 11 positional fields")
    frame.columns = COLUMNS
    if frame.isna().any().any() or (frame == "").any().any():
        raise ValueError("All IBM fields must be present")
    if not frame["timestamp"].str.fullmatch(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}").all():
        raise ValueError("Timestamp must be YYYY/MM/DD HH:mm")
    try:
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], format="%Y/%m/%d %H:%M", errors="raise")
    except ValueError as exc:
        raise ValueError("Invalid calendar timestamp") from exc
    for name in ("amount_paid", "amount_received"):
        if not frame[name].str.fullmatch(r"\d+(?:\.\d+)?").all():
            raise ValueError("Amounts must be finite nonnegative decimal values")
        frame[name] = pd.to_numeric(frame[name], errors="raise").astype("float64")
        if not np.isfinite(frame[name]).all():
            raise ValueError("Amounts must be finite")
    if not frame["label"].isin(["0", "1"]).all():
        raise ValueError("Label must be literal 0 or 1")
    frame["label"] = frame["label"].astype("int8")
    frame.insert(0, "row_index", np.arange(len(frame), dtype=np.int64))
    result = frame.loc[frame["timestamp"].between(PRIMARY_START, PRIMARY_END, inclusive="left")].reset_index(drop=True)
    result.attrs = {
        "source_sha256": actual_sha,
        "source_bytes": actual_bytes,
        "source_version": 8,
        "source_schema": list(CSV_HEADER),
        "primary_window": ["2022-09-01", "2022-09-11"],
    }
    return result


def _keys(groups, minutes):
    result = np.empty(len(groups), dtype=[("group", "int64"), ("minute", "int64")])
    result["group"], result["minute"] = groups, minutes
    return result


def _receipt_windows(groups, minutes, query_groups, query_minutes):
    order = np.lexsort((minutes, groups))
    sorted_groups, sorted_minutes = groups[order], minutes[order]
    keys = _keys(sorted_groups, sorted_minutes)
    upper = np.searchsorted(keys, _keys(query_groups, query_minutes), side="left")
    counts = {
        window: upper - np.searchsorted(keys, _keys(query_groups, query_minutes - window), side="left")
        for window in (60, 1440)
    }
    known = np.zeros(len(query_groups), dtype=bool)
    gaps = np.zeros(len(query_groups), dtype=float)
    if len(groups):
        previous = np.maximum(upper - 1, 0)
        known = (upper > 0) & (sorted_groups[previous] == query_groups)
        gaps[known] = np.minimum(query_minutes[known] - sorted_minutes[previous[known]], 1440)
    return counts, known, gaps


def _unique_sources(groups, sources, minutes, query_groups, query_minutes, window):
    """Count active source intervals; integer-minute ties enter at t+1 only."""
    if not len(groups):
        return np.zeros(len(query_groups), dtype=np.int64)
    order = np.lexsort((minutes, sources, groups))
    group, source, minute = groups[order], sources[order], minutes[order]
    next_minute = np.full(len(minute), np.iinfo(np.int64).max - 1, dtype=np.int64)
    same_pair = (group[:-1] == group[1:]) & (source[:-1] == source[1:])
    next_minute[:-1] = np.where(same_pair, minute[1:], next_minute[:-1])
    # Successive pair intervals partition (t,t+W], so repeated sources never double count.
    starts, ends = minute + 1, np.minimum(minute + window + 1, next_minute + 1)
    event_groups = np.concatenate([group, group])
    event_minutes = np.concatenate([starts, ends])
    deltas = np.concatenate([np.ones(len(group), dtype=np.int64), -np.ones(len(group), dtype=np.int64)])
    order = np.lexsort((event_minutes, event_groups))
    event_groups, event_minutes = event_groups[order], event_minutes[order]
    # Every full group has balanced start/end events; its cumulative total finishes at zero.
    cumulative = np.cumsum(deltas[order], dtype=np.int64)
    at = np.searchsorted(_keys(event_groups, event_minutes), _keys(query_groups, query_minutes), side="right") - 1
    valid = (at >= 0) & (event_groups[np.maximum(at, 0)] == query_groups)
    result = np.zeros(len(query_groups), dtype=np.int64)
    result[valid] = cumulative[at[valid]]
    return result


def _add_exact(partials, value):
    """Maintain a short nonoverlapping expansion during rolling add/remove."""
    index = 0
    for other in partials:
        if abs(value) < abs(other):
            value, other = other, value
        high = value + other
        if not math.isfinite(high):
            raise ValueError("Incoming received sum overflow")
        low = other - (high - value)
        if low:
            partials[index] = low
            index += 1
        value = high
    partials[index:] = [value]


def _amount_window(groups, minutes, amounts, query_groups, query_minutes):
    """Slide each matching-currency group once; avoid cancelling an expired huge sum."""
    order = np.lexsort((amounts, minutes, groups))
    group, minute, amount = groups[order], minutes[order], amounts[order]
    keys = _keys(group, minute)
    lower = np.searchsorted(keys, _keys(query_groups, query_minutes - 1440), side="left")
    upper = np.searchsorted(keys, _keys(query_groups, query_minutes), side="left")
    sums = np.zeros(len(query_groups), dtype=float)
    last_group, previous_lower, previous_upper, partials = -1, 0, 0, []
    for query in np.lexsort((query_minutes, query_groups)):
        left, right = int(lower[query]), int(upper[query])
        if query_groups[query] != last_group or left >= previous_upper:
            partials = []
            start = left
        else:
            for value in amount[previous_lower:left]:
                _add_exact(partials, -float(value))
            start = previous_upper
        for value in amount[start:right]:
            _add_exact(partials, float(value))
        sums[query] = math.fsum(partials)
        last_group, previous_lower, previous_upper = query_groups[query], left, right
    return sums, upper - lower


def project_sender_flow(frame):
    """Project sender16 plus the amount and temporal incoming-history blocks."""
    if not frame.columns.is_unique or not {"amount_received", "receiving_currency"}.issubset(frame.columns):
        raise ValueError("Missing or duplicate historical receipt columns")
    received = frame["amount_received"]
    if (
        not pd.api.types.is_numeric_dtype(received)
        or pd.api.types.is_bool_dtype(received)
        or not np.isfinite(received).all()
        or (received < 0).any()
    ):
        raise ValueError("Received amounts must be finite nonnegative numeric values")
    currency = frame["receiving_currency"]
    if not pd.api.types.is_string_dtype(currency) or currency.isna().any() or currency.eq("").any():
        raise ValueError("Received currency must be present")
    base_columns = [
        "row_index",
        "timestamp",
        "from_bank",
        "from_account",
        "to_bank",
        "to_account",
        "amount_paid",
        "payment_currency",
        "payment_format",
    ]
    if not set(base_columns).issubset(frame.columns):
        raise ValueError("Missing canonical instruction columns")
    result = project_features(frame.loc[:, base_columns], "sender")
    data = frame.loc[frame["timestamp"].between(PRIMARY_START, PRIMARY_END, inclusive="left")]
    selected = data["payment_format"].isin(["ACH", "Wire"]).to_numpy()
    np.testing.assert_array_equal(result["row_index"].to_numpy(), data.loc[selected, "row_index"].to_numpy())
    source_keys = pd.MultiIndex.from_frame(data[["from_bank", "from_account"]])
    receipt_keys = pd.MultiIndex.from_frame(data[["to_bank", "to_account"]])
    codes, _ = pd.factorize(source_keys.append(receipt_keys), sort=False)
    source, recipient = codes[: len(data)], codes[len(data) :]
    receipt = source != recipient
    minute = data["timestamp"].to_numpy(dtype="datetime64[m]").astype("int64")
    query_groups, query_minutes = source[selected], minute[selected]
    counts, known, gaps = _receipt_windows(recipient[receipt], minute[receipt], query_groups, query_minutes)
    currencies, unique_currency = pd.factorize(
        pd.concat([data["receiving_currency"], data["payment_currency"]], ignore_index=True), sort=False
    )
    amount_groups = recipient * len(unique_currency) + currencies[: len(data)]
    query_amount_groups = source[selected] * len(unique_currency) + currencies[len(data) :][selected]
    sums, matched_count = _amount_window(
        amount_groups[receipt],
        minute[receipt],
        data["amount_received"].to_numpy()[receipt],
        query_amount_groups,
        query_minutes,
    )
    ratio = np.zeros(len(result), dtype=float)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        np.divide(data["amount_paid"].to_numpy()[selected], sums, out=ratio, where=sums > 0)
    result[AMOUNT_FEATURES[0]], result[AMOUNT_FEATURES[1]] = np.log1p(sums), np.log1p(ratio)
    result[AMOUNT_FEATURES[2]] = (matched_count == 0).astype(float)
    result[AMOUNT_FEATURES[3]] = ((matched_count > 0) & (sums == 0)).astype(float)
    for index, window in enumerate((60, 1440)):
        result[TEMPORAL_FEATURES[index]] = np.log1p(counts[window])
        distinct = _unique_sources(
            recipient[receipt], source[receipt], minute[receipt], query_groups, query_minutes, window
        )
        result[TEMPORAL_FEATURES[2 + index]] = np.log1p(distinct)
    result[TEMPORAL_FEATURES[4]], result[TEMPORAL_FEATURES[5]] = np.log1p(gaps), (~known).astype(float)
    elapsed = query_minutes - int(PRIMARY_START.to_datetime64().astype("datetime64[m]").astype("int64"))
    for index, window in enumerate((60, 1440)):
        result[TEMPORAL_FEATURES[6 + index]] = (elapsed >= window).astype(float)
    result.attrs = {
        **frame.attrs,
        "schema": SCHEMA,
        "view": "temporal",
        "feature_names": flow_feature_names(),
        "categorical_names": ("payment_currency", "payment_format"),
        "base_view": "sender",
        "cutoff": "strictly earlier minute; [t-W,t); ties unordered; primary only",
        "incoming": "own sender composite bank/account; all formats/currencies for count; self loops excluded",
        "amount": "historical received currency matches current paid currency; no FX; sum is not balance or funds provenance",
        "sentinel": "ratio0 for sum0; A missing=no matching-window receipts; A zero=observed matching receipts total0",
        "temporal_missing": "no any strict-prior primary receipt; clipped recency1440; zero window counts can coexist with known history",
        "completeness": "60/1440 minutes elapsed since fixed primary start; not proof of complete banking records",
        "availability": "offline timestamp-ledger approximation; observedAt/settlementAsOf unknown; native online availability unproved",
    }
    return select_sender_flow(result)


def select_sender_flow(projected, view="temporal"):
    """Select amount20 or temporal28 without recomputing incoming history."""
    names = flow_feature_names(view)
    if projected.attrs.get("schema") != SCHEMA or not set(["row_index", *names]).issubset(projected.columns):
        raise ValueError("Not a compatible sender-flow projection")
    result = projected.loc[:, ["row_index", *names]].copy()
    numeric = [name for name in names if name not in {"payment_currency", "payment_format"}]
    if not np.isfinite(result[numeric].to_numpy(dtype=float)).all():
        raise ValueError("Nonfinite sender-flow features")
    result.attrs = {**projected.attrs, "view": view, "feature_names": names}
    return result
