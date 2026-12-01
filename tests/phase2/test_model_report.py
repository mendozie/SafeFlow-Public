"""Report regression checks against explicit experiment evidence."""

from safeflow.model_report import render_model_report


def _result():
    metrics = {
        "rows": 2,
        "confusion_matrix": [[0, 1], [1, 0]],
        "precision": 0,
        "recall": 0,
        "false_positive_rate": 1,
        "average_precision": 0.5,
        "roc_auc": 0.5,
    }
    error = {
        "event_id": "example-event",
        "error": "FP",
        "occurred_at": "2026-01-01T01:00:00+00:00",
        "amount_minor": "12345",
        "scenario": "legitimate",
        "features": {},
        "decision": {},
    }
    return {
        "models": {
            "logistic": {"test_metrics": metrics, "validation_metrics": metrics, "threshold": 0.5, "errors": [error]}
        },
        "selected_model": "logistic",
        "rows": 10,
        "split_sizes": {"train": 6, "validation": 2, "test": 2},
        "limitations": [],
        "config": {"experiment": {"generator": {"timezone_offset_minutes": -120}}},
    }


def test_error_time_uses_nested_experiment_timezone_and_date_rollover():
    report = render_model_report(_result())
    assert "31-12-2025 23:00" in report
    assert "Время: UTC -120 минут" in report


def test_error_total_uses_full_count_when_embedded_error_sample_is_truncated():
    result = _result()
    result["models"]["logistic"]["error_count"] = 231
    assert "Первые 1 из 231 ошибок" in render_model_report(result)


def test_error_total_falls_back_to_embedded_list_length():
    assert "Первые 1 из 1 ошибок" in render_model_report(_result())
