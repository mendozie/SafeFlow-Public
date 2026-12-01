import math

import numpy as np
import pandas as pd
import pytest

from scripts.phase4.aml_prefix import feature_names, load_transactions, project_features, select_features


def transactions():
    # Different banks deliberately reuse literal account strings.
    rows = [
        (0, "2022-09-01 09:00", "A", "1", "B", "r", 10.0, "USD", "Cheque", 0),
        (1, "2022-09-01 09:01", "X", "1", "B", "r", 30.0, "USD", "ACH", 1),
        (2, "2022-09-01 09:02", "B", "r", "B", "z", 20.0, "USD", "ACH", 0),
        (3, "2022-09-01 09:03", "A", "1", "B", "r", 50.0, "USD", "Wire", 1),
        (4, "2022-09-01 09:03", "A", "1", "B", "r", 70.0, "USD", "ACH", 0),
    ]
    frame = pd.DataFrame(
        rows,
        columns=[
            "row_index",
            "timestamp",
            "from_bank",
            "from_account",
            "to_bank",
            "to_account",
            "amount_paid",
            "payment_currency",
            "payment_format",
            "label",
        ],
    )
    frame["timestamp"] = pd.to_datetime(frame["timestamp"])
    return frame


def row(frame, index):
    return frame.set_index("row_index").loc[index]


def test_strict_minute_and_local_bank_visibility():
    source = transactions()
    global_row = row(project_features(source, "global"), 3)
    local_row = row(project_features(source, "bank_local"), 3)
    assert global_row["sender_out_count_log1p"] == pytest.approx(math.log(2))
    assert global_row["receiver_in_count_log1p"] == pytest.approx(math.log(3))
    assert global_row["receiver_out_count_log1p"] == pytest.approx(math.log(2))
    assert local_row["receiver_in_count_log1p"] == pytest.approx(math.log(2))
    assert local_row["recipient_out_known"] == 0
    assert local_row["receiver_out_count_log1p"] == 0
    # Same minute siblings cannot observe each other.
    assert row(project_features(source, "global"), 4)["sender_out_count_log1p"] == global_row["sender_out_count_log1p"]


def test_literal_unique_recency_means_and_currency_isolation():
    source = transactions()
    extra = source.iloc[[0]].copy()
    extra.loc[:, "row_index"] = 5
    extra.loc[:, "timestamp"] = pd.Timestamp("2022-09-01 08:59")
    extra.loc[:, "from_bank"] = "A"
    extra.loc[:, "from_account"] = "2"
    extra.loc[:, "amount_paid"] = 1000.0
    extra.loc[:, "payment_currency"] = "EUR"
    source = pd.concat([source, extra], ignore_index=True)
    output = project_features(source, "global")
    actual = row(output, 3)
    assert actual["sender_unique_receivers_log1p"] == pytest.approx(math.log(2))
    assert actual["receiver_unique_senders_log1p"] == pytest.approx(math.log(4))
    assert actual["receiver_unique_receivers_log1p"] == pytest.approx(math.log(2))
    assert actual["sender_receiver_count_log1p"] == pytest.approx(math.log(2))
    assert actual["sender_last_out_minutes_log1p"] == pytest.approx(math.log(4))
    assert actual["receiver_last_in_minutes_log1p"] == pytest.approx(math.log(3))
    assert actual["sender_mean_paid_log1p"] == pytest.approx(math.log(11))
    assert actual["receiver_mean_paid_log1p"] == pytest.approx(math.log(21))
    assert actual["amount_to_sender_mean_log1p"] == pytest.approx(math.log(6))
    assert actual["amount_to_receiver_mean_log1p"] == pytest.approx(math.log(3.5))
    # Account "1" at X is not sender A/1; sender history includes Cheque.
    assert actual["sender_history_missing"] == 0
    assert row(output, 1)["sender_history_missing"] == 1


HEADER = "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering\n"


