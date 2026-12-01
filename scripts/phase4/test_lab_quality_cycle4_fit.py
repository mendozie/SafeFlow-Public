"""Frozen-decision diagnostics must use the flagged value, not dict truthiness."""

import numpy as np

from scripts.phase4.lab_quality_cycle4_fit import _slice_metrics


def _control():
    x = np.zeros((4, 79), dtype=np.float64)
    x[:, 70] = [0, 1, 0, 1]
    x[:, 72] = [0, 1, 0, 1]
    return {"X": x, "scores": np.asarray([0.9, 0.8, 0.2, 0.1]),
            "truth": np.asarray([1, 0, 1, 0]),
            "groups": np.asarray(["group"] * 4),
            "case_ids": np.asarray(["a", "b", "c", "d"])}


def test_slice_report_preserves_mixed_frozen_flags():
    report = _slice_metrics({"feasible": True, "threshold": 0.5}, _control())
    assert report["first_case_attempt"]["tp"] == 1
    assert report["first_case_attempt"]["fp"] == 1
    assert report["first_case_attempt"]["recall"] == 0.5
    assert report["recipient_no_prior_outflow_30d"]["tp"] == 1
    assert report["recipient_no_prior_outflow_30d"]["fp"] == 0


def test_infeasible_frozen_choice_means_no_slice_alerts():
    report = _slice_metrics({"feasible": False, "threshold": 0.5}, _control())
    for group in report.values():
        assert group["tp"] == 0
        assert group["fp"] == 0
        assert group["no_positive_predictions"] is True
