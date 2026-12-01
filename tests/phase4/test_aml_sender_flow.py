"""Literal receipt histories exercise causal flow without dataset/model calls."""

import hashlib
import math

import pandas as pd
import pytest

from scripts.phase4.aml_prefix import feature_names, project_features
from scripts.phase4.aml_sender_flow import (
    AMOUNT_FEATURES,
    flow_feature_names,
    load_flow_transactions,
    project_sender_flow,
    select_sender_flow,
)


def row(
    index,
    minute,
    sender="X",
    receiver="S",
    *,
    bank="2",
    to_bank="1",
    received=100.0,
    received_currency="USD",
    paid=9.0,
    currency="EUR",
    fmt="Cash",
    label=0,
):
    return {
        "row_index": index,
        "timestamp": pd.Timestamp("2022-09-01") + pd.Timedelta(minutes=minute),
        "from_bank": bank,
        "from_account": sender,
        "to_bank": to_bank,
        "to_account": receiver,
        "amount_received": received,
        "receiving_currency": received_currency,
        "amount_paid": paid,
        "payment_currency": currency,
        "payment_format": fmt,
        "label": label,
    }


def candidate(index, minute, **kwargs):
    return row(index, minute, "S", "R", bank="1", to_bank="3", paid=50.0, currency="USD", fmt="ACH", **kwargs)


def incoming_values(frame, row_id):
    projected = project_sender_flow(pd.DataFrame(frame))
    return projected.set_index("row_index").loc[row_id]


def test_historical_received_amount_and_currency_control_the_amount_block():
    values = incoming_values([row(0, 0, received=100.0, paid=999.0), candidate(1, 30, received=1e200)], 1)
    assert values["sender_received_sum_1440_log1p"] == math.log1p(100)
    assert values["amount_to_sender_received_sum_1440_log1p"] == math.log1p(0.5)
    assert values["sender_received_currency_history_missing"] == 0
    assert values["sender_received_sum_zero"] == 0
    assert values["sender_in_count_60_log1p"] == math.log1p(1)
    assert values["sender_last_in_minutes_1440_log1p"] == math.log1p(30)


def test_windows_include_lower_boundary_exclude_current_minute_and_future():
    frame = [
        row(0, 0, received=11),
        row(1, 1, sender="Y", received=13),
        row(2, 1381, sender="Z", received=17),
        row(3, 1441, sender="W", received=1e200),
        row(4, 1442, sender="V", received=1e200),
        candidate(5, 1441),
    ]
    values = incoming_values(frame, 5)
    assert values["sender_received_sum_1440_log1p"] == math.log1p(30)
    assert values["sender_in_count_1440_log1p"] == math.log1p(2)
    assert values["sender_in_count_60_log1p"] == math.log1p(1)
    assert values["sender_in_unique_sources_1440_log1p"] == math.log1p(2)
    assert values["sender_last_in_minutes_1440_log1p"] == math.log1p(60)
    assert values["sender_in_window_60_complete"] == values["sender_in_window_1440_complete"] == 1


def test_self_loop_and_equal_account_string_at_another_bank_are_not_incoming():
    frame = [
        row(0, 0, "S", "S", bank="1", received=10000),
        row(1, 0, "X", "S", to_bank="9", received=10000),
        candidate(2, 30),
    ]
    values = incoming_values(frame, 2)
    assert values["sender_received_sum_1440_log1p"] == 0
    assert values["sender_received_currency_history_missing"] == 1
    assert values["sender_in_history_missing"] == 1
    assert values["sender_in_count_1440_log1p"] == 0
    assert values["sender_out_count_log1p"] == math.log1p(1)


def test_cross_bank_receipt_counts_but_currency_is_not_converted_and_zero_is_observed():
    frame = [
        row(0, 0, received=0),
        row(1, 1, sender="Y", received=100, received_currency="EUR"),
        candidate(2, 30),
        row(3, 30, "S", "R", bank="1", to_bank="3", paid=50, currency="GBP", fmt="Wire"),
    ]
    usd, gbp = incoming_values(frame, 2), incoming_values(frame, 3)
    assert usd["sender_received_currency_history_missing"] == 0
    assert usd["sender_received_sum_zero"] == 1
    assert usd["amount_to_sender_received_sum_1440_log1p"] == 0
    assert gbp["sender_received_currency_history_missing"] == 1
    assert gbp["sender_received_sum_zero"] == 0
    assert usd["sender_in_count_1440_log1p"] == gbp["sender_in_count_1440_log1p"] == math.log1p(2)
    assert usd["sender_in_history_missing"] == gbp["sender_in_history_missing"] == 0