def test_positional_loader_preserves_ids_filters_primary_and_payment_base(tmp_path):
    path = tmp_path / "literal.csv"
    path.write_text(
        HEADER + "2022/09/01 09:00,001,0001,002,0001,99,EUR,10,USD,Cheque,1\n"
        "2022/09/01 09:03,001,0001,002,0001,888,GBP,50,USD,Wire,0\n"
        "2022/09/11 00:00,001,0001,002,0001,88,GBP,500,USD,Wire,1\n",
        encoding="utf-8",
    )
    frame = load_transactions(path)
    assert frame["row_index"].tolist() == [0, 1]
    assert frame.loc[0, "from_bank"] == "001"
    assert frame.loc[0, "from_account"] == "0001"
    assert frame.loc[0, "to_bank"] == "002"
    assert "amount_received" not in frame
    output = project_features(frame, "payment")
    actual = row(output, 1)
    assert actual["amount_paid_log1p"] == pytest.approx(math.log(51))
    assert actual["same_bank"] == 0
    assert actual["self_payment"] == 0  # equal account text, different bank
    assert output["row_index"].tolist() == [1]
    assert "label" not in output
    assert "row_index" not in output.attrs["feature_names"]


@pytest.mark.parametrize("view", ["payment", "sender", "global", "bank_local"])
def test_permutation_future_and_label_invariance(view):
    source = transactions()
    expected = project_features(source, view).sort_values("row_index").reset_index(drop=True)
    changed = source.sample(frac=1, random_state=5).copy()
    changed["label"] = 1 - changed["label"]
    future = source.iloc[[0]].copy()
    future.loc[:, "row_index"] = 19
    future.loc[:, "timestamp"] = pd.Timestamp("2022-09-09 23:59")
    future.loc[:, "amount_paid"] = 1e15
    future.loc[:, "payment_format"] = "Wire"
    changed = pd.concat([changed, future], ignore_index=True)
    actual = project_features(changed, view)
    actual = actual.loc[actual["row_index"].isin(expected["row_index"])].sort_values("row_index").reset_index(drop=True)
    pd.testing.assert_frame_equal(expected, actual)


def test_prefix_mean_does_not_lose_past_amount_to_current_cancellation():
    source = transactions()
    source.loc[source["row_index"] == 3, "amount_paid"] = 1e20
    actual = row(project_features(source, "global"), 3)
    assert actual["sender_mean_paid_log1p"] == pytest.approx(math.log(11))


def test_sender_baseline_is_exact_reusable_subset_and_receiver_scope_is_not_relabelled():
    source = transactions()
    local = project_features(source, "bank_local")
    sender = project_features(source, "sender")
    pd.testing.assert_frame_equal(sender, select_features(local, "sender"))
    assert tuple(sender.columns) == ("row_index", *feature_names("sender"))
    with pytest.raises(ValueError, match="visibility"):
        select_features(local, "global")


@pytest.mark.parametrize(
    "change, match",
    [
        ({"timestamp": pd.Timestamp("2022-09-01 09:00:01")}, "minute"),
        ({"amount_paid": -1.0}, "amount"),
        ({"amount_paid": float("inf")}, "amount"),
        ({"row_index": 1}, "row_index"),
    ],
)
def test_projection_rejects_invalid_canonical_input(change, match):
    source = transactions()
    for key, value in change.items():
        source.loc[0, key] = value
    with pytest.raises(ValueError, match=match):
        project_features(source, "payment")


