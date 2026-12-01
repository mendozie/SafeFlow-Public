"""IBM AML v8 projection; public instructions, strictly earlier primary minutes.

Global means ideal all-bank visibility. Bank-local conservatively sees only
instructions originating at the current sender's bank, not all bank receipts.
Amounts in history are paid amounts, not settlement/receiving amounts. Label is
retained only by the loader; no projection accesses it. Category strings require
caller-owned train-only encoding. row_index is the zero-based CSV record index
before primary filtering, not an absolute date or a model feature.
"""

import csv

import numpy as np
import pandas as pd

CSV_HEADER = (
    "Timestamp",
    "From Bank",
    "Account",
    "To Bank",
    "Account",
    "Amount Received",
    "Receiving Currency",
    "Amount Paid",
    "Payment Currency",
    "Payment Format",
    "Is Laundering",
)
COLUMNS = (
    "timestamp",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_received",
    "receiving_currency",
    "amount_paid",
    "payment_currency",
    "payment_format",
    "label",
)
BASE_FEATURES = (
    "amount_paid_log1p",
    "payment_currency",
    "payment_format",
    "hour_sin",
    "hour_cos",
    "same_bank",
    "self_payment",
)
SENDER_FEATURES = (
    "sender_out_count_log1p",
    "sender_unique_receivers_log1p",
    "sender_last_out_minutes_log1p",
    "sender_history_missing",
    "sender_receiver_count_log1p",
    "sender_mean_paid_log1p",
    "amount_to_sender_mean_log1p",
    "sender_currency_history_missing",
    "sender_mean_zero",
)
RECEIVER_FEATURES = (
    "receiver_in_count_log1p",
    "receiver_unique_senders_log1p",
    "receiver_last_in_minutes_log1p",
    "receiver_in_history_missing",
    "recipient_out_known",
    "receiver_out_count_log1p",
    "receiver_unique_receivers_log1p",
    "receiver_mean_paid_log1p",
    "amount_to_receiver_mean_log1p",
    "receiver_currency_history_missing",
    "receiver_mean_zero",
)


def feature_names(view="payment"):
    """Ordered feature columns; excludes labels, identities and provenance."""
    if view not in {"payment", "sender", "global", "bank_local"}:
        raise ValueError("unknown view")
    return (
        BASE_FEATURES
        + (SENDER_FEATURES if view != "payment" else ())
        + (RECEIVER_FEATURES if view in {"global", "bank_local"} else ())
    )


def select_features(projected, view):
    """Reuse a receiver projection for its sender/payment baseline without work."""
    names = feature_names(view)
    if not set(names).issubset(projected.columns):
        raise ValueError("projection does not contain requested view")
    original = projected.attrs.get("view")
    if view in {"global", "bank_local"} and original != view:
        raise ValueError("receiver visibility cannot be changed by selecting columns")
    result = projected.loc[:, ["row_index", *names]].copy()
    numeric_names = [name for name in names if name not in {"payment_currency", "payment_format"}]
    if any(not np.isfinite(result[name].to_numpy()).all() for name in numeric_names):
        raise ValueError("nonfinite projected features")
    result.attrs = {
        "view": view,
        "feature_names": names,
        "categorical_names": ("payment_currency", "payment_format"),
        "cutoff": "timestamp strictly earlier than candidate minute; primary 01-09-2022 through 10-09-2022 only",
        "history": "all payment formats; paid amounts; composite bank/account identities only as keys",
        "means": "prior paid amounts in candidate payment_currency; ratios are current paid amount divided by prior mean",
        "time": "hour_sin/cos use minute-of-day; recency uses minutes since last visible strictly earlier instruction",
        "counts": "all visible instructions count; unique counterpart counts use composite bank/account keys; log1p",
        "receiver_visibility": "all banks ideal ledger"
        if view == "global"
        else (
            "outgoing from sender bank only; external recipient outgoing unknown" if view == "bank_local" else "none"
        ),
        "missing": "zero-valued placeholder plus missing/known flags; zero means separately flagged for amount ratios",
    }
    return result