def test_cold_window_is_distinct_from_missing_history_and_expired_receipt():
    cold = incoming_values([candidate(0, 30)], 0)
    complete = incoming_values([candidate(0, 1440)], 0)
    expired = incoming_values([row(0, 0), candidate(1, 1441)], 1)
    assert cold["sender_in_history_missing"] == complete["sender_in_history_missing"] == 1
    assert cold["sender_in_window_60_complete"] == cold["sender_in_window_1440_complete"] == 0
    assert complete["sender_in_window_60_complete"] == complete["sender_in_window_1440_complete"] == 1
    assert expired["sender_in_history_missing"] == 0
    assert expired["sender_in_count_1440_log1p"] == 0
    assert expired["sender_last_in_minutes_1440_log1p"] == math.log1p(1440)
    assert expired["sender_received_currency_history_missing"] == 1
    assert expired["sender_received_sum_zero"] == 0


def test_equal_amount_control_still_exposes_recency_and_distinct_sources():
    one_source = pd.DataFrame([row(0, 1490, received=40), row(1, 1495, received=60), candidate(2, 1500)])
    two_sources = pd.DataFrame([row(0, 1455, received=40), row(1, 1470, sender="Y", received=60), candidate(2, 1500)])
    a, b = project_sender_flow(one_source), project_sender_flow(two_sources)
    pd.testing.assert_frame_equal(select_sender_flow(a, "amount"), select_sender_flow(b, "amount"))
    assert a.loc[0, "sender_in_unique_sources_60_log1p"] == math.log1p(1)
    assert b.loc[0, "sender_in_unique_sources_60_log1p"] == math.log1p(2)
    assert a.loc[0, "sender_last_in_minutes_1440_log1p"] == math.log1p(5)
    assert b.loc[0, "sender_last_in_minutes_1440_log1p"] == math.log1p(30)


def test_unsorted_tie_permutations_and_labels_preserve_values_by_raw_row_id():
    original = pd.DataFrame(
        [
            row(0, 0, received=40),
            row(1, 0, sender="Y", received=60),
            candidate(2, 0),
            candidate(3, 1),
            row(4, 2, received=1e200),
        ]
    )
    changed = original.iloc[[4, 1, 3, 2, 0]].copy()
    changed["label"] = 1 - changed["label"]
    left = project_sender_flow(original).set_index("row_index").sort_index()
    right = project_sender_flow(changed).set_index("row_index").sort_index()
    pd.testing.assert_frame_equal(left, right)
    assert left.loc[2, "sender_received_sum_1440_log1p"] == 0
    assert left.loc[3, "sender_received_sum_1440_log1p"] == math.log1p(100)


def test_id_tokens_are_keys_only_and_original_sender16_is_unchanged():
    frame = pd.DataFrame([row(0, 0), candidate(1, 30)])
    renamed = frame.copy()
    for name in ["from_account", "to_account", "from_bank", "to_bank"]:
        renamed[name] = renamed[name].map(lambda value: "token-" + value)
    original, changed = project_sender_flow(frame), project_sender_flow(renamed)
    pd.testing.assert_frame_equal(original, changed)
    pd.testing.assert_frame_equal(
        original.loc[:, ["row_index", *feature_names("sender")]], project_features(frame, "sender")
    )
    assert list(select_sender_flow(original, "amount").columns) == [
        "row_index",
        *feature_names("sender"),
        *AMOUNT_FEATURES,
    ]
    assert len(flow_feature_names("amount")) == 20
    assert len(flow_feature_names("temporal")) == 28


