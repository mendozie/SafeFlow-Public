import numpy as np
import pytest

from scripts.phase4.summarize_cycle14 import counts, decisions


def test_exact_boundary_and_one_extra_false_positive():
    truth = np.array([1] * 5 + [0] * 200)
    pred = np.array([1] * 3 + [0] * 2 + [1] + [0] * 199)
    assert counts(truth, pred) == {"confusion_matrix": [[199, 1], [2, 3]], "passed": True}
    pred[6] = 1
    assert not counts(truth, pred)["passed"]


def test_infeasible_point_and_zero_alerts_always_fail():
    pred = decisions({"nominal_scores": np.array([0.99, 0.1])}, "nominal", {"feasible": False, "threshold": None})
    assert not pred.any()
    assert not counts([1, 0], pred)["passed"]


def test_audit_rejects_manifest_changed_after_selection(tmp_path, monkeypatch):
    from scripts.phase4 import summarize_cycle14 as audit

    folder = tmp_path / "candidates/a"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text('{"threshold": 0.9}')
    monkeypatch.setattr(audit, "checked_manifest", lambda *a, **kw: {"threshold": 0.9}, raising=False)
    with pytest.raises(ValueError, match="selection"):
        audit.checked_audit_manifest(tmp_path, "a", {}, {}, {"candidates": {"a": {"manifest_sha256": "before"}}})