def load_transactions(path):
    """Validate the positional 11-column CSV; return primary history and labels.

    Full source rows are validated before filtering. This does not verify a file
    hash: producer/registration owns source identity. No source is modified.
    """
    with open(path, encoding="utf-8-sig", newline="") as stream:
        header = next(csv.reader(stream), None)
    if header != list(CSV_HEADER):
        raise ValueError("expected exact positional IBM AML 11-column header")
    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, skip_blank_lines=False, encoding="utf-8-sig")
    except pd.errors.ParserError as exc:
        raise ValueError("invalid CSV row width or quoting") from exc
    if len(frame.columns) != 11 or not isinstance(frame.index, pd.RangeIndex):
        raise ValueError("CSV rows must have exactly 11 positional fields")
    frame.columns = COLUMNS
    if frame.isna().any().any() or (frame == "").any().any():
        raise ValueError("all 11 CSV fields must be present")
    if not frame["timestamp"].str.fullmatch(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}").all():
        raise ValueError("timestamp must be YYYY/MM/DD HH:mm")
    try:
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], format="%Y/%m/%d %H:%M", errors="raise")
    except ValueError as exc:
        raise ValueError("invalid calendar timestamp") from exc
    for name in ("amount_paid", "amount_received"):
        if not frame[name].str.fullmatch(r"\d+(?:\.\d+)?").all():
            raise ValueError("amounts must be finite nonnegative decimal values")
        frame[name] = pd.to_numeric(frame[name], errors="raise").astype("float64")
        if not np.isfinite(frame[name]).all():
            raise ValueError("amounts must be finite")
    if not frame["label"].isin(["0", "1"]).all():
        raise ValueError("label must be literal 0 or 1")
    frame["label"] = frame["label"].astype("int8")
    frame.insert(0, "row_index", np.arange(len(frame), dtype=np.int64))
    mask = frame["timestamp"].between(pd.Timestamp("2022-09-01"), pd.Timestamp("2022-09-11"), inclusive="left")
    return frame.loc[mask].drop(columns=["amount_received", "receiving_currency"]).reset_index(drop=True)


def _past_stats(history, keys, query, counterpart=None, amounts=False):
    """Aggregate minutes, then shift cumulative totals by an entire minute."""
    join_keys = [*keys, "timestamp"]
    groups = history.groupby(join_keys, sort=False, observed=True)
    buckets = groups.size().rename("n").to_frame()
    if amounts:
        buckets["paid"] = groups["paid"].sum()
    if counterpart is not None:
        first = history.drop_duplicates([*keys, counterpart])
        buckets["unique"] = (
            first.groupby(join_keys, sort=False, observed=True).size().reindex(buckets.index, fill_value=0)
        )
    buckets = buckets.reset_index()
    # Query-only minutes must be included, e.g. a recipient not sending now.
    union = pd.concat([buckets[join_keys], query[join_keys]]).drop_duplicates()
    union = union.merge(buckets, on=join_keys, how="left", validate="one_to_one").sort_values(
        "timestamp", kind="stable"
    )
    accumulators = ["n", *(["paid"] if amounts else []), *(["unique"] if counterpart is not None else [])]
    union[accumulators] = union[accumulators].fillna(0)
    grouped = union.groupby(keys, sort=False, observed=True)
    past_names = []
    for column in accumulators:
        past = "past_" + column
        # Shift, never cumsum-current: a huge current amount can otherwise
        # cancel a small past total and contaminate the strict-prefix value.
        union[past] = grouped[column].cumsum()
        union[past] = union.groupby(keys, sort=False, observed=True)[past].shift().fillna(0)
        past_names.append(past)
    union["seen"] = union["timestamp"].where(union["n"] > 0)
    union["seen"] = union.groupby(keys, sort=False, observed=True)["seen"].ffill()
    union["last"] = union.groupby(keys, sort=False, observed=True)["seen"].shift()
    lookup = query[join_keys].merge(
        union[[*join_keys, *past_names, "last"]], on=join_keys, how="left", validate="many_to_one"
    )
    lookup["gap"] = (lookup["timestamp"] - lookup["last"]).dt.total_seconds().div(60).fillna(0)
    return lookup


def _validate_frame(frame):
    required = {
        "row_index",
        "timestamp",
        "from_bank",
        "from_account",
        "to_bank",
        "to_account",
        "amount_paid",
        "payment_currency",
        "payment_format",
    }
    if not frame.columns.is_unique or not required.issubset(frame.columns):
        raise ValueError("missing or duplicated canonical columns")
    row_ids = frame["row_index"]
    if (
        not pd.api.types.is_integer_dtype(row_ids)
        or row_ids.isna().any()
        or (row_ids < 0).any()
        or not row_ids.is_unique
    ):
        raise ValueError("row_index must contain distinct nonnegative integers")
    time = frame["timestamp"]
    if not pd.api.types.is_datetime64_dtype(time) or time.isna().any() or not time.eq(time.dt.floor("min")).all():
        raise ValueError("timestamp must be naive datetime at minute precision")
    amounts = frame["amount_paid"]
    if not pd.api.types.is_numeric_dtype(amounts) or pd.api.types.is_bool_dtype(amounts):
        raise ValueError("amount_paid must be numeric")
    if not np.isfinite(amounts.to_numpy()).all() or (amounts < 0).any():
        raise ValueError("amount_paid must be finite nonnegative")
    for name in ("from_bank", "from_account", "to_bank", "to_account", "payment_currency", "payment_format"):
        values = frame[name]
        if not pd.api.types.is_string_dtype(values) or values.isna().any() or values.eq("").any():
            raise ValueError("identity and category fields must be nonempty strings")


