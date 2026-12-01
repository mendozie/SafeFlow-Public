import numpy as np

from scripts.phase2.ulb_benchmark import chronological_partition, read_numeric_csv, select_threshold


def test_original_csv_quoted_class_fields_are_read_as_numeric(tmp_path):
    source = tmp_path / "quoted.csv"
    source.write_text('"Time","Amount","Class"\n0,12.50,"0"\n1,20.00,"1"\n')
    np.testing.assert_array_equal(read_numeric_csv(source), [[0, 12.5, 0], [1, 20, 1]])


def test_partition_keeps_first_exact_row_and_timestamp_group_together():
    data = np.array([[i, i * 10, i % 2] for i in range(20)], dtype=float)
    data[12, 0] = 11
    data = np.insert(data, 1, data[0], axis=0)
    result = chronological_partition(data)
    assert result["excluded_duplicate_ids"] == [1]
    assert result["parts"] == {
        "train": [0, *range(2, 14)],
        "validation": [14, 15, 16],
        "test": [17, 18, 19, 20],
    }


def test_threshold_uses_exact_fpr_budget_and_maximum_feasible_recall():
    labels = [False] * 200 + [True, True]
    scores = [0.8, 0.7] + [0.1] * 198 + [0.9, 0.8]
    result = select_threshold(labels, scores)
    assert result["feasible"] is True
    assert result["threshold"] == 0.8
    assert result["recall"] == 1.0
    assert result["precision"] == 2 / 3
    assert result["false_positive_rate"] == 0.005


def test_no_feasible_threshold_is_explicit_and_does_not_claim_precision_success():
    result = select_threshold([False] * 500 + [True], [0.9] * 2 + [0.1] * 498 + [0.9])
    assert result["feasible"] is False
    assert result["no_positive_predictions"] is True
    assert result["precision"] == result["recall"] == 0.0