def test_positional_duplicate_account_loader_retains_receipt_fields_and_source_hash(tmp_path):
    raw = b"Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering\n2022/09/01 00:00,2,X,1,S,100.00,USD,999.00,EUR,Cash,0\n2022/09/01 00:30,1,S,3,R,49.00,USD,50.00,USD,ACH,1\n"
    path = tmp_path / "literal.csv"
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    frame = load_flow_transactions(path, expected_sha256=digest, expected_bytes=len(raw))
    assert frame["from_account"].tolist() == ["X", "S"]
    assert frame["to_account"].tolist() == ["S", "R"]
    assert frame["amount_received"].tolist() == [100.0, 49.0]
    assert frame["receiving_currency"].tolist() == ["USD", "USD"]
    assert frame.attrs["source_sha256"] == digest
    assert frame.attrs["source_bytes"] == len(raw)


def test_current_receiving_outcome_future_rows_and_absent_truth_do_not_change_past_features():
    frame = pd.DataFrame([row(0, 0), candidate(1, 30)])
    frame.attrs = {"source_sha256": "a" * 64, "source_bytes": 123}
    expected = project_sender_flow(frame)
    without_truth = project_sender_flow(frame.drop(columns=["label"]))
    pd.testing.assert_frame_equal(expected, without_truth)
    assert without_truth.attrs["source_sha256"] == "a" * 64
    changed = frame.copy()
    changed.loc[1, "amount_received"] = 1e200
    changed.loc[1, "receiving_currency"] = "new-outcome-currency"
    changed = pd.concat(
        [changed, pd.DataFrame([row(2, 31, received=1e200, received_currency="USD")])], ignore_index=True
    )
    actual = project_sender_flow(changed)
    pd.testing.assert_frame_equal(expected, actual)


def test_expired_huge_receipt_does_not_erase_small_remaining_receipt():
    frame = pd.DataFrame(
        [row(0, 0, received=1e200), row(1, 1, sender="Y", received=3), candidate(2, 1440), candidate(3, 1441)]
    )
    values = project_sender_flow(frame).set_index("row_index")
    assert values.loc[3, "sender_received_sum_1440_log1p"] == math.log1p(3)
    assert values.loc[3, "amount_to_sender_received_sum_1440_log1p"] == math.log1p(50 / 3)


def test_repeated_sources_are_unique_once_until_lower_boundary_expires():
    frame = pd.DataFrame(
        [
            row(0, 0, "X"),
            row(1, 10, "X"),
            row(2, 10, "X", bank="7"),
            candidate(3, 60),
            candidate(4, 70),
            candidate(5, 71),
        ]
    )
    values = project_sender_flow(frame).set_index("row_index")
    assert values.loc[3, "sender_in_count_60_log1p"] == math.log1p(3)
    assert values.loc[3, "sender_in_unique_sources_60_log1p"] == math.log1p(2)
    assert values.loc[4, "sender_in_count_60_log1p"] == math.log1p(2)
    assert values.loc[4, "sender_in_unique_sources_60_log1p"] == math.log1p(2)
    assert values.loc[5, "sender_in_count_60_log1p"] == values.loc[5, "sender_in_unique_sources_60_log1p"] == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount_received", float("nan")),
        ("amount_received", -1.0),
        ("amount_received", True),
        ("receiving_currency", ""),
    ],
)
def test_invalid_receiving_observations_are_not_zero_history(field, value):
    frame = pd.DataFrame([row(0, 0), candidate(1, 30)])
    if isinstance(value, bool):
        frame[field] = True
    else:
        frame.loc[0, field] = value
    with pytest.raises(ValueError):
        project_sender_flow(frame)


def test_source_hash_mismatch_is_rejected_before_csv_parsing(tmp_path):
    path = tmp_path / "unknown.csv"
    path.write_bytes(b"not a known source")
    with pytest.raises(ValueError, match="source"):
        load_flow_transactions(path, expected_sha256="0" * 64, expected_bytes=18)


def test_empty_target_retains_schema_and_attrs_without_fit_or_fake_rows():
    frame = pd.DataFrame([row(0, 0)])
    frame.attrs = {"source_sha256": "a" * 64}
    result = project_sender_flow(frame)
    assert result.empty
    assert list(result.columns) == ["row_index", *flow_feature_names("temporal")]
    assert result.attrs["source_sha256"] == "a" * 64
    assert select_sender_flow(result, "amount").attrs["view"] == "amount"