def project_features(frame, view="payment"):
    """Return ACH/Wire rows; row_index is provenance, never a feature."""
    feature_names(view)
    _validate_frame(frame)
    mask = frame["timestamp"].between(pd.Timestamp("2022-09-01"), pd.Timestamp("2022-09-11"), inclusive="left")
    data = frame.loc[mask].reset_index(drop=True)
    selected = data["payment_format"].isin(["ACH", "Wire"])
    result = data.loc[selected, ["row_index", "payment_currency", "payment_format"]].reset_index(drop=True).copy()
    paid = data.loc[selected, "amount_paid"].to_numpy()
    result["amount_paid_log1p"] = np.log1p(paid)
    times = data.loc[selected, "timestamp"].dt
    angle = (times.hour.to_numpy() * 60 + times.minute.to_numpy()) * (2 * np.pi / 1440)
    result["hour_sin"], result["hour_cos"] = np.sin(angle), np.cos(angle)
    result["same_bank"] = (
        data.loc[selected, "from_bank"].to_numpy() == data.loc[selected, "to_bank"].to_numpy()
    ).astype(float)
    result["self_payment"] = (
        result["same_bank"].to_numpy().astype(bool)
        & (data.loc[selected, "from_account"].to_numpy() == data.loc[selected, "to_account"].to_numpy())
    ).astype(float)
    if view == "payment" or len(result) == 0:
        for name in feature_names(view):
            if name not in result:
                result[name] = np.zeros(0)
        return select_features(result, view) if view in {"payment", "sender"} else _tag_and_select(result, view)
    source = pd.MultiIndex.from_frame(data[["from_bank", "from_account"]])
    target = pd.MultiIndex.from_frame(data[["to_bank", "to_account"]])
    codes, _ = pd.factorize(source.append(target), sort=False)
    n = len(data)
    history = pd.DataFrame(
        {
            "source": codes[:n],
            "target": codes[n:],
            "bank": data["from_bank"],
            "timestamp": data["timestamp"],
            "currency": data["payment_currency"],
            "paid": data["amount_paid"],
        }
    )
    query = history.loc[selected].reset_index(drop=True)
    # Deterministic within-minute amount summation, independent of CSV order.
    # Do not use labels, row IDs, or future graph structure to break ties.
    history = history.sort_values(["timestamp", "paid"], kind="stable")
    if view != "payment":
        sender = _past_stats(history, ["source"], query, counterpart="target")
        result["sender_out_count_log1p"] = np.log1p(sender["past_n"].to_numpy())
        result["sender_unique_receivers_log1p"] = np.log1p(sender["past_unique"].to_numpy())
        result["sender_last_out_minutes_log1p"] = np.log1p(sender["gap"].to_numpy())
        result["sender_history_missing"] = (sender["past_n"].to_numpy() == 0).astype(float)
        pair = _past_stats(history, ["source", "target"], query)
        result["sender_receiver_count_log1p"] = np.log1p(pair["past_n"].to_numpy())
        means = [("sender", ["source", "currency"])]
        if view != "sender":
            incoming_keys = ["bank", "target"] if view == "bank_local" else ["target"]
            incoming = _past_stats(history, incoming_keys, query, counterpart="source")
            result["receiver_in_count_log1p"] = np.log1p(incoming["past_n"].to_numpy())
            result["receiver_unique_senders_log1p"] = np.log1p(incoming["past_unique"].to_numpy())
            result["receiver_last_in_minutes_log1p"] = np.log1p(incoming["gap"].to_numpy())
            result["receiver_in_history_missing"] = (incoming["past_n"].to_numpy() == 0).astype(float)
            outgoing_query = query.rename(columns={"source": "unused", "target": "source"})
            outgoing = _past_stats(history, ["source"], outgoing_query, counterpart="target")
            known = data.loc[selected, "from_bank"].to_numpy() == data.loc[selected, "to_bank"].to_numpy()
            if view == "global":
                known = np.ones(len(query), dtype=bool)
            result["recipient_out_known"] = known.astype(np.float64)
            result["receiver_out_count_log1p"] = np.log1p(np.where(known, outgoing["past_n"].to_numpy(), 0))
            result["receiver_unique_receivers_log1p"] = np.log1p(np.where(known, outgoing["past_unique"].to_numpy(), 0))
            means.append(("receiver", [*incoming_keys, "currency"]))
        for name, keys in means:
            stats = _past_stats(history, keys, query, amounts=True)
            counts = stats["past_n"].to_numpy()
            mean = np.divide(stats["past_paid"].to_numpy(), counts, out=np.zeros(len(query)), where=counts > 0)
            result[name + "_mean_paid_log1p"] = np.log1p(mean)
            ratio = np.divide(
                data.loc[selected, "amount_paid"].to_numpy(), mean, out=np.zeros(len(query)), where=mean > 0
            )
            result["amount_to_" + name + "_mean_log1p"] = np.log1p(ratio)
            result[name + "_currency_history_missing"] = (counts == 0).astype(float)
            result[name + "_mean_zero"] = ((counts > 0) & (mean == 0)).astype(float)
    return _tag_and_select(result, view)


def _tag_and_select(result, view):
    result.attrs["view"] = view
    return select_features(result, view)