@pytest.mark.parametrize(
    "record",
    [
        "2022/09/01 09:00,001,0001,002,0001,99,EUR,10,USD,Wire,0,EXTRA",
        "2022/09/01 09:00,001,0001,002,0001,99,EUR,10,USD,Wire",
        "2022/09/01 09:00,001,0001,002,0001,99,EUR,10,USD,Wire,2",
        "2022/09/01 09:00,001,0001,002,0001,99,EUR,-10,USD,Wire,0",
        "2022/09/01 09:00,001,0001,002,0001,NaN,EUR,10,USD,Wire,0",
        "2022/09/01 09:00:01,001,0001,002,0001,99,EUR,10,USD,Wire,0",
        "2022/09/31 09:00,001,0001,002,0001,99,EUR,10,USD,Wire,0",
        "2022/09/01 09:00,,0001,002,0001,99,EUR,10,USD,Wire,0",
    ],
)
def test_loader_rejects_width_missing_type_calendar_and_label_errors(tmp_path, record):
    path = tmp_path / "invalid.csv"
    path.write_text(HEADER + record + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_transactions(path)


def test_loader_rejects_changed_duplicate_header_and_validates_outside_primary(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_text(HEADER.replace("Account", "ReceiverAccount", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="header"):
        load_transactions(path)
    path.write_text(HEADER + "2022/09/11 09:00,001,0001,002,0001,99,EUR,10,USD,Wire,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="label"):
        load_transactions(path)


def test_missing_currency_zero_mean_internal_recipient_and_no_primary_history():
    source = transactions()
    source.loc[0, "timestamp"] = pd.Timestamp("2022-08-31 23:59")
    source.loc[1, "amount_paid"] = 0.0
    source.loc[3, "from_bank"] = "B"
    source.loc[3, "from_account"] = "r"
    source.loc[3, "to_bank"] = "B"
    source.loc[3, "to_account"] = "r"
    output = project_features(source, "bank_local")
    actual = row(output, 3)
    assert actual["same_bank"] == actual["self_payment"] == actual["recipient_out_known"] == 1
    assert actual["sender_out_count_log1p"] == pytest.approx(math.log(2))
    # Source X->B/r is not visible at bank B; known empty != foreign unknown.
    assert actual["receiver_in_history_missing"] == 1
    assert actual["receiver_currency_history_missing"] == 1
    assert actual["receiver_mean_zero"] == 0
    global_row = row(project_features(source, "global"), 3)
    assert global_row["receiver_currency_history_missing"] == 0
    assert global_row["receiver_mean_zero"] == 1
    assert global_row["amount_to_receiver_mean_log1p"] == 0
    euro = source.copy()
    euro.loc[3, "payment_currency"] = "EUR"
    assert row(project_features(euro, "global"), 3)["receiver_currency_history_missing"] == 1
    numeric = output.loc[
        :, [name for name in feature_names("bank_local") if name not in output.attrs["categorical_names"]]
    ]
    assert np.isfinite(numeric.to_numpy()).all()


def test_empty_target_and_empty_primary_return_complete_schema():
    source = transactions()
    source["payment_format"] = "Cheque"
    for view in ("payment", "sender", "global", "bank_local"):
        output = project_features(source, view)
        assert output.empty
        assert tuple(output.columns) == ("row_index", *feature_names(view))
    source["timestamp"] = pd.Timestamp("2022-09-11")
    assert project_features(source, "global").empty


def test_nonfinite_accumulated_features_fail_closed():
    source = transactions()
    source.loc[0, "amount_paid"] = 1e308
    source.loc[1, "amount_paid"] = 1e308
    with pytest.raises(ValueError, match="nonfinite"):
        project_features(source, "global")


def test_same_minute_repeated_counterpart_counts_once_then_all_attempts():
    source = transactions()
    source.loc[4, "timestamp"] = pd.Timestamp("2022-09-01 09:04")
    duplicate = source.iloc[[0]].copy()
    duplicate.loc[:, "row_index"] = 7
    duplicate.loc[:, "amount_paid"] = 5.0
    source = pd.concat([source, duplicate], ignore_index=True)
    actual = row(project_features(source, "global"), 4)
    assert actual["sender_out_count_log1p"] == pytest.approx(math.log(4))
    assert actual["sender_unique_receivers_log1p"] == pytest.approx(math.log(2))
    assert actual["sender_receiver_count_log1p"] == pytest.approx(math.log(4))
    assert actual["sender_last_out_minutes_log1p"] == pytest.approx(math.log(2))
